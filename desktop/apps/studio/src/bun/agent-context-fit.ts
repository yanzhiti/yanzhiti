import { foldRepeats } from "./agent-spill";

/**
 * 装配收口：发给模型的东西必须放得进窗口。
 *
 * 为什么需要：压缩流水线里有好几步都在"往上下文里加料"——min-4 保留、压缩守卫补回、
 * 失败自愈、交接指南、checkpoint 提醒——而它们全都不经过预算。window=512 的实测里，
 * 压缩后的装配结果是 671 > 512：请求发出去只会被服务端以 context length exceeded
 * 拒掉，**整轮失败**，用户看到的是一个错，而不是"上下文被压缩过"。
 *
 * 开源实现的共识也是窗口优先：OpenCode 在摘要输入放不下 90% 窗口时"丢最老的消息
 * （带警告），而不是让压缩失败"；Claude Code 在 prompt-too-long 重试时丢最老的
 * 完整消息组。所以这里的契约是：**窗口是硬约束，min-4 是软偏好**。
 * （`compactMessages` 的"预算再紧也留最近 4 条"是它孤立调用时的尽力而为；
 *  最终装配结果由这层收口保证不越界，两边各守一层，不打架。）
 *
 * 卸货顺序 = "最舍不得的反序"：
 *   1. 流水线自己追加的说明（从末尾卸，即追加反序：checkpoint 提醒 → 交接指南 →
 *      自愈提示 → 守卫补回）。它们都是附加物，卸掉不改变上下文的事实内容；
 *   2. 保留区里最老的历史（占位之后、最后一条之前）。
 * 永远保留：开头 protectedHead 条（任务陈述 / 工作台账）、占位说明、最后一条
 * （当前轮次 / 收网结论）。
 *
 * 卸保留区时会同步更正占位文案里"已省略 N 条"的数字——省了几条就说几条，
 * 不能一边卸货一边留着旧数字骗模型。原本没有占位（没发生过压缩就被顶超窗，
 * 例如 3 条以内的超大消息）则补一条，否则模型看到历史缺了一截却不知道为什么。
 *
 * 卸保留区时按**完整的工具回合**卸：如果待卸的消息是 `assistant(tool_calls)`，
 * 则连带它后面紧接着的所有 `toolResult` 一起卸（否则会留下孤儿 toolResult，
 * 真实 OpenAI 兼容服务会 400 —— tool 消息必须紧跟带 tool_calls 的助手消息）。
 * 如果待卸的是孤儿 `toolResult`（对应的 assistant 已被卸掉或不在可卸区间内），
 * 也一并卸掉它 —— 孤儿 toolResult 留在上下文里同样会 400。
 */
import { estimateMessagesTokens } from "./agent-compaction";

/**
 * 冷启动 scale 保守先验（默认 2.5，可用 AGENT_SCALE_PRIOR 配置）。
 *
 * 首轮没有服务端实测 token（measured=0），旧代码把 scale 盲放为 1，
 * 等于相信本地估算——但 estimateTokens 对源码/符号密集文本系统性低估 2.4 倍以上，
 * fitWindow 因此虚胖到接近整个窗口，单条大消息直接超窗（conv25/26/27 三次全败）。
 * 冷启动没有实测时必须先按保守先验收缩，等拿到实测再校准。
 */
export const DEFAULT_SCALE_PRIOR = 2.5;

/**
 * H3（第三批 / 修 F1 缺陷）：overflow 成因分类，纯增量日志字段、不参与 fits 判定。
 * historyTokens 在 fitWindow 的 1.5 倍以内视为单条消息撑爆（single_message），
 * 远超则属历史累积（history_accumulation）——conv29 的 134 次溢出里 133 次 history
 * 达 20k–210k，却全贴「单条消息就超窗」文案，误导监控与诊断。
 */
export type OverflowCause = "single_message" | "history_accumulation";
export function classifyOverflowCause(
  historyTokens: number,
  fitWindow: number,
): OverflowCause {
  if (fitWindow <= 0) return "history_accumulation";
  return historyTokens <= fitWindow * 1.5 ? "single_message" : "history_accumulation";
}

/**
 * 预算 scale = 实测 / 估算，补偿 estimateTokens 对源码/符号密集文本的低估。
 * 冷启动（measured=0）返回保守先验而非 1；有可信实测则完全按实测走，不再套先验。
 *
 * conv39（2026-12-09）方向性 bug 修复：旧实现只在「实测>估算」时校准，
 * 否则（含实测<=估算，即估算高估）落到 else 返回冷启动先验 2.5。于是
 * measured=23624 / estimated=47174（实测远小于估算、服务端根本没报超窗）时，
 * scale 仍被放大到 2.5 → fitWindow 从 32768 折成 9830 → 首轮被误判超窗、
 * 工具砍到 11 个、模型反复探查 40 次被闸门中止。冷启动先验的本意只是
 * 「没有实测时的保守兜底」，既然已有可信实测就绝不能再乘它。
 * - 实测>估算（估算低估）：按 measured/estimated 校准，封顶 8 倍；
 * - 实测<=估算（估算高估或相等）：返回 1，不放大窗口收缩；
 * - 无实测（measured<=0 或 estimated<=0）：返回冷启动先验。
 */
export function resolveBudgetScale(
  measured: number,
  estimatedNow: number,
  prior: number = DEFAULT_SCALE_PRIOR,
): number {
  if (!(measured > 0) || !(estimatedNow > 0)) return prior; // 冷启动无实测
  return measured > estimatedNow ? Math.min(8, measured / estimatedNow) : 1;
}

/**
 * 用**完整 prompt**（消息 + 系统提示 + 工具 schema）校准估算 scale。
 *
 * 服务端返回的 `prompt_tokens` 包含 system 和工具定义；旧调用把它只和「消息估算」
 * 比较，工具越多比值越离谱（82 个工具 ≈ 17k tokens 时 measured/estimated≈10，
 * 被 clamp 到 8），fitWindow 从 ~24k 直接塌到 3072，随后工具被裁到 12 个、模型
 * 丢失指令开始空转。两边必须同口径：分母把固定开销一起算上。
 */
export function resolveBudgetScaleFromPrompt(
  measured: number,
  estimatedMessages: number,
  systemPromptTokens: number,
  toolSchemaTokens: number,
  prior: number = DEFAULT_SCALE_PRIOR,
): number {
  const total =
    Math.max(0, estimatedMessages) +
    Math.max(0, systemPromptTokens) +
    Math.max(0, toolSchemaTokens);
  return resolveBudgetScale(measured, total, prior);
}

/**
 * 硬收口窗口 fitWindow：给模型输出留 reserve，并按 scale 折算到估算口径。
 * 与 makeContextTransform 内联公式保持同一口径。
 */
export function computeFitWindow(
  contextWindow: number,
  scale: number,
  pressure = 1,
): number {
  const outputReserve = Math.min(Math.floor(contextWindow / 4), 8192);
  return Math.max(256, Math.floor(((contextWindow - outputReserve) / scale) * pressure));
}

/** 宽松的消息形状：与 agent-compaction 的 RoughMessage 同一用意。 */
type RoughMessage = { role?: string; content?: unknown };

/** 装配结果的地标：收口需要知道"哪段是压缩产物、哪段是追加物"。 */
export type ContextFitLandmarks<T> = {
  /** 装配好的完整上下文（压缩产物 + 流水线追加物）。 */
  messages: T[];
  /** 压缩产物的条数（任务陈述 + 占位 + 保留区）；之后的都是流水线追加物。 */
  coreLength: number;
  /** 占位消息在压缩产物里的下标；没有占位（没发生过压缩）时为 -1。 */
  placeholderIndex: number;
  /** 压缩已经省略的条数（占位文案里的那个数字）。 */
  dropped: number;
  /**
   * 压缩产物开头**不可卸**的条数（默认 1 = 任务陈述）。
   * 小模型会把「工作台账」插在任务陈述之后（见 agent-working-state.ts），
   * 传 2 表示台账与任务陈述一起受保护 —— 收口卸保留区时不能碰它们。
   */
  protectedHead?: number;
};

/** 工具结果消息：`transformContext` 里是 `toolResult`，线上协议里是 `tool`。 */
function isToolResult(message: RoughMessage | undefined): boolean {
  return message?.role === "toolResult" || message?.role === "tool";
}

/** 助手消息里有没有 tool_calls（工具调用块）。 */
function hasToolCalls(message: RoughMessage | undefined): boolean {
  if (!message || message.role !== "assistant") return false;
  const content = message.content;
  if (!Array.isArray(content)) return false;
  return content.some(
    (part) =>
      part != null && typeof part === "object" && (part as { type?: string }).type === "toolCall",
  );
}

export type ContextFitResult<T> = {
  messages: T[];
  /** 收口时额外卸掉的保留区消息条数（0 = 保留区没动）。 */
  droppedExtra: number;
  /** 收口时卸掉的流水线追加物条数。 */
  removedInjections: number;
  /** 是否放进了窗口。false = 单条消息就超窗，已尽力（调用方应记录警告）。 */
  fits: boolean;
  /** 就地截断了几条超大工具结果（头尾保留、中段省略）。 */
  truncated: number;
};

/**
 * 把装配结果收口到窗口之内。放得下就原样返回（不加消息、不改顺序）。
 *
 * @param makePlaceholder 生成占位消息的闭包（与 `compactMessages` 用的是同一个，
   *   保证收口时补/改的占位与压缩时的文案一致）。第二参数是本次收口**累计被卸的
   *   消息段**（InfiAgent 快照 / summary-strict 机械摘要的事实来源）：收口卸掉的
   *   是保留区历史，调用方同样可以从中提取事实再丢 —— 历史可以丢，事实要沉淀。
   * @param fixedOverheadTokens 不随压缩变化的固定开销（system 提示 + 工具定义 +
   *   输出预留）。这些 token 每轮都发、压缩 messages 砍不掉，必须算进「能否放下」
   *   的判定 —— 否则按 messages-only 估算会误判「放得下」→ 服务端实测超窗拒答。
   *   默认 0 保持单测/既有调用的语义不变。
 */
export function fitContextToWindow<T extends RoughMessage>(
  input: ContextFitLandmarks<T>,
  windowTokens: number,
    makePlaceholder: (dropped: number, droppedMessages?: T[]) => T,
    fixedOverheadTokens = 0,
): ContextFitResult<T> {
  const list: T[] = [...input.messages];
  // 可用给 messages 的额度 = 窗口 − 固定开销；固定开销已经顶满窗口时为 0，
  // over() 恒真，下面的卸载/截断会尽力把 messages 压到最小（空也不够就是 fits:false）。
  const messagesBudget = Math.max(0, windowTokens - Math.max(0, fixedOverheadTokens));
  const over = () => estimateMessagesTokens(list as never[]) > messagesBudget;
  if (!over()) {
    return { messages: list, droppedExtra: 0, removedInjections: 0, fits: true, truncated: 0 };
  }

  // 1) 先卸流水线自己追加的说明：从末尾卸 = 按追加反序卸。
  let removedInjections = 0;
  while (list.length > input.coreLength && over()) {
    list.pop();
    removedInjections += 1;
  }
  if (!over()) {
    return { messages: list, droppedExtra: 0, removedInjections, fits: true, truncated: 0 };
  }

  // 2) 追加物卸完还超窗：卸保留区里最老的历史。
  //    可卸区间 = 占位之后 ~ 最后一条之前；最后一条是当前轮次（或收网结论），
  //    卸了模型就没有可回复的东西了。
  //
  //    按完整的工具回合卸：如果待卸的是 assistant(tool_calls)，连带后面紧接的
  //    toolResult 一起卸（否则留下孤儿 toolResult → 服务端 400）。
  //    如果待卸的是孤儿 toolResult（对应的 assistant 已不在可卸区间里），
  //    也一并卸掉它 —— 孤儿 toolResult 留在上下文里同样会 400。
  let droppedExtra = 0;
  // 收口累计被卸的消息段：占位闭包（快照 / summary-strict 机械摘要）据此沉淀事实。
  const collectedExtra: T[] = [];
  let placeholderIndex = input.placeholderIndex;
  // 开头 protectedHead 条（任务陈述 / 工作台账）永不参与卸货。
  const protectedHead = Math.max(1, Math.floor(input.protectedHead ?? 1));
  while (over()) {
    const firstRemovable = Math.max(
      protectedHead,
      placeholderIndex >= 0 ? placeholderIndex + 1 : protectedHead,
    );
    // 边界必须按**当前列表**算，不能用进循环时的 coreLength：卸货本身会让 list 缩短，
    // 当只剩"保护头 + 占位"仍超窗时（例如系统提示 + 工具声明就顶满小窗口），
    // 按 coreLength 算出的可卸区间早已越界，splice 变成空操作、长度不再变化、
    // over() 永真 —— 死循环（agent-live-check 压缩段卡死的根因）。
    const lastKept = list.length - 1;
    if (firstRemovable >= lastKept) break; // 只剩核心，放不下也没辙

    // count = 这轮卸掉的总条数。
    // 情况 1：待卸的是 assistant(tool_calls) → 连带后面紧接的所有 toolResult。
    // 情况 2：待卸的是孤儿 toolResult → 直接卸（它对应 assistant 已经不在了）。
    // 情况 3：普通消息 → 卸 1 条。
    let count = 1;
    if (hasToolCalls(list[firstRemovable])) {
      let probe = firstRemovable + 1;
      while (probe < list.length && isToolResult(list[probe])) {
        count += 1;
        probe += 1;
      }
    }
    const removed = list.splice(firstRemovable, count);
    collectedExtra.push(...removed);
    droppedExtra += count;
    if (placeholderIndex >= 0) {
      list[placeholderIndex] = makePlaceholder(input.dropped + droppedExtra, [...collectedExtra]);
    } else {
      list.splice(protectedHead, 0, makePlaceholder(droppedExtra, [...collectedExtra]));
      placeholderIndex = protectedHead;
    }
  }

  // 3) 历史卸到只剩核心仍超窗：**单条消息本身就超窗**。最常见的是一条巨型工具结果
  //    （读大文件 / grep 全量输出），整条留着顶爆窗口、整条丢掉又让模型丢失刚做的事。
  //    这里对保留区里最大的 toolResult 就地做「头尾保留、中段省略」截断，把单条压进
  //    窗口。这是"压缩后仍放不下"的最后一道兜底 —— 之前走到这里只能 fits:false 整轮
  //    放弃，表现就是超窗自愈连转 6 次全部无效。截断只削中段，模型仍看到开头与结尾。
  let truncated = 0;
  // M1 护栏（conv25-followup 第二批验收）：单条工具结果的字符上限 = min(24000,
  // 当轮按 fitWindow 推出的单条消息预算)。旧代码按整窗放大到 windowTokens*2，
  // system+tools 固定开销吃满窗口时单条截完仍超预算、seen 耗尽无 victim → fits:false
  // 「单条消息就超窗」（conv28 实测 111 次）。>24000 的落盘转存由 hook 层负责，
  // 这里按 messagesBudget 收紧并预留截断说明文字的 token（CJK ~1 token/字）。
  const SINGLE_OUTPUT_HARD_CAP_CHARS = 24_000;
  const ELLIPSIS_TOKEN_RESERVE = 96;
  const singleBudgetTokens = Math.max(0, messagesBudget - ELLIPSIS_TOKEN_RESERVE);
  const capChars = Math.max(
    600,
    Math.floor(Math.min(windowTokens * 2, singleBudgetTokens * 4, SINGLE_OUTPUT_HARD_CAP_CHARS)),
  );
  const seen = new Set<number>(); // 每条只截一次，避免截断后仍超窗时反复截同一条死循环
  while (over()) {
    let victim = -1;
    let biggest = 0;
    // 扫全部消息（含受保护区）：单条超窗的元凶常常就是受保护工具回合里的巨型结果，
    // 从 protectedHead 起找会跳过它，导致 fits:false 却截无可截。
    for (let i = 0; i < list.length; i += 1) {
      if (seen.has(i) || !isToolResult(list[i])) continue;
      const cost = estimateMessagesTokens([list[i] as never]);
      if (cost > biggest) {
        biggest = cost;
        victim = i;
      }
    }
    if (victim < 0 || biggest < 2) break; // 没有可截的工具结果，真的没辙
    seen.add(victim);
    const msg = list[victim] as { content?: unknown };
    const next = truncateToolResultContent(msg.content, capChars);
    if (!next) continue; // 这条截不动，试试下一条
    list[victim] = { ...msg, content: next } as T;
    truncated += 1;
  }

  return { messages: list, droppedExtra, removedInjections, fits: !over(), truncated };
}

/**
 * 把一条工具结果的 content 压到 capChars 以内：保留头尾、省略中段。
 * content 形如 `[{ type: "text", text: "..." }]`（见 agent-history.ts），也可能是纯字符串。
 * 返回 null 表示这条已经比上限短、截不动。
 */
function truncateToolResultContent(content: unknown, capChars: number): unknown | null {
  if (typeof content === "string") {
    return foldRepeats(content).length <= capChars ? null : headTailEllipsis(foldRepeats(content), capChars);
  }
  if (!Array.isArray(content)) return null;
  let changed = false;
  const next = content.map((part) => {
    if (!part || typeof part !== "object" || (part as { type?: string }).type !== "text") return part;
    const text = (part as { text?: unknown }).text;
    if (typeof text !== "string") return part;
    const folded = foldRepeats(text);
    if (folded.length <= capChars) return part;
    changed = true;
    return { ...(part as object), text: headTailEllipsis(folded, capChars) };
  });
  return changed ? next : null;
}

/** 头尾各留一半、中段换成中文省略说明（提示模型不要当成完整内容）。 */
function headTailEllipsis(text: string, capChars: number): string {
  if (text.length <= capChars) return text;
  const half = Math.floor(capChars / 2);
  const omitted = text.length - capChars;
  return (
    `${text.slice(0, half)}\n\n…（中间约 ${omitted} 字符已省略，保留头尾。` +
    `这是超长工具结果的就地截断，不是完整内容；需要中段请用 grep / offset 分页重新读取。）\n\n` +
    `${text.slice(text.length - half)}`
  );
}
