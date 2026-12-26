/**
 * 压缩时机决策（P4：计划步边界压缩 + 动态成本门）。
 *
 * 为什么单独成文件：这两个判据是**纯函数**（不碰 DB / FFI / 网络），
 * 独立出来才能在单测里直接喂普通对象。接线在 `agent.ts` 的 `makeContextTransform`
 * 摘要步骤里：超预算时先过这道门，门说"推迟"就放过这一轮。
 *
 * 两件事（对齐 SoL-Pi arXiv:2609.20519 的 Online Context Compact 与 InfiAgent
 * 的"步边界压缩"建议）：
 *
 * 1. **计划步边界**（`isAtStepBoundary`）：todo 清单里没有 in_progress 项 =
 *    模型刚做完一步、还没开始下一步（或目标已终态）。边界时刻做压缩最便宜——
 *    已完成步骤的中间上下文（刚读的文件 / 刚跑的命令）价值最低，而工作台账
 *    （agent-working-state）已经把权威状态钉住了，丢了也不会迷路。
 *    反过来，**步中间**是压缩最坏的时机：调试到一半的报错、刚读的关键文件
 *    被裁掉，模型下一轮就得盲试。所以：边界 → 门限减半（更愿意压）；
 *    步中间 → 门限全额（更愿意等）。
 *
 * 2. **动态成本门**（`compactionMargin` + `evaluateCompactionGate`）：压缩改写
 *    前缀 → 全部 prompt 缓存失效，保留段要按全价重新 prefill 一次。压缩太频繁
 *    = 反复付这笔一次性成本。所以门限随**已压缩次数递增**（每压一次 +25%，
 *    封顶 2 倍）——越到会话后期，越要求"这一轮省下的量够大"才动手，把多次
 *    小压缩合并成少数次大压缩。缓存价格比（`cacheRatio`，默认 0.1 = 缓存命中
 *    部分 按 10% 计价）参与缩放：缓存越便宜，重新 prefill 越不亏，越早压越划算。
 *
 * 安全底线（三条硬规则，任何设置都绕不过）：
 * - 服务端已经以超窗拒绝过 → 不赌估算，立刻压（`serverOverflowCount > 0`）；
 * - 估算用量 ≥ 窗口 90% → 不再推迟（`COMPACTION_SAFETY_RATIO`）；
 * - 超预算量 ≥ 门限 → 压（门限只影响"要不要再等一轮"，不影响上限）。
 */

/** 每多压一次，门限递增的比例（+25%）。 */
export const MARGIN_STEP = 0.25;
/** 门限递增的封顶倍数：最多涨到 keepRecent 的 2 倍，避免"永远不压"。 */
export const MARGIN_CAP = 2;
/** 估算用量占窗口的这个比例后不再推迟压缩（宁可多压，不可超窗）。 */
export const COMPACTION_SAFETY_RATIO = 0.9;
/**
 * 缓存价格比的默认口径：命中缓存的输入 token 按 10% 计价（主流云厂商量级）。
 * 只用于门限缩放，不是计费口径。
 */
export const DEFAULT_CACHE_RATIO = 0.1;

/** 计划步状态的宽松形状：todo 项只要 status，目标只要 status。 */
export type StepBoundaryInput = {
  todos?: { status?: string }[] | null;
  goal?: { status?: string } | null;
};

/**
 * 当前是否处于"计划步边界"（刚完成一步、还没开始下一步）。
 *
 * 判据（确定性，零模型调用）：
 * - 目标已终态（complete / dropped）→ 边界；
 * - todo 清单**非空**且没有 in_progress 项 → 边界（要么全做完了，要么做完一步等开下一步，
 *   要么刚写完清单还没开工——三种都适合压）；
 * - todo 清单为空 → **不是**边界：模型没在用计划步，无法证明"现在处于步与步之间"，
 *   保守按步中间处理（只享受递增余量，不享受边界减半）。
 */
export function isAtStepBoundary(input: StepBoundaryInput): boolean {
  const goalStatus = input.goal?.status;
  if (goalStatus === "complete" || goalStatus === "dropped") return true;
  const todos = input.todos ?? [];
  const active = todos.filter((todo) => todo?.status !== "cancelled");
  if (active.length === 0) return false;
  return !active.some((todo) => todo?.status === "in_progress");
}

/**
 * 压缩门限：keepRecent 为基线，随已压缩次数递增、按缓存价格比缩放，
 * 边界时刻减半。
 *
 * - `compactCount`：本会话已成功执行的压缩次数（含手动压缩）。第 0 次 = keepRecent
 *   （与旧静态门同基线），之后每次 +25%，封顶 2 倍。
 * - `cacheRatio`：命中缓存的 token 计价比例（0~1，越小缓存越便宜）。以默认 0.1 为
 *   归一点：缓存越便宜 → 门限越小（更早压，re-prefill 不亏）；无缓存（=1）→ 门限
 *   放大约 11%（全价 re-prefill 更亏，多等一会儿）。clamp 到 [0.5, 2] 防极端配置。
 * - `atBoundary`：计划步边界 → 门限减半（已完成步骤的上下文最便宜）。
 */
export function compactionMargin(
  keepRecent: number,
  compactCount: number,
  opts?: { atBoundary?: boolean; cacheRatio?: number },
): number {
  const base = Math.max(0, keepRecent);
  const escalations = Math.max(0, Math.floor(compactCount));
  const factor = Math.min(MARGIN_CAP, 1 + MARGIN_STEP * escalations);
  const rawRatio = opts?.cacheRatio;
  const cacheScale =
    typeof rawRatio === "number" && rawRatio >= 0 && rawRatio < 1
      ? Math.min(2, Math.max(0.5, (1 - rawRatio) / (1 - DEFAULT_CACHE_RATIO)))
      : 1;
  const margin = base * factor * cacheScale;
  const halved = opts?.atBoundary ? margin / 2 : margin;
  return Math.max(1, Math.floor(halved));
}

/**
 * 「压缩救不回来」的判定：系统提示 + 工具 schema 是**静态开销**（不随对话增长），
 * 而压缩只压历史。静态部分自己就顶到窗口 90% 时，任何压缩重试都是空转。
 *
 * 实测（16k 窗口的 4B 模型 + 未配工具路由 → 122 个工具全挂）：请求 32319 tokens，
 * 历史只有一句 hello；压缩重试 6 次全部同样超窗，白等 5.8 秒才放弃。这种情况应当
 * 第一次就停下并告诉用户「换更大的窗口 / 切 Chat / 配路由」，而不是反复压历史。
 */
export const STATIC_OVERFLOW_RATIO = 0.9;

export function staticOverheadBlocksCompaction(input: {
  systemPromptTokens?: number;
  toolSchemaTokens?: number;
  contextWindow: number;
}): boolean {
  const window = input.contextWindow;
  if (!Number.isFinite(window) || window <= 0) return false;
  const staticTokens =
    Math.max(0, input.systemPromptTokens ?? 0) + Math.max(0, input.toolSchemaTokens ?? 0);
  return staticTokens >= window * STATIC_OVERFLOW_RATIO;
}

/** 门限判定的输入（全部由调用方算好，这里不做任何 IO）。 */
export type CompactionGateInput = {
  /** 当前（摘要记账生效后）的上下文估算 tokens。 */
  estimatedEffective: number;
  /** 模型上下文窗口 tokens。 */
  contextWindow: number;
  /** 超预算量 = estimatedEffective - budget（budget 是活跃预算，非窗口）。 */
  overflowTokens: number;
  /** 门限（`compactionMargin` 的产物）。 */
  margin: number;
  /** 服务端已连续以超窗拒绝本会话请求的次数（0 = 没拒绝过）。 */
  serverOverflowCount: number;
};

export type CompactionGateDecision = {
  defer: boolean;
  /** 推迟时给人看的理由（写进轨迹）；不推迟时为空串。 */
  reason: string;
};

/**
 * 该不该把这一轮的摘要式压缩推迟？
 *
 * 三条硬规则优先级从高到低：服务端已超窗拒绝 → 立刻压；估算 ≥ 90% 窗口 → 立刻压；
 * 超预算量够大（≥ 门限）→ 压。剩下的情况推迟——省下的量还不够付 re-prefill，
 * 或者正处于步中间不值得动前缀。
 */
export function evaluateCompactionGate(input: CompactionGateInput): CompactionGateDecision {
  if (input.serverOverflowCount > 0) {
    return { defer: false, reason: "" };
  }
  if (input.estimatedEffective >= input.contextWindow * COMPACTION_SAFETY_RATIO) {
    return { defer: false, reason: "" };
  }
  if (input.overflowTokens >= input.margin) {
    return { defer: false, reason: "" };
  }
  return {
    defer: true,
    reason:
      `推迟压缩（动态成本门）：超预算 ${input.overflowTokens} tokens < 门限 ${input.margin}，` +
      "压缩要按全价重 prefill 保留段，省下的量还不够，先放过这一轮。",
  };
}

/**
 * 成本门 defer 时，是否连步骤 3 兜底裁剪一起跳过。
 *
 * 旧代码 defer 只跳过摘要、兜底裁剪照常跑 —— 弱模型上摘要被永久挤掉、只剩裸裁剪，
 * 失忆重写 todo → doom-loop。修复是让 defer 真的"放过这一轮"。但绝不能放超预算历史
 * 进模型：服务端已超窗拒绝过、或估算已逼近窗口（≥90%）时，哪怕成本门说 defer 也必须裁。
 */
export function shouldSkipTrimOnDefer(
  deferred: boolean,
  serverOverflowCount: number,
  estimatedEffective: number,
  contextWindow: number,
): boolean {
  if (!deferred) return false;
  if (serverOverflowCount > 0) return false;
  return estimatedEffective < contextWindow * COMPACTION_SAFETY_RATIO;
}
