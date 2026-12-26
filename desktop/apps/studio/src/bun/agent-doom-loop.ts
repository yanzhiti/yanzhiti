/**
 * Doom-loop 硬兜底（对齐 Claude Code 的步数预算 + Codex 的 turn limit）。
 *
 * 当前系统在 `agent.ts` beforeToolCall 里已有一个基础检测：同一调用连续重复 3 次
 * → 强制走授权流程（问用户）。但这不是"强制停止"——用户允许后模型继续重复。
 *
 * 本模块补的是三层兜底：
 * 1. **模式识别**（提前打断）：工具名 + 归一化参数签名连续重复 ≥N 次 → 注入换策略指令 + 请求人类介入
 * 2. **预算硬顶**（主兜底）：token / 步数 / 时间预算耗尽即强制停——不依赖模式识别
 * 3. **逃生路径**：预算耗尽后不是静默终止，而是记录事件 + 通知用户 + 允许手动继续
 *
 * 与合法重试的区分规则：
 * - 同一签名连续重复 ≥N 次且最后一次结果为 error → doom-loop（打断）
 * - 同一签名但结果为 success（如轮询文件变化）→ 不算 doom-loop
 * - 不同参数的同类工具调用 → 不算 doom-loop（参数不同意味着模型在尝试不同方案）
 *
 * 逃生路径（门自己卡住了怎么办）：
 * - 预算硬顶是硬约束，不依赖模式识别，不会"卡住"
 * - 模式识别的签名归一化可能误判 → fail-open（不确定就不拦，让预算兜底）
 * - 用户可以发新消息重置计数（手动继续）
 *
 * 开关：AGENT_DOOM_LOOP_MODE（off / shadow / on），默认 on。
 * - off：不介入
 * - shadow：只记录不拦（攒一致性数据）
 * - on：模式识别 + 预算硬顶都生效
 */
import { createHash } from "node:crypto";
import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import {
  PENDING_DOOM_LOOP_REPEAT_THRESHOLD,
  PENDING_DOOM_LOOP_NO_PROGRESS_THRESHOLD,
  PENDING_DOOM_LOOP_WARN_THRESHOLD,
  PENDING_DOOM_LOOP_BLOCK_THRESHOLD,
  PENDING_DOOM_LOOP_ABORT_THRESHOLD,
  PENDING_DOOM_LOOP_MAX_STEPS,
  PENDING_DOOM_LOOP_MAX_TOKENS,
  PENDING_DOOM_LOOP_MAX_TIME_MS,
  PENDING_DOOM_LOOP_WINDOW_SIZE,
} from "./agent-scaffold-params";

export type DoomLoopMode = "off" | "shadow" | "on";

/** M4（第七批）：无进度止损闸门的默认调用上限。
 *  连续这么多调用既无 todo 状态变化、又无文件写入，就提前交接，不必等到 200 硬顶。
 *  可用设置 AGENT_NO_PROGRESS_LIMIT 覆盖；不改动现有 200 上限。 */
export const DEFAULT_AGENT_NO_PROGRESS_LIMIT = 40;

/** conv44 修复：no_progress 分级纠正阈值。
 *  连续这么多调用无文件写入时，先 warn / block 把"停止空转检索、去写文件"回灌给模型，
 *  给弱模型自我纠正的机会，而不是沉默到第 40 次才一次性 stop。可配，仍受 40 兜底约束。 */
export const DEFAULT_NO_PROGRESS_WARN_AT = 5;
export const DEFAULT_NO_PROGRESS_BLOCK_AT = 16;
/** 分级纠正的最小 stop 阈值：低于它的场景（单测小 LIMIT / 快速止损）不启用分级。 */
const GRADE_MIN_LIMIT = 20;

/** conv44：no_progress 分级纠正注入给模型的命令式文案——停掉空转检索，去读已定位的文件并写产出。 */
const NO_PROGRESS_CORRECTION_HINT =
  "你已经连续很多次调用工具，却没有在用户工作区写入任何文件。" +
  "请立即停止检索（别再反复列目录或换关键词）：用 read_file 逐个读取已经定位到的源码文件，" +
  "然后用 write_file / apply_patch 把结论或最终产物写到目标文件（如 docs/学习笔记.md 或 PPT 输出目录）。" +
  "不要再重复搜索，直接开始读文件和写文件。";

/** M4：这些工具写工作区文件，算"有实质产出"，会清零无进度计数。 */
const FILE_WRITE_TOOLS = new Set(["write_file", "edit_file", "apply_patch", "delete_file"]);

/**
 * 结果指纹变化**不算进展**的工具：同参数重复调用时，返回内容即使有细微差别
 * （搜索引擎结果列表加个「阅读更多」、广告位轮换）也不是新信息。
 *
 * 实测会话 633：同一句 `web_search` 连发 20 次，结果在两个指纹之间来回跳，
 * `resultProgress` 每次判真 → 主 streak 与无进度分级计数反复清零 → 死循环永不触发，
 * 弱模型就这样无限检索下去。检索类工具不该享受「结果变化=真进展」的轮询豁免。
 */
const NO_RESULT_PROGRESS_TOOLS = new Set(["web_search", "web_fetch"]);

/**
 * 天然会重复调用、不该算死循环的工具（对齐 oh-my-pi 的轮询工具豁免）。
 *
 * - checkpoint / rewind：设计上就是成对调用，一次探索里可能多次打点收网；
 * - think：草稿纸，弱模型一轮里写几次很正常；
 * - get_context_remaining / inspect_prompt：查询类，模型确认剩余窗口时可能连续调用。
 *
 * 这些工具即使连续同参数成功也不计入循环检测——它们不是"没进展"，是工作本身。
 */
export const EXEMPT_LOOP_TOOLS = new Set([
  "checkpoint",
  "rewind",
  "think",
  "get_context_remaining",
  "inspect_prompt",
]);

/**
 * 闸门开关（阶段 1 解耦模型名）：
 * - 仅用户显式 `off` 才关闭；
 * - `auto` / 未配置 / 未知值一律 `on` —— 不再因 detectModelTier 判强模型而自动关闭。
 *
 * 依据 safety-gate-model-tier-independence 裁定：安全装置开关不得与模型名绑定，
 * 换强模型时闸门自动失效是真实隐患。模型档位今后只影响阈值（分级 relentless），
 * 不影响本开关。`resolveAutoMode` 仍供其它非安全脚手架使用，此处不再调用。
 */
export function doomLoopMode(): DoomLoopMode {
  const raw = getSetting("AGENT_DOOM_LOOP_MODE");
  if (raw === "off") return "off";
  if (raw === "shadow") return "shadow";
  return "on"; // on / auto / 空 / 未知值 → 恒开
}

// ── 归一化签名 ───────────────────────────────────────────────────────

/**
 * 把工具调用归一化为签名：工具名 + 参数的规范化 JSON。
 *
 * 归一化规则：
 * - JSON 键排序（保证 {a:1,b:2} 和 {b:2,a:1} 签名相同）
 * - 路径中的工作区前缀去除（绝对路径 → 相对路径）
 * - 数字不归一化（不同数字 = 不同参数 = 不算重复）
 * - 字符串原样保留（不同字符串 = 不同参数）
 */
export function normalizeCallSignature(
  toolName: string,
  args: Record<string, unknown>,
  workspace?: string,
): string {
  const normalized = normalizeArgs(args, workspace);
  return `${toolName}:${JSON.stringify(normalized)}`;
}

function normalizeArgs(args: Record<string, unknown>, workspace?: string): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const key of Object.keys(args).sort()) {
    out[key] = normalizeValue(args[key], workspace);
  }
  return out;
}

function normalizeValue(value: unknown, workspace?: string): unknown {
  if (typeof value === "string" && workspace) {
    // 工作区前缀去除（绝对路径 → 相对路径）
    return value.replace(workspace + "/", "./").replace(workspace + "\\", ".\\");
  }
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return normalizeArgs(value as Record<string, unknown>, workspace);
  }
  if (Array.isArray(value)) {
    return value.map((v) => normalizeValue(v, workspace));
  }
  return value;
}

// ── 循环身份 / 实质进展（A：streak 伪改变清零的根治）──────────────────

/**
 * 实质进展标记（仅 todo_write 有意义；其它工具为 null）。
 * completed 只认真正打到 completed 的条目数，不认字段删改 / 键重排 / 同名重写。
 */
export interface ProgressMark {
  completed: number;
  entries: { content: string; status: string }[];
}

const TODO_TOOL = "todo_write";

/**
 * 按目标路径归一的读工具：反复读同一个文件/目录（哪怕 offset/limit 不同、在翻页）
 * 应算同一个循环，否则弱模型把 architecture.md 分页读 15 次，每次 loopKey 都不同、
 * streak 恒 1，闸门永不触发，工具输出一路把 prompt 撑爆 → 超窗 / 空回合。
 * key 里只保留目标（path / pattern），忽略页码等分页参数。
 */
const PATH_KEYED_LOOP_TOOLS = new Set(["read_file", "list_dir", "glob", "grep"]);

/** 读工具用于循环归一的目标字段：换成路径/pattern，忽略 offset/limit。 */
function loopPathKey(toolName: string, args: Record<string, unknown>): string | null {
  if (!PATH_KEYED_LOOP_TOOLS.has(toolName)) return null;
  const target = args?.path ?? args?.pattern ?? args?.file_path ?? args?.query;
  return `${toolName}:${typeof target === "string" ? target : JSON.stringify(target ?? "")}`;
}
/**
 * 软目标动词：这类 todo 没有可验证完成判据，弱模型容易卡在上面反复重写。
 * 2c 补充（用户点名）：梳理 / 分析 / 理解 / 调研等——此前只有「学习/了解/研究/熟悉/
 * 掌握/探索/调研/摸索/弄懂」，事故原始目标「梳理核心模块与数据流」不含任何旧动词，
 * 软目标识别形同虚设。新增均为语义明确「无边界」的动词，刻意不收「分析日志定位崩溃」
 * 这类带宾语即有判据的短语——判据在宾语而非动词，硬目标不应被误判。
 */
const SOFT_GOAL_RE = /学习|了解|研究|熟悉|掌握|探索|调研|摸索|弄懂|梳理|分析|理解|厘清|搞清楚|弄明白/;

function normText(value: unknown): string {
  return String(value ?? "").replace(/\s+/g, " ").trim();
}

/**
 * 循环主键用的 content 归一化：去首尾空白 / 去标点 / 统一大小写 / 压缩空白。
 * 目的：弱模型改个标点、换个大小写就想绕过 content-hash 主键时，仍落到同一循环。
 * 注意：这是「措辞归一化」，不是语义归并——换词（phraseA→phraseB）仍会绕过，
 * 该已知限制由阶段 4 处理，见 docs/forensics/BASELINE.md。
 */
function canonicalContent(value: unknown): string {
  return String(value ?? "")
    .trim()
    .toLowerCase()
    .replace(/[\p{P}\p{S}]+/gu, "") // 去标点与符号（中英文）
    .replace(/\s+/g, " ")
    .trim();
}

/** 短哈希：只做循环身份比对，不进日志正文，8 位足够区分。 */
function shortHash(input: string): string {
  return createHash("sha256").update(input).digest("hex").slice(0, 8);
}

/**
 * 阶段 2a 判据①：从工具结果提取稳定指纹，供 recordCall 传入。
 * 取结果里所有 text 段拼接后做短哈希 —— 同参数但结果变化（轮询构建状态等）
 * 会得到不同指纹，从而被判为真进展，不被误杀成打转。
 * 结果与 agent.ts 的 resultText 同口径；抽成导出函数便于接线与单测。
 *
 * 【阶段 2a 补丁·防漏杀】判据①是一个可被伪造的信号：结果里带时间戳 / 请求ID /
 * 耗时 / nonce 的工具，会让指纹每次都不同 → resultProgress 恒真 → 同时清零 streak、
 * consecutiveTodoNoChange、stepsSinceProgress，连带废掉判据②③（安全机制门控在
 * 可伪造信号上的同源 bug）。因此哈希前先保守归一化：只剥离明确的易变模式，保留
 * 自然语言状态词。宁可漏归一化（少数确实在变的结果仍判进展，偏防误杀），不可过度
 * 归一化（把 queued→running→done 抹平，那就废掉判据①本身的防误杀价值）。
 */
/** M2（第七批）：判断工具结果是否被 H2 落盘转存。
 *  转存后 truncateForModel 会在结果文本里追加固定文案"完整输出已经存到 …"，
 *  模型看到的只是头部摘要——反复调用同参数工具且每次都被转存 = 典型打转。 */
export function isSpilledResult(result: unknown): boolean {
  let text = "";
  if (result && typeof result === "object") {
    const content = (result as { content?: { type?: string; text?: string }[] }).content;
    if (Array.isArray(content)) {
      text = content.map((c) => (typeof c?.text === "string" ? c.text : "")).join("\n");
    } else {
      text = JSON.stringify(result);
    }
  } else {
    text = String(result ?? "");
  }
  return text.includes("完整输出已经存到");
}

export function fingerprintToolResult(result: unknown): string {
  let text = "";
  if (result && typeof result === "object") {
    const content = (result as { content?: { type?: string; text?: string }[] }).content;
    if (Array.isArray(content)) {
      text = content
        .map((c) => (typeof c?.text === "string" ? c.text : ""))
        .filter(Boolean)
        .join("\n");
    } else {
      text = JSON.stringify(result);
    }
  } else {
    text = String(result ?? "");
  }
  return shortHash(normalizeResultText(text));
}

/**
 * 保守归一化：剥离结果文本里明确易变的字段，保留语义。只处理「同一次逻辑结果、
 * 每次运行都不同」的典型来源，不做泛化启发式：
 * - 显式易变键值（nonce / request_id / trace_id / uuid / token / elapsed / duration / timestamp 等）
 * - ISO 8601 时间戳 / 13 位 epoch 毫秒
 * - 裸耗时（1234ms / 1.23s）
 * - 裸 UUID 与长 hex（>=16 位）
 * 刻意保留：状态词（queued/running/done/success/fail）、数字进度（2/3）、
 * 文件路径、错误信息正文 —— 这些变化才是真进展。
 */
export function normalizeResultText(text: string): string {
  return text
    // key=value 形式的易变字段（容忍键两侧的引号）：nonce=abc / "request_id": "x" / elapsed=12ms
    .replace(/["']?\b(nonce|request[_-]?id|req[_-]?id|trace[_-]?id|correlation[_-]?id|uuid|token|elapsed|duration|latency|timestamp|generated[_-]?at|created[_-]?at)\b["']?\s*[:=]\s*["']?[^\s,"'}\]]+/gi, "$1=<volatile>")
    // ISO 8601 时间戳与常见日期时间
    .replace(/\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?/g, "<ts>")
    // epoch 毫秒（13 位）
    .replace(/\b\d{13}\b/g, "<ts>")
    // 裸耗时 1234ms / 1.23s / 0.5sec
    .replace(/\b\d+(?:\.\d+)?\s*(?:ms|s|sec|secs|seconds)\b/gi, "<dur>")
    // 裸 UUID
    .replace(/\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/gi, "<uuid>")
    // 长 hex（>=16 位，通常是 id/hash）—— 避免误伤 2/3 这类短数字
    .replace(/\b[0-9a-f]{16,}\b/gi, "<hex>");
}

/**
 * 产出一件事的「身份键」与「进展标记」，取代过去单一 signature。
 *
 * - loopKey 只看 todo 的 content 集合（排序后拼接的哈希），完全忽略 status / priority /
 *   字段有无 / 键序 —— 模型删个 status 字段、重排条目都改不了它，伪改变不再跳出循环。
 * - progressMark 只认 completed 数上升、某 content 变 completed、出现全新 content。
 * - 非 todo_write 工具：loopKey 回落到原 signature，progressMark = null（行为不变）。
 * - 参数不是标准 todos 数组（兼容单测与畸形调用）：回落到 signature。
 */
export function loopIdentityOf(
  toolName: string,
  args: Record<string, unknown>,
  workspace?: string,
): { loopKey: string; progressMark: ProgressMark | null } {
  const signature = normalizeCallSignature(toolName, args, workspace);
  const pathKey = loopPathKey(toolName, args);
  if (pathKey !== null) return { loopKey: pathKey, progressMark: null };
  if (toolName !== TODO_TOOL) return { loopKey: signature, progressMark: null };
  const raw = args?.todos;
  if (!Array.isArray(raw)) return { loopKey: signature, progressMark: null };
  const entries = raw
    .map((t) => ({
      content: canonicalContent((t as Record<string, unknown>)?.content),
      status: typeof (t as Record<string, unknown>)?.status === "string"
        ? String((t as Record<string, unknown>).status)
        : "none",
    }))
    .filter((t) => t.content.length > 0);
  if (entries.length === 0) return { loopKey: signature, progressMark: null };
  const contents = entries.map((t) => t.content).sort();
  const loopKey = `${TODO_TOOL}:contents:${shortHash(contents.join("\u0000"))}`;
  const progressMark: ProgressMark = {
    completed: entries.filter((t) => t.status === "completed").length,
    entries,
  };
  return { loopKey, progressMark };
}

/**
 * 窗口内是否出现实质进展：completed 数上升 / 某 content 变 completed / 全新 content。
 * 只有它返回 true 才允许清零纠正级别；删字段 / 重排不会命中。
 */
export function hasForwardProgress(marks: (ProgressMark | null)[]): boolean {
  const known = marks.filter((m): m is ProgressMark => m !== null);
  if (known.length < 2) return false;
  const first = known[0]!;
  const last = known[known.length - 1]!;
  if (last.completed > first.completed) return true;
  const firstStatus = new Map(first.entries.map((e) => [e.content, e.status]));
  const lastStatus = new Map(last.entries.map((e) => [e.content, e.status]));
  for (const [content, status] of lastStatus) {
    if (firstStatus.has(content)) {
      if (status === "completed" && firstStatus.get(content) !== "completed") return true;
    } else {
      // 全新 content（注意：删掉一条 content 不算进展，忽略）
      return true;
    }
  }
  return false;
}

// 阶段 1 已移除旧的 countTrailingSameLoop / isSustainedStrategyChange：
// 二者依赖「窗口绝对索引 + 回头重数」，正是 streak 恒 0 的病根；增量状态机不再需要。

/**
 * 两份 progressMark 是否属于「同一份 todo 清单」（content 集合相同，忽略 status）。
 * 用途：hfp 比较只在同一份清单内进行；中间夹了 read_file 等 null-mark 工具不应打断
 * todo 的进展跟踪；换成全新 content 清单则滚动基线（不是进展）。
 */
function sameTodoSet(a: ProgressMark, b: ProgressMark): boolean {
  if (a.entries.length !== b.entries.length) return false;
  const as = new Set(a.entries.map((e) => e.content));
  const bs = new Set(b.entries.map((e) => e.content));
  if (as.size !== bs.size) return false;
  for (const c of as) if (!bs.has(c)) return false;
  return true;
}

/** 窗口内是否卡在软目标（content 含「学习/了解/研究」且长期 in_progress）。 */
function softGoalInWindow(win: CallRecord[]): string | null {
  for (const c of win) {
    if (!c.progressMark) continue;
    for (const e of c.progressMark.entries) {
      if (e.status === "in_progress" && SOFT_GOAL_RE.test(e.content)) return e.content;
    }
  }
  return null;
}

function loopKeyLabel(loopKey: string): string {
  return loopKey.length > 40 ? `${loopKey.slice(0, 40)}…` : loopKey;
}

// ── 会话级追踪 ───────────────────────────────────────────────────────

/** 一次工具调用的记录。 */
interface CallRecord {
  signature: string;
  /** 循环身份键：删字段 / 重排不改变它。 */
  loopKey: string;
  /** 实质进展标记（非 todo_write 为 null）。 */
  progressMark: ProgressMark | null;
  toolName: string;
  isError: boolean;
  at: number;
  /** 工具返回结果指纹（阶段 2a 判据①）：同参数但结果变化 = 真进展（合法轮询不误杀）。 */
  resultFingerprint?: string;
  /** M2：本次结果是否被 H2 落盘转存（模型只看到头部摘要）。 */
  resultSpilled?: boolean;
}

/** 会话级 doom-loop 追踪状态。 */
export class DoomLoopTracker {
  private calls: CallRecord[] = [];
  private stepCount = 0;
  private tokenCount = 0;
  private startTime: number;
  private interrupted = false;
  private interruptReason: string | null = null;
  /** 已上报过的纠正级别（warn/block/abort 各一次，避免每轮刷同一条消息）。 */
  private stageReported = new Set<LoopStage>();
  /** C1：当前循环的持久账本（loopKey + 最高级别），供受保护段常驻、跨压缩存活。 */
  private ledger: { loopKey: string; stage: LoopStage; streak: number } | null = null;
  /** M1（第七批）：连续【已上报 correction 但模型无视、仍在打转】的次数。
   *  与 stageReported 不同：后者每级只报一次，本计数专门驱动"升级为系统提示可见"——
   *  连续 warn/block 纠正 N 次后，loopLedger 里钉一段强制换策略文本，模型每轮可见。 */
  private correctionStreak = 0;
  /** M1：触发系统提示时记录的重复动作 loopKey（文案里点名"你在重复什么"）。 */
  private correctionLoopKey: string | null = null;
  /** M2（第七批）：连续【同一 loopKey 且结果被转存】的次数。 */
  private spilledStreak = 0;
  /** M4（第七批）：连续【无 todo 状态变化、无文件写入、无结果进展】的调用次数。 */
  private noProgressCallStreak = 0;
  private noProgressCallLimit: number;
  /** conv44 修复：分级纠正专用计数——既无文件写入、又无结果进展才累加。
   *  与 noProgressCallStreak 的区别：后者故意把结果变化也算空转（抓 conv33 结果变但无产出），
   *  分级纠正是"温和提醒"，须尊重 resultProgress 豁免，绝不误伤合法轮询（fp-queued→running）。 */
  private noProgressGradeStreak = 0;
  /** conv44 修复：no_progress 分级纠正阈值（warn/block），独立于 loopKey 的 streak。 */
  private noProgressWarnAt: number;
  private noProgressBlockAt: number;
  /** no_progress 分级纠正去重：warn/block 各报一次，避免每步刷同一条纠正消息。 */
  private noProgressGradeReported = new Set<"warn" | "block">();
  /** M4：无进度止损只上报一次，避免每步都返回它而吞掉判据②③的模式识别。 */
  private noProgressReported = false;

  // ── 会话级增量状态机（阶段 1：替换 streakFloor + 滑动窗口绝对索引）──────────
  // 旧实现每步回头重数 countTrailingSameLoop(calls, floor)，floor 被顶到窗口满值后
  // 循环起点(19)永远够不到 floor(20) → streak 恒 0 → 闸门从未触发（conversation 9 病根）。
  // 新实现边走边记：不再回头重算，窗口 shift / messages 重排都不影响计数。
  /** 上一次观察的 loopKey。 */
  private lastLoopKey: string | null = null;
  /** 当前连续同 loopKey 且成功的次数（会话级，跨 turn 不归零）。 */
  private streak = 0;
  /** 上次真进展发生时的 stepCount（诊断用；hfp 语义见下方 progressBaseline 注释）。 */
  private lastProgressSeq = 0;
  /** hfp 比较基线：新状态机里 hasForwardProgress 的语义改为「当前 mark vs 该基线」。
   *  旧实现比较窗口首(known[0])与尾(known[last])；增量版只需留一个基线 mark，
   *  真进展后滚动更新。绝不回头扫整个窗口 —— 这正是修复死锁的关键。 */
  private progressBaseline: ProgressMark | null = null;
  /** 最近 4 个 loopKey，仅用于独立的 A-B-A-B 震荡检测（不进 streak 计数）。 */
  private recentKeys: string[] = [];
  /** A-B-A-B 震荡是否已上报过（每次真进展/换策略后复位）。 */
  private oscillationReported = false;
  /** 诊断计数：hasForwardProgress 判真的次数（排除「hfp 是死代码」的怀疑）。 */
  private hfpTrueCount = 0;
  /** 阶段 2a 判据①：同一 loopKey 上一次的结果指纹，用于区分「参数相同但结果变化」（真进展/合法轮询）与「完全相同」（打转）。 */
  private lastResultFingerprint: string | null = null;
  /** conv60 修复：最近一次文件写入的结果指纹，用于识别「反复写同一文件同样内容」的伪进展。
   *  同内容重复写入不再清零 noProgressCallStreak（否则闸门永不触发、任务无限循环）。 */
  private lastWriteFingerprint: string | null = null;
  /** 阶段 2a 判据②：连续 todo_write 且中间无其他工具、status 无变化的次数（不看措辞，堵换词抖动）。 */
  private consecutiveTodoNoChange = 0;
  /** 阶段 2a：各检测器独立上报标记（判据②③各自一条，互不抢占首次 abort）。 */
  private detectorReported = new Set<"consecutive_todo" | "distinct_keys" | "repeated_spilled">();
  /** 阶段 2a 判据③：自上次真进展（hfp/结果变化）以来的步数，防止健康会话被 distinct≤2 误杀。 */
  private stepsSinceProgress = 0;
  /** 测试/无头场景关闭每步日志，避免刷屏。 */
  private readonly silent: boolean;

  /** 连续重复阈值：同一签名连续重复 N 次且最后一次 error → doom-loop。 */
  private readonly repeatThreshold: number;
  /** 「成功但无进展」重复阈值：同一签名连续 N 次且全部成功 → 直接终止。 */
  private readonly noProgressThreshold: number;
  /** 最大步数预算。 */
  private readonly maxSteps: number;
  /** token 预算（0 = 不限）。 */
  private readonly maxTokens: number;
  /** 时间预算（ms，0 = 不限）。 */
  private readonly maxTimeMs: number;
  private readonly convId: number | undefined;

  constructor(opts?: {
    maxSteps?: number;
    maxTokens?: number;
    maxTimeMs?: number;
    repeatThreshold?: number;
    noProgressThreshold?: number;
    conversationId?: number;
    silent?: boolean;
    noProgressCallLimit?: number;
    noProgressWarnAt?: number;
    noProgressBlockAt?: number;
  }) {
    this.startTime = Date.now();
    this.silent = opts?.silent ?? false;
    // 全部从 pending 常量读取（冻结状态，待 P1 数据回填）
    this.repeatThreshold = opts?.repeatThreshold ?? PENDING_DOOM_LOOP_REPEAT_THRESHOLD;
    this.noProgressThreshold = opts?.noProgressThreshold ?? PENDING_DOOM_LOOP_NO_PROGRESS_THRESHOLD;
    this.maxSteps = opts?.maxSteps ?? PENDING_DOOM_LOOP_MAX_STEPS;
    this.maxTokens = opts?.maxTokens ?? PENDING_DOOM_LOOP_MAX_TOKENS;
    this.maxTimeMs = opts?.maxTimeMs ?? PENDING_DOOM_LOOP_MAX_TIME_MS;
    this.convId = opts?.conversationId;
    // M4：可配置（构造参数 > 设置 > 默认 40）。读取失败静默回退默认，不阻断 agent。
    const configured = Number(getSetting("AGENT_NO_PROGRESS_LIMIT"));
    this.noProgressCallLimit =
      opts?.noProgressCallLimit ??
      (Number.isFinite(configured) && configured > 0 ? configured : DEFAULT_AGENT_NO_PROGRESS_LIMIT);
    // conv44 修复：分级纠正阈值，配置 > 设置 > 默认；且强制 < stop 阈值，避免纠正晚于止损。
    const warnCfg = Number(getSetting("AGENT_NO_PROGRESS_WARN_AT"));
    const blockCfg = Number(getSetting("AGENT_NO_PROGRESS_BLOCK_AT"));
    const warnAt = opts?.noProgressWarnAt ??
      (Number.isFinite(warnCfg) && warnCfg > 0 ? warnCfg : DEFAULT_NO_PROGRESS_WARN_AT);
    const blockAt = opts?.noProgressBlockAt ??
      (Number.isFinite(blockCfg) && blockCfg > 0 ? blockCfg : DEFAULT_NO_PROGRESS_BLOCK_AT);
    // 分级纠正只在 stop 阈值足够大时启用（生产默认 40）：小阈值场景（如单测用 5/7 的
    // "快速止损"语义）不需要中途提醒，钳成 Infinity 等于关闭分级，保持原有 stop 行为。
    if (this.noProgressCallLimit >= GRADE_MIN_LIMIT) {
      this.noProgressWarnAt = Math.min(warnAt, this.noProgressCallLimit - 1);
      this.noProgressBlockAt = Math.min(blockAt, this.noProgressCallLimit - 1);
    } else {
      this.noProgressWarnAt = Infinity;
      this.noProgressBlockAt = Infinity;
    }
  }

  /**
   * 记录一次工具调用。生产路径在 afterToolCall 调用：由 args 计算 signature/loopKey/mark。
   * 所有状态推进都收敛到 observe()，保证生产与 fixture 回放走同一套增量逻辑。
   */
  recordCall(
    toolName: string,
    args: Record<string, unknown>,
    isError: boolean,
    workspace?: string,
    resultFingerprint?: string,
    resultSpilled?: boolean,
  ): void {
    const signature = normalizeCallSignature(toolName, args, workspace);
    const { loopKey, progressMark } = loopIdentityOf(toolName, args, workspace);
    this.observe(toolName, loopKey, progressMark, isError, signature, resultFingerprint, resultSpilled);
  }

  /**
   * 增量状态机的唯一入口。tool/loopKey/progressMark 可由生产 calculate，也可由阶段 0
   * 真实 fixture 直接注入（避免重新归一化导致 hash 与 fixture 不一致）。
   *
   * 计数规则（用户拍板）：同 key → streak+1；不同 key → streak=1；
   * hfp 判真 → streak=0；阈值 9、>= 触发。豁免工具不进状态机（stepCount 仍计）。
   */
  observe(
    toolName: string,
    loopKey: string,
    progressMark: ProgressMark | null,
    isError: boolean,
    signature?: string,
    resultFingerprint?: string,
    resultSpilled?: boolean,
  ): void {
    if (EXEMPT_LOOP_TOOLS.has(toolName)) {
      this.stepCount++;
      return;
    }
    const sig = signature ?? `${toolName}:${loopKey}`;
    // M2：维护"同一参数且结果被转存"的连续计数（转存=模型只看到头部，反复调=打转）。
    if (resultSpilled && !isError && loopKey === this.lastLoopKey) {
      this.spilledStreak += 1;
    } else if (resultSpilled && !isError) {
      this.spilledStreak = 1;
    } else {
      this.spilledStreak = 0;
    }
    // calls 窗口仅保留给路径1（失败重试 signature 精确匹配）与 softGoal 检测；
    // 成功无进展分级不再依赖它 —— 这是与旧实现最本质的区别。
    this.calls.push({ signature: sig, loopKey, progressMark, toolName, isError, at: Date.now(), resultFingerprint });
    this.stepCount++;
    if (this.calls.length > PENDING_DOOM_LOOP_WINDOW_SIZE) this.calls.shift();

    // ── 会话级增量状态推进 ──
    // hfp 语义（阶段 1.5 修正）：对 todo_write，无论中间夹了 read_file 等 null-mark 工具，
    // 都拿「当前 mark vs progressBaseline」比 —— 判据是「是否同一份 todo 清单」
    // (sameTodoSet)，不是「loopKey 是否与上一次调用相同」。这样夹工具不打断进展跟踪，
    // 健康会话的 completed 上升能被判为真（排除 hfp 死代码）。
    // 换成全新 content 清单 = 换任务而非进展：滚动基线、不计 hfp，
    // 否则「甲→乙→丙→回到旧任务」会被反复判新 content 永远归零（阶段1 边界4 回归）。
    const sameLoop = loopKey === this.lastLoopKey;
    let hfpTrue = false;
    if (!isError && progressMark) {
      if (this.progressBaseline === null) {
        // 首个有效 mark：建立基线，不判进展。
        this.progressBaseline = progressMark;
        this.lastProgressSeq = this.stepCount;
      } else if (sameTodoSet(this.progressBaseline, progressMark)) {
        // 同一份清单内判实质进展（completed 上升 / 某 content 变 completed）。
        hfpTrue = hasForwardProgress([this.progressBaseline, progressMark]);
        if (hfpTrue) {
          this.hfpTrueCount++;
          this.lastProgressSeq = this.stepCount;
          // 高水位：progressBaseline 只在 hfp 判真时前滚（否则退化成自己和自己比）。
          this.progressBaseline = progressMark;
        }
        // hfp 判假时绝不前滚 —— 保持高水位，判据⑥钉死此语义。
      } else {
        // 换任务（不同 content 清单）：滚动基线，不计 hfp。
        // 判据②也清零：换任务不是「同一份 todo 反复写」，那由判据③（distinct≤2）负责。
        this.consecutiveTodoNoChange = 0;
        this.progressBaseline = progressMark;
        this.lastProgressSeq = this.stepCount;
      }
    }

    // ── 阶段 2a 判据①：工具结果变化 = 真进展（防合法轮询误杀）──────────
    // 参数相同（同 loopKey）但工具返回结果变化时，说明外部世界在推进
    // （如轮询构建状态：queued→running→done），不是打转。这种情况不累加 streak。
    // resultFingerprint 由生产接线从工具结果文本算 hash 传入；fixture 回放不传，
    // 走「无结果信息」路径，805 段行为完全不变。
    let resultProgress = false;
    // A 方案（conv44 端到端验收修复）：读工具翻页（同一文件不同 offset）的结果变化
    // 是模型在分段遍历文件，不是死循环。原实现把 path-keyed 读工具的结果指纹豁免整个跳过，
    // 导致「读同一大文件 9 段、每段都是新内容」也被判 repeated_no_progress 拦下，模型读不完
    // 更写不了笔记。改为：结果指纹变化时照样算 resultProgress（含读工具）；只有结果完全相同
    // （来回读同一内容）才累加 streak —— 这样既不误杀真遍历，又保留防翻页绕过（结果不变仍判死循环）。
    // 注意：M4 的 noProgressCallStreak 仍只认文件写入，不受此豁免影响（conv33 防回归不变）。
    const isPathKeyedRead = PATH_KEYED_LOOP_TOOLS.has(toolName);
    if (resultFingerprint !== undefined && !isError) {
      if (
        sameLoop &&
        this.lastResultFingerprint !== null &&
        resultFingerprint !== this.lastResultFingerprint &&
        // 检索类工具跳过「结果变化=进展」豁免：同参数重复搜索不是轮询式推进。
        !NO_RESULT_PROGRESS_TOOLS.has(toolName)
      ) {
        resultProgress = true;
        this.hfpTrueCount++; // 与 hfp 判真同口径计一次「进展」
        this.lastProgressSeq = this.stepCount;
      }
      // 同循环更新指纹；不同循环（换 key）把它当新起点。
      this.lastResultFingerprint = resultFingerprint;
    } else if (!sameLoop) {
      this.lastResultFingerprint = null;
    }
    // 保留变量供日志/诊断用（isPathKeyedRead 现仅用于说明读工具也走上面的豁免）。
    void isPathKeyedRead;

    // ── 阶段 2a 判据②：连续 todo_write 且中间无其他工具、状态无变化 ──────
    // 不看措辞：即使 content 措辞变了（loopKey 变），只要连续写 todo、status 无变化，
    // 就累加。健康 agent 一定会夹读/写文件——那些工具会打断计数。
    if (toolName === TODO_TOOL && !isError) {
      if (hfpTrue || resultProgress) {
        this.consecutiveTodoNoChange = 0;
      } else {
        this.consecutiveTodoNoChange += 1;
      }
    } else {
      // 中间夹了任何非 todo 工具（含失败 todo）→ 打断连续性。
      this.consecutiveTodoNoChange = 0;
    }

    if (isError) {
      // 失败交给路径1（repeated_failure）判定；成功无进展的 streak 保持不动。
    } else if (hfpTrue || resultProgress) {
      // 同循环内真进展（todo 状态推进 / 工具结果变化）：从 0 重新累积。
      this.streak = 0;
      this.stageReported.clear();
      this.detectorReported.clear();
      this.oscillationReported = false;
      this.ledger = null;
    } else if (sameLoop) {
      this.streak += 1;
    } else {
      // 真换策略（不同 key）→ 从 1 重新计；清级别与账本。
      this.streak = 1;
      this.stageReported.clear();
      this.detectorReported.clear();
      this.oscillationReported = false;
      this.ledger = null;
    }
    // 判据③的防误杀闸门：任何真进展（hfp / 结果变化）都重置无进展步数。
    if (!isError && (hfpTrue || resultProgress)) this.stepsSinceProgress = 0;
    else this.stepsSinceProgress++;
    this.lastLoopKey = loopKey;

    // M4（第十一批 F1 收紧）：无进度止损计数只认「工作区内文件写入」这一种真产出。
    // 原判据把 todo 状态变化(hfpTrue)与工具结果变化(resultProgress)也当进展清零，
    // conv33 实证这两个源会把计数反复清零、使止损永不触发：todo_write 全程 0 次，
    // 但只读 bash/list_dir/search_history 的结果指纹每次都变 → resultProgress 恒真。
    // 结果变化不是文件产出（"文件 MISSING"换成另一种写法仍是 MISSING），
    // todo 状态变化也不是工作区产物 —— 两者都不再解锁止损。
    // 注：主 streak / stepsSinceProgress 的 hfp/resultProgress 防误杀逻辑保持原样，
    // 这里只收紧 M4 专用计数，不影响 A-B-A-B 分级纠正与判据②。
    if (!isError && FILE_WRITE_TOOLS.has(toolName)) {
      // conv60 修复：重复写「同一内容」（结果指纹与上次写入相同）不算真进展，不清零止损计数。
      // 实测 conv60：write_file 反复写同样内容 6 次、指纹恒为 ccba9863，旧逻辑每次清零 →
      // no_progress_limit 永不触发 → 任务写完文件后无限 write→read 验证循环、5 分钟不收尾。
      // 无指纹信息时（旧测试 / fixture）保持原行为无条件清零，向后兼容。
      const repeatedWrite =
        resultFingerprint !== undefined &&
        this.lastWriteFingerprint !== null &&
        resultFingerprint === this.lastWriteFingerprint;
      if (resultFingerprint !== undefined) this.lastWriteFingerprint = resultFingerprint;
      if (!repeatedWrite) {
        this.noProgressCallStreak = 0;
        this.noProgressReported = false;
        // conv44 修复：真正落盘后，分级纠正计数与去重都清零（下一轮空转可重新获得 warn/block 提醒）。
        this.noProgressGradeStreak = 0;
        this.noProgressGradeReported.clear();
      }
    } else if (!isError) {
      this.noProgressCallStreak += 1;
    }
    // conv44 修复：分级纠正计数——尊重 resultProgress 豁免（合法轮询结果每次变＝真进展，不清零会误杀）。
    if (isError || FILE_WRITE_TOOLS.has(toolName)) {
      // 失败 / 文件写入不走 no_progress 分级累加（写入已在上面分支清零）
    } else if (hfpTrue || resultProgress) {
      this.noProgressGradeStreak = 0;
    } else {
      this.noProgressGradeStreak += 1;
    }

    // A-B-A-B 震荡检测（独立语义，不让一个 hash 承担两种职责）。
    this.recentKeys.push(loopKey);
    if (this.recentKeys.length > 4) this.recentKeys.shift();

    // M1（第七批）：维护"模型无视纠正仍打转"的连续计数。
    // 判据：本步之前 stageReported 非空（已经 warn/block 过），但模型仍在同一 loopKey 上
    // 成功无进展地继续 → correctionStreak+1；真进展/换策略时随 stageReported.clear() 一起清零。
    // 只在非 error、同循环、且已达 warn 级（stageReported 有 warn/block）时累加，
    // 避免把偶发单次纠正或失败重试误判为"无视纠正"。
    if (!isError && sameLoop && this.stageReported.size > 0) {
      this.correctionStreak += 1;
      this.correctionLoopKey = loopKey;
    } else if (!isError && (hfpTrue || resultProgress || !sameLoop)) {
      this.correctionStreak = 0;
      this.correctionLoopKey = null;
    }

    // 每一步都打点：streak / loopKey / 是否 hfp 判真，字段名固定，便于 grep。
    // resultFingerprint 只记哈希、不记原文：让事故回放与 shadow 会话自带真实结果取证，
    // 不必再回头查 agent_events.tool_end.output（阶段 2a 尾巴 2 新增）。
    if (!this.silent) {
      logEvent({
        level: "debug",
        source: "agent",
        event: "agent.doom_loop.step",
        message: `streak=${this.streak} loopKey=${loopKeyLabel(loopKey)} hfp=${hfpTrue}`,
        detail: {
          conversationId: this.convId,
          toolName,
          streak: this.streak,
          loopKey,
          hfp: hfpTrue,
          isError,
          ...(resultFingerprint !== undefined ? { resultFingerprint } : {}),
        },
      });
    }
  }

  /** 当前连续同 key 成功次数（诊断/测试用，不改变状态）。 */
  currentStreak(): number {
    return this.streak;
  }

  /** hasForwardProgress 判真累计次数（诊断/测试用，排除 hfp 死代码）。 */
  hfpProgressCount(): number {
    return this.hfpTrueCount;
  }

  /**
   * 自动续跑 / messages 重排时的 turn 边界：只重置 turn 级字段，
   * 会话级 doom 状态（streak/lastLoopKey/progressBaseline/账本）一律保留 —— 
   * 否则每轮 reset() 会把计数清零，闸门又废了（阶段 1 负向测试覆盖）。
   */
  onTurnBoundary(): void {
    this.stepCount = 0;
    this.tokenCount = 0;
    this.startTime = Date.now();
  }

  /** 记录 token 消耗。 */
  recordTokens(tokens: number): void {
    this.tokenCount += tokens;
  }

  /**
   * 检查是否命中 doom-loop。
   *
   * 返回 null = 没问题；返回 DoomLoopSignal = 命中了，调用方应注入换策略指令。
   */
  check(): DoomLoopSignal | null {
    // 预算硬顶（主兜底，不依赖模式识别）
    const budgetHit = this.checkBudget();
    if (budgetHit) return budgetHit;

    // 模式识别（提前打断）——同 loopKey 的重复走这里（streak 分级）。
    const patternHit = this.checkPattern();
    if (patternHit) return patternHit;

    // conv44 修复：no_progress 分级纠正（warn/block）——仅在 streak 路径未命中时兜底。
    // 换 query/换 pattern 的空转 loopKey 每次不同、streak 恒1，上面 checkPattern 抓不到，
    // 才靠这条独立于 loopKey 的计数中途提醒去写文件。同 loopKey 的重复已被上面接走，不会被抢。
    const noProgressGrade = this.checkNoProgressGrade();
    if (noProgressGrade) return noProgressGrade;

    // M4：无进度止损（独立于 200 硬顶，提前交接）
    const noProgressHit = this.checkNoProgressLimit();
    if (noProgressHit) return noProgressHit;

    return null;
  }

  /** conv44 修复：基于 noProgressCallStreak 的分级纠正（不依赖 loopKey）。
   *  到达 warnAt/blockAt 各上报一次 repeated_no_progress(warn/block)，
   *  由 agent.ts 既有的 isCorrection 回灌链路把纠正消息注入给模型，让它换策略去写文件。
   *  stop 仍由 checkNoProgressLimit 兜底，本方法永远不返回 stop。 */
  private checkNoProgressGrade(): DoomLoopSignal | null {
    // streak 分级已激活（同 loopKey 重复）时不再插嘴——那条路径本就在逐级提醒，
    // 避免 no_progress 的 warn 混进它的 warn→block→abort 序列（边界6 回归）。
    if (this.stageReported.size > 0) return null;
    // 与 noProgressCallStreak 同源（只认文件写入清零），不依赖 loopKey 与结果指纹：
    // 实测 462 每次换一条 bash type / dir 命令，工具结果指纹都不同 → resultProgress 恒真，
    // 原 noProgressGradeStreak 被反复清零 → 连续 20+ 次只读空转却一次 warn 都没发。
    // 分级纠正只是温和提醒、不中断任务，且 noProgressGradeReported 保证每级只报一次。
    const n = this.noProgressCallStreak;
    // 到了 block 阈值且还没报过 block → 更高级优先
    if (n >= this.noProgressBlockAt && !this.noProgressGradeReported.has("block")) {
      this.noProgressGradeReported.add("block");
      return {
        type: "repeated_no_progress",
        reason: `连续 ${n} 次调用只读检索、无文件写入（已到无进度制止级）`,
        action: "interrupt",
        stage: "block",
        streak: n,
        loopKey: "未识别到固定模式",
        detector: "streak",
        correctionHint: NO_PROGRESS_CORRECTION_HINT,
      };
    }
    if (n >= this.noProgressWarnAt && !this.noProgressGradeReported.has("warn")) {
      this.noProgressGradeReported.add("warn");
      return {
        type: "repeated_no_progress",
        reason: `连续 ${n} 次调用只读检索、无文件写入（无进度预警）`,
        action: "warn",
        stage: "warn",
        streak: n,
        loopKey: "未识别到固定模式",
        detector: "streak",
        correctionHint: NO_PROGRESS_CORRECTION_HINT,
      };
    }
    return null;
  }

  /** M4：连续 noProgressCallLimit 次调用无 todo 状态变化、无文件写入 → 无进度止损。 */
  private checkNoProgressLimit(): DoomLoopSignal | null {
    if (!this.noProgressReported && this.noProgressCallStreak >= this.noProgressCallLimit) {
      this.noProgressReported = true;
      return {
        type: "no_progress_limit",
        reason: `连续 ${this.noProgressCallStreak} 次调用无 todo 状态变化、无文件写入（无进度止损）`,
        action: "stop",
        // G1：三字段填实际值，避免交接卡诊断行显示 ? / - 占位符。
        // M4 判据按"无进度调用次数"止损、不依赖固定循环签名，故 loopKey 显式标注为未识别模式。
        streak: this.noProgressCallStreak,
        loopKey: "未识别到固定模式",
        stage: "abort",
        // 交接卡诊断行要显示真实阈值（可配），不能套用 repeated_no_progress 的写死 9。
        limit: this.noProgressCallLimit,
      };
    }
    return null;
  }

  /** 预算硬顶检查。 */
  private checkBudget(): DoomLoopSignal | null {
    if (this.maxSteps > 0 && this.stepCount >= this.maxSteps) {
      return {
        type: "budget_exhausted",
        reason: `步数预算耗尽（${this.stepCount}/${this.maxSteps}）`,
        action: "stop",
      };
    }
    if (this.maxTokens > 0 && this.tokenCount >= this.maxTokens) {
      return {
        type: "budget_exhausted",
        reason: `token 预算耗尽（${this.tokenCount}/${this.maxTokens}）`,
        action: "stop",
      };
    }
    if (this.maxTimeMs > 0 && Date.now() - this.startTime >= this.maxTimeMs) {
      return {
        type: "budget_exhausted",
        reason: `时间预算耗尽（${Math.round((Date.now() - this.startTime) / 1000)}s/${this.maxTimeMs / 1000}s）`,
        action: "stop",
      };
    }
    return null;
  }

  /**
   * 模式识别检查（调度器）。按顺序跑 5 条独立判据，任一命中立即返回。
   *
   * 每条判据拆成独立方法（纯重构，行为不变）——恢复 bisect 能力：哪条判据
   * 引入回归，可单独 git bisect 到那个方法，而不是在一坨 checkPattern 里捞。
   * 顺序与去重语义严格保持原样：
   *   路径1 失败重试 → 判据② 连续 todo → 判据③ distinct≤2 → 路径2 streak 分级 → 路径3 震荡。
   *
   * 关键（阶段 1）：成功无进展分级不能挂在 signature 快筛之后 —— 否则模型删个
   * 字段改了签名就能绕过；故路径1 的 signature 快筛只管失败重试，成功路径走 loopKey。
   */
  private checkPattern(): DoomLoopSignal | null {
    if (this.calls.length < this.repeatThreshold) return null;
    return (
      this.checkRepeatedFailure() ??
      this.checkRepeatedSpilled() ??
      this.checkConsecutiveTodo() ??
      this.checkDistinctKeys() ??
      this.checkStreak() ??
      this.checkOscillation()
    );
  }

  /** 路径 1：失败重试（签名精确相等 + 最后一次 error，原有逻辑，不动）。 */
  private checkRepeatedFailure(): DoomLoopSignal | null {
    const recent = this.calls.slice(-this.repeatThreshold);
    const firstSig = recent[0]!.signature;
    const allSameSig = recent.every((c) => c.signature === firstSig);
    const lastIsError = recent[recent.length - 1]!.isError;
    if (allSameSig && lastIsError) {
      return {
        type: "repeated_failure",
        reason: `同一操作连续重复 ${this.repeatThreshold} 次且持续失败`,
        action: "interrupt",
        signature: firstSig,
      };
    }
    return null;
  }

  /** M2（第七批）：连续 3 次同一 loopKey 且结果都被转存 → 打转。
   *  转存意味着模型只看到头部摘要、拿不到完整信息，反复重列同一目录是 conv31 的典型症状。 */
  private checkRepeatedSpilled(): DoomLoopSignal | null {
    const THRESHOLD = 3;
    if (!this.detectorReported.has("repeated_spilled") && this.spilledStreak >= THRESHOLD) {
      this.detectorReported.add("repeated_spilled");
      return {
        type: "repeated_spilled",
        reason: `同一操作连续 ${this.spilledStreak} 次结果都被落盘转存（模型只看到头部），疑似打转`,
        action: "interrupt",
        signature: this.calls.length ? this.calls[this.calls.length - 1]!.signature : undefined,
        streak: this.spilledStreak,
        loopKey: this.lastLoopKey ?? undefined,
        detector: "repeated_spilled",
      };
    }
    return null;
  }

  /**
   * 阶段 2a 判据②：连续 todo_write 且中间无其他工具、status 无变化。
   * 不看措辞：content 换词导致 loopKey 变化时，streak 会归 1（路径2 抓不到），
   * 但 consecutiveTodoNoChange 持续累加 → 这里直接判 abort。健康 agent 一定会
   * 夹读/写文件，那条会清零本计数（见 observe），所以不误杀。
   */
  private checkConsecutiveTodo(): DoomLoopSignal | null {
    if (
      !this.detectorReported.has("consecutive_todo") &&
      this.consecutiveTodoNoChange >= PENDING_DOOM_LOOP_ABORT_THRESHOLD
    ) {
      this.detectorReported.add("consecutive_todo");
      // 与路径2 共享 abort 级别去重，避免同一级别被两条判据各上报一次。
      this.stageReported.add("abort");
      const winLoop = this.lastLoopKey ?? "";
      return {
        type: "repeated_no_progress",
        reason: `连续 ${this.consecutiveTodoNoChange} 次 todo_write 且中间无其他工具、状态无变化（不看措辞的打转）`,
        action: "stop",
        stage: "abort",
        streak: this.consecutiveTodoNoChange,
        loopKey: winLoop,
        detector: "consecutive_todo",
      };
    }
    return null;
  }

  /**
   * 阶段 2a 判据③：最近 20 次调用 distinct loopKey ≤ 2 → abort。
   * 覆盖周期 2/3 与换词抖动（A-B-A-B 只 warn 抓不住的）。stepsSinceProgress 保证
   * 健康会话（持续有 hfp/结果进展）不被误杀：最近窗口内有进展就不判。
   */
  private checkDistinctKeys(): DoomLoopSignal | null {
    if (
      !this.detectorReported.has("distinct_keys") &&
      this.calls.length >= PENDING_DOOM_LOOP_WINDOW_SIZE &&
      this.stepsSinceProgress >= PENDING_DOOM_LOOP_WINDOW_SIZE
    ) {
      const distinct = new Set(this.calls.map((c) => c.loopKey)).size;
      if (distinct <= 2) {
        this.detectorReported.add("distinct_keys");
        // 与路径2 共享 abort 级别去重，避免同一级别被两条判据各上报一次。
        this.stageReported.add("abort");
        const winLoop = this.lastLoopKey ?? "";
        return {
          type: "repeated_no_progress",
          reason: `最近 ${PENDING_DOOM_LOOP_WINDOW_SIZE} 次调用仅 ${distinct} 种循环标识（周期循环/换词抖动），且无实质进展`,
          action: "stop",
          stage: "abort",
          streak: this.streak,
          loopKey: winLoop,
          detector: "distinct_keys",
        };
      }
    }
    return null;
  }

  /**
   * 路径 2：成功无进展分级（增量 streak，不再回头重算）。
   * 阶段 1 病根修复：旧实现每步 countTrailingSameLoop(calls, floor) 回头重数，
   * floor 被顶到窗口满值后 streak 恒 0。新实现 streak 在 observe() 里边走边记，
   * 这里只读 this.streak —— 窗口 shift / messages 重排都影响不到它。
   * oh-my-pi 式分级：Warn(5) 提醒 → Block(7) 拦截 → Abort(9) 收尾，每级只上报一次。
   */
  private checkStreak(): DoomLoopSignal | null {
    if (this.noProgressThreshold > 0 && this.streak >= this.noProgressThreshold) {
      const stage = this.stageForStreak(this.streak);
      if (stage) {
        const winLoop = this.lastLoopKey ?? "";
        const winSig = this.calls.length ? this.calls[this.calls.length - 1]!.signature : winLoop;
        // 账本常驻：记录当前循环的 loopKey / 最高级别 / 连续次数，供受保护段跨压缩读取。
        if (!this.ledger || this.ledger.loopKey !== winLoop || this.streak > this.ledger.streak) {
          this.ledger = { loopKey: winLoop, stage, streak: this.streak };
        }
        if (!this.stageReported.has(stage)) {
          this.stageReported.add(stage);
          const action = stage === "abort" ? "stop" : stage === "block" ? "interrupt" : "warn";
          return {
            type: "repeated_no_progress",
            reason: `同一操作连续成功 ${this.streak} 次但无进展（疑似弱模型死循环）`,
            action,
            stage,
            signature: winSig,
            streak: this.streak,
            loopKey: winLoop,
            softGoal: softGoalInWindow(this.calls.slice(-this.noProgressThreshold)),
            detector: "streak",
          };
        }
      }
    }
    return null;
  }

  /**
   * 路径 3：独立的 A-B-A-B 震荡检测（不让一个 hash 承担两种语义）。
   * 两个不同操作交替（A→B→A→B）时 streak 每次都被重置为 1，路径2 抓不到；
   * 这里用单独的 4 键窗口识别，命中一次上报一次（真进展/换策略后由 observe 复位）。
   */
  private checkOscillation(): DoomLoopSignal | null {
    if (!this.oscillationReported && this.recentKeys.length === 4) {
      const [a, b, c, d] = this.recentKeys;
      if (a === c && b === d && a !== b) {
        this.oscillationReported = true;
        return {
          type: "repeated_no_progress",
          reason: `检测到 A-B-A-B 震荡（${loopKeyLabel(a!)} ↔ ${loopKeyLabel(b!)} 交替），无实质进展`,
          action: "warn",
          stage: "warn",
          signature: a,
          loopKey: a,
          detector: "oscillation",
        };
      }
    }
    return null;
  }

  /** 连续成功次数对应的纠正级别；未到 Warn 阈值返回 null。 */
  private stageForStreak(streak: number): LoopStage | null {
    if (streak >= PENDING_DOOM_LOOP_ABORT_THRESHOLD) return "abort";
    if (streak >= PENDING_DOOM_LOOP_BLOCK_THRESHOLD) return "block";
    if (streak >= PENDING_DOOM_LOOP_WARN_THRESHOLD) return "warn";
    return null;
  }

  /**
   * 标记已打断（防止重复打断）。
   * @param signature 触发熔断的操作签名（repeated_* 有）——记进事件 detail，
   *   下次排查"它又在重复什么"直接从日志读，不必再翻 agent_events 表。
   */
  markInterrupted(reason: string, signature?: string): void {
    this.interrupted = true;
    this.interruptReason = reason;
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.doom_loop.interrupt",
      message: reason,
      detail: { conversationId: this.convId, ...(signature ? { signature } : {}) },
    });
  }

  /** 是否已打断。 */
  isInterrupted(): boolean {
    return this.interrupted;
  }

  /** 打断原因。 */
  interruptReasonText(): string | null {
    return this.interruptReason;
  }

  /** 用户发新消息时重置计数（手动继续）。 */
  reset(): void {
    this.calls = [];
    this.stepCount = 0;
    this.tokenCount = 0;
    this.startTime = Date.now();
    this.interrupted = false;
    this.interruptReason = null;
    this.stageReported.clear();
    this.ledger = null;
    // 会话级状态也在用户新消息时硬重置（手动继续）；turn 边界走 onTurnBoundary() 不 reset。
    this.lastLoopKey = null;
    this.streak = 0;
    this.lastProgressSeq = 0;
    this.progressBaseline = null;
    this.recentKeys = [];
    this.oscillationReported = false;
    this.hfpTrueCount = 0;
    this.lastResultFingerprint = null;
    this.lastWriteFingerprint = null;
    this.consecutiveTodoNoChange = 0;
    this.detectorReported.clear();
    this.stepsSinceProgress = 0;
    this.correctionStreak = 0;
    this.correctionLoopKey = null;
    this.spilledStreak = 0;
    this.noProgressCallStreak = 0;
    this.noProgressReported = false;
  }

  /**
   * C1：当前循环的持久账本文本（已重复做什么 + 次数 + 已试过且无效），供受保护段常驻。
   * 没有活跃循环时返回 null；模型真进展 / 换策略 / 用户 reset 后自然消失。
   */
  /** M1（第七批）：连续 warn/block 纠正达到阈值仍无进展时，产出【系统提示级】换策略文本。
   *  由 agent.ts 每轮并入 loopLedger 受保护段（role=user），模型每轮必定可见——
   *  区别于只写 app.log、模型看不到的 1-C 级 warn。三要素：重复动作 / 已尝试路径 / 换策略或提问。
   *  未达阈值返回 null（偶发单次纠正不升级，不误伤）。 */
  systemCorrectionText(): string | null {
    if (this.correctionStreak < PENDING_DOOM_LOOP_WARN_THRESHOLD) return null;
    const what = this.correctionLoopKey ? loopKeyLabel(this.correctionLoopKey) : "同一操作";
    return [
      `【循环告警·系统提示】你已经连续 ${this.correctionStreak} 次无视纠正、仍在原地打转（重复的动作：${what}）。`,
      "已试过且无效：反复列同一目录、重写同一份 todo、改字段换措辞 —— 这些不要再试。",
      "请换一件全新的具体事做；若卡在没有明确完成判据的目标上，用 ask_user 问用户「做到什么程度算完成」。",
    ].join("\n");
  }

  loopLedgerText(): string | null {
    if (!this.ledger) return null;
    const { loopKey, stage, streak } = this.ledger;
    return [
      `- 【循环告警·常驻】同一份待办清单（标识 ${loopKeyLabel(loopKey)}）已连续重写 ${streak} 次、无任何实质进展，已达 ${stage} 级纠正。`,
      `- 已试过且无效：原样重写 todo、改写字段、调整顺序、反复读同一文件 —— 不要再试这些。`,
      `- 请换一件全新的具体事做；若卡在没有完成判据的目标上，用 ask_user 问用户「做到什么程度算完成」。`,
    ].join("\n");
  }

  /** 当前状态快照（shadow 模式记录用）。 */
  snapshot(): {
    stepCount: number;
    tokenCount: number;
    elapsedMs: number;
    interrupted: boolean;
  } {
    return {
      stepCount: this.stepCount,
      tokenCount: this.tokenCount,
      elapsedMs: Date.now() - this.startTime,
      interrupted: this.interrupted,
    };
  }
}

/** 成功无进展循环的纠正级别（oh-my-pi 式 Warn/Block/Abort）。 */
export type LoopStage = "warn" | "block" | "abort";

/** Doom-loop 信号。 */
export interface DoomLoopSignal {
  type: "repeated_failure" | "repeated_no_progress" | "repeated_spilled" | "no_progress_limit" | "budget_exhausted";
  reason: string;
  /** warn=只提醒不拦，interrupt=拦下这次调用回传纠正消息，stop=终止回合。 */
  action: "warn" | "interrupt" | "stop";
  /** 命中重复的签名（repeated_* 有）。 */
  signature?: string;
  /** 成功无进展循环当前级别（仅 repeated_no_progress）。 */
  stage?: LoopStage;
  /** 连续同签名成功的真实次数（仅 repeated_no_progress）。 */
  streak?: number;
  /** 循环身份键（仅 repeated_no_progress），供日志与账本关联。 */
  loopKey?: string;
  /** 卡住的软目标内容（仅 repeated_no_progress，检测到才有），供纠正文案点名。 */
  softGoal?: string | null;
  /** no_progress 分级纠正的专属文案（conv44）：点名"停止只读检索、去读文件写产出"。
   *  warn/block 级 repeated_no_progress 携带时，loopCorrectionPrompt 优先用它。 */
  correctionHint?: string;
  /** 触发阈值（仅 no_progress_limit）：真实生效的无进度止损上限，来自 AGENT_NO_PROGRESS_LIMIT/默认 40。
   *  交接卡诊断行必须用它而非写死 repeated_no_progress 的阈值 9——两个判据阈值不同。 */
  limit?: number;
  /** 阶段 2a：命中的检测器标识，供日志/测试区分是哪条判据触发。 */
  detector?: "streak" | "consecutive_todo" | "distinct_keys" | "oscillation" | "repeated_spilled";
}

/**
 * 生成打断时要注入给模型的强制换策略指令。
 */
export function doomLoopBreakPrompt(signal: DoomLoopSignal): string {
  if (signal.type === "repeated_no_progress") {
    // warn / block 是"推一把继续"，用专门的纠正消息；abort 才强制收尾。
    if (signal.stage === "warn" || signal.stage === "block") {
      return loopCorrectionPrompt(signal);
    }
    return [
      `⚠️ 任务已被强制停止：${signal.reason}`,
      "",
      "同一操作反复成功执行却没有任何进展，说明当前模型无法推进这个任务。",
      "请向用户如实报告：",
      "1. 你反复做了什么、卡在哪里",
      "2. 建议换用工具调用能力更强的模型（当前模型可能不适合多步 Agent 任务）",
      "3. 或把任务拆成更小、更具体的步骤重试",
      "",
      "不要继续原样重试。",
    ].join("\n");
  }
  if (signal.type === "no_progress_limit") {
    return [
      `⚠️ 任务已被强制停止（无进度止损）：${signal.reason}`,
      "",
      "连续大量调用既没有推进 todo 状态、也没有写入任何工作区文件，说明当前做法没有任何产出。",
      "请向用户如实报告：",
      "1. 你反复做了什么、卡在哪里",
      "2. 建议换用更强的模型，或把任务拆成更小、有明确完成判据的步骤",
      "3. 若确实需要继续，发新消息重置计数后再试",
      "",
      "不要原样重试。",
    ].join("\n");
  }
  if (signal.type === "budget_exhausted") {
    return [
      `⚠️ 任务已被强制停止：${signal.reason}`,
      "",
      "你已经用完了本任务的预算。请停止当前操作，向用户报告：",
      "1. 你做到哪一步了",
      "2. 为什么停下来（预算耗尽）",
      "3. 建议用户怎么继续（发新消息重置计数，或调整预算设置）",
    ].join("\n");
  }
  return [
    `⚠️ 你已经连续重复同一操作且持续失败：${signal.reason}`,
    "",
    "请立即换一种方法：",
    "- 如果是命令失败，换一个命令或换一个工具",
    "- 如果是文件路径错，先用 glob/grep 确认正确路径",
    "- 如果思路走不通，向用户求助（用 ask_user）",
    "",
    "不要原样重试同样的操作。",
  ].join("\n");
}

/**
 * 循环纠正消息（Warn/Block 级别）：拦下这次重复调用，把 tool result 换成这段话，
 * 逼模型换视角。对齐 pi-loop-police / oh-my-pi 的 recovery message。
 *
 * 三个要点：
 * 1. 点明它刚刚在重复什么（签名 —— 模型常常没意识到自己在原地打转）；
 * 2. 明确禁止原样再调，并给可执行的替代动作（换工具 / 缩小范围 / 直接收尾）；
 * 3. Block 比 Warn 语气更硬，且这次调用**已被拦下没执行**（terminate:false 让它继续）。
 */
export function loopCorrectionPrompt(signal: DoomLoopSignal): string {
  // conv44 修复：no_progress 分级纠正用专属命令式文案（停止空转检索、立即读文件写产出），
  // 优先于通用的 ask_user/换策略文案——这类任务目标明确，缺的是"落盘动作"不是"完成判据"。
  if (signal.correctionHint) {
    const kind = signal.stage === "block" ? "⛔ 这次调用已被拦下，没有执行。" : "⚠️ 提醒：";
    return kind + signal.correctionHint;
  }
  const sig = signal.signature ? `（重复的操作：${signal.signature.slice(0, 200)}）` : "";
  const head =
    signal.stage === "block"
      ? `⛔ 这次调用已被拦下，没有执行${sig}。你已经连续 ${signal.streak ?? "?"} 次做同一件事却没有任何进展。`
      : `⚠️ 提醒${sig}：你最近连续 ${signal.streak ?? "?"} 次在做同一件事，状态没有变化。`;

  // B2：删掉「如果已做完就直接调用 todo_write 标记完成」这条反向诱导 —— 它会把弱模型
  // 再次推回去写 todo，正好落回循环。改成短、具体、命令式的单一动作，不给选择过载。
  // 检测到卡在软目标（无完成判据）时，首选项改为「问用户」而不是任何形式的再写清单。
  const softGoal = signal.softGoal
    ? `你卡在「${signal.softGoal.slice(0, 80)}」这类没有明确完成标准的目标上。先用 ask_user 问用户「做到什么程度算完成」，拿到判据再继续。`
    : null;

  const primary = signal.stage === "block"
    ? "现在就用 ask_user 说明你卡在哪一项，或直接如实汇报卡点并收尾。不要再调用刚才被拦下的工具。"
    : "现在就用 ask_user 说明你卡在哪里，或换一件全新的具体事做。不要原样再调一次。";

  const lines = [head, ""];
  if (softGoal) lines.push(softGoal, "");
  lines.push(primary);
  if (signal.stage === "block") lines.push("这次调用已被拦下且没有执行；换策略后再继续任务。");
  return lines.join("\n");
}

// ── 结构化交接卡（阶段 1.5：abort 时代码强制落库，不依赖模型自觉）────────────

/**
 * 交接卡的结构化字段。 abort 时由代码强制产出并落库到 agent_events，
 * 同时渲染成文本并入 assistant 消息 content —— 用户一定能看到，
 * 不依赖「terminate 后本没有下一次模型调用来读三段式 prompt」那条脆弱路径。
 */
export interface HandoffCard {
  kind: "doom_loop_handoff";
  /** 独立原因码：doom abort 缺省（渲染时按 doom 默认处理）；2b 工具硬顶为 "max_tool_calls"。进落库 JSON，供 N 账目按 reason 分类。 */
  reasonCode?: string;
  /** 2b 工具预算：已用次数 / 上限；仅 max_tool_calls 卡携带，用于诊断行渲染。 */
  toolCallsUsed?: number;
  toolCallsLimit?: number;
  /** 自定义诊断行：覆盖默认「连续无进展 X 次」文案；缺省时渲染 doom 默认行。 */
  diagnostic?: string;
  /**
   * J1（第五批）：达限时是否存在客观完成信号。必须由调用方依据**客观事件**
   * （notification.run_finished 已发出 / 本次会话新产物落库等）显式传入，绝不从正文关键词推断
   * ——否则 conv25 式谎报（正文自称"跑完了"实则失败）会被误判成功。
   */
  completionEvidence?: { kind: string; detail: string } | null;
  /** J1：有客观完成证据时为 true，渲染文案改「任务已完成（工具调用达上限）」。 */
  completedAtLimit?: boolean;
  reason: string;
  /** 已尝试动作（人类可读：反复做什么）。 */
  attempted: string;
  /** 当前卡点。 */
  blocker: string;
  /** 建议下一步（用户可据此行动）。 */
  suggestion: string;
  /** 连续无进展次数。 */
  streak: number | null;
  /** 循环身份键。 */
  loopKey: string | null;
  /** 卡住的软目标（若有）。 */
  softGoal: string | null;
  stage: LoopStage | undefined;
  at: number;
  /** 第十一批 F2：本次运行的工作区路径（conv33 事后无法确认跑在哪个目录）。 */
  workspace?: string;
}

/** 仅对真正终止回合的信号产出交接卡（abort / 预算耗尽 / 重复失败 stop）。 */
export function isTerminalDoomSignal(signal: DoomLoopSignal): boolean {
  return signal.action === "stop";
}

/**
 * 第十二批 F1（S1c）：命中 doom 信号时，主循环是否必须停止当前 run。
 *
 * 背景：conv33 的 M4 在 18:40:13 触发 action=stop 却没停住运行——之前只靠
 * beforeToolCall 返回的 terminate:true，而 pi-agent-core 的 terminate 语义是
 * 「同一批工具调用全部 terminate 才停」（shouldTerminateToolBatch 用 every），
 * 只 block 命中那一个调用时整批 every=false，循环继续；isInterrupted() 也无消费点。
 * 真正能停的是 run 级 abort（max_tool_calls 分支 session.agent.abort()）。
 *
 * 纯函数：只有终止回合的信号（action=stop）才要求停止；warn/interrupt 是分级纠正，
 * 靠回传纠正消息让模型换策略，不终止 run。独立成可测函数，接线与行为断言共用。
 */
export function doomStopRun(signal: DoomLoopSignal | null): boolean {
  return signal !== null && isTerminalDoomSignal(signal);
}

/** 由终止信号构造结构化交接卡（纯函数，便于单测）。 */
export function buildHandoffCard(signal: DoomLoopSignal, now = Date.now()): HandoffCard {
  const isNoProgress = signal.type === "repeated_no_progress";
  const attempted = isNoProgress
    ? `反复执行同一操作 ${signal.streak ?? "?"} 次（循环标识 ${loopKeyLabel(signal.loopKey ?? "")}），工具每次成功但任务状态无变化`
    : signal.type === "no_progress_limit"
      ? `连续 ${signal.reason.match(/\d+/)?.[0] ?? "?"} 次调用无 todo 状态变化、无文件写入（无进度止损）`
      : signal.type === "budget_exhausted"
        ? "多步执行后耗尽本轮预算（步数 / token / 时间）"
        : "同一操作连续失败后被强制拦下";
  const blocker = signal.softGoal
    ? `卡在「${signal.softGoal.slice(0, 80)}」——这是一个没有明确完成标准的目标`
    : signal.reason;
  const suggestion = isNoProgress
    ? "换用工具调用能力更强的模型重试，或把这个软目标拆成带明确完成判据的小步骤再重跑"
    : signal.type === "no_progress_limit"
      ? "先写入一份具体产出或更新 todo 状态证明有进展；直接发送「继续」会重置计数，但很可能重复同样的循环；如果确实需要继续，请在新会话中写明具体要产出的文件和路径"
      : signal.type === "budget_exhausted"
        ? "发一条新消息重置计数，或调高预算设置后重试"
        : "换一个工具 / 确认正确路径 / 用 ask_user 求助，不要原样重试";
  // no_progress_limit 的诊断行用真实阈值（signal.limit），不再走 renderHandoffCard 里
  // 写死「阈值 9」的通用 fallback（那是 repeated_no_progress 的阈值，套到这里自相矛盾）。
  const diagnostic =
    signal.type === "no_progress_limit"
      ? `连续无进展 ${signal.streak ?? "?"} 次（阈值 ${signal.limit ?? DEFAULT_AGENT_NO_PROGRESS_LIMIT}），循环标识 \`${signal.loopKey ?? "未识别到固定模式"}\`, stage=${signal.stage ?? "-"}`
      : undefined;
  return {
    kind: "doom_loop_handoff",
    reason: signal.reason,
    attempted,
    blocker,
    suggestion,
    diagnostic,
    streak: signal.streak ?? null,
    loopKey: signal.loopKey ?? null,
    softGoal: signal.softGoal ?? null,
    stage: signal.stage,
    at: now,
  };
}

/** 把结构化交接卡渲染成给用户看的文本（落库进 assistant 消息 content）。 */
export function renderHandoffCard(card: HandoffCard): string {
  const diagnostic =
    card.diagnostic ??
    (card.toolCallsUsed != null && card.toolCallsLimit != null
      ? `工具调用 ${card.toolCallsUsed}/${card.toolCallsLimit}（任务运行级上限，>= 触发），reason=${card.reasonCode ?? "max_tool_calls"}`
      : `连续无进展 ${card.streak ?? "?"} 次（阈值 9），循环标识 \`${card.loopKey ?? "-"}\`, stage=${card.stage ?? "-"}`);
  // J1：仅当调用方显式提供了客观完成证据，才把结局从「已中止」升级为「已完成」。
  // 绝不扫描 fullText 关键词——那是模型自称，conv25 已证实会谎报。
  const title = card.completedAtLimit
    ? "## ✅ 任务已完成（工具调用达上限）· 交接说明"
    : "## ⚠️ 任务已中止 · 交接说明";
  const completedNote = card.completedAtLimit
    ? [
        `- **完成依据**：${card.completionEvidence?.kind ?? "客观事件"} —— ${card.completionEvidence?.detail ?? ""}（工具调用已达上限 ${card.toolCallsUsed ?? "?"}/${card.toolCallsLimit ?? "?"}，已据此判定完成）`,
        "",
      ]
    : [];
  const lines = [
    title,
    "",
    ...completedNote,
    `- **已尝试**：${card.attempted}`,
    `- **当前卡点**：${card.blocker}`,
    `- **建议下一步**：${card.suggestion}`,
    `- **诊断数据**：${diagnostic}`,
    ...(card.workspace ? [`- **工作区**：${card.workspace}`] : []),
    "",
    "_（此说明由安全闸门自动生成，非模型自述。）_",
  ];
  return lines.join("\n");
}

/**
 * 阶段 2a 断言⑥②：把交接卡文本并入助手正文，产出真正落库进 messages.content 的字符串。
 * 抽成纯函数，收尾段与测试共用同一段拼接逻辑 —— 断言「落库 content 含交接卡文本」
 * 不再依赖源码字符串比对，而是可直接对真实 db 往返验证。
 */
export function composeAssistantTextWithHandoff(fullText: string, card: HandoffCard): string {
  const cardText = renderHandoffCard(card);
  return fullText.trim() ? `${fullText.trim()}\n\n---\n\n${cardText}` : cardText;
}
