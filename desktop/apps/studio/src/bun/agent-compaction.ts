/**
 * 上下文压缩（对齐 Claude Code / OpenWork 的 compaction）。
 *
 * 为什么必须有：本地模型上下文通常只有 8k，一个稍微长点的任务（读几个文件 +
 * 跑几轮命令）就会顶到上限 —— 表现是「模型突然胡言乱语」或请求直接报超长。
 * 这里在请求前做一道裁剪：保留任务陈述 + 最近的若干条消息，中间的用一条
 * 说明性消息占位，保证长任务能继续跑下去。
 *
 * 裁剪是确定性的（不额外调模型）：宁可丢中间的细节，也不引入一次可能挂住的
 * 额外推理调用。丢掉的量会在 UI 轨迹里明说，用户不会以为模型"忘了"。
 *
 * token 估算本身住在 `shared/token-estimate.ts`：webview 的流式实时速度用的是
 * 同一套口径，两边不能各写一份。这里原样再导出，老的 import 路径继续可用。
 */
import { estimateMessagesTokens } from "../shared/token-estimate";
import { getMinPruneTokens } from "./min-prune-tokens-detector";
import { extractEvidenceLines, messageTextOf } from "./agent-workspace-snapshot";
export { estimateMessagesTokens, estimateTokens } from "../shared/token-estimate";
/** 压缩结果：新消息数组 + 被省略的条数与压缩前后的估算 token 数。 */
export type CompactionResult<T> = {
  messages: T[];
  /** 被省略的消息条数（0 = 没有压缩）。 */
  dropped: number;
  /** 其中因语义预筛低相关被**优先**丢弃的条数（没有传 lowRelevanceIndices 时为 0）。
   * 这些消息本可以留在预算内，是低相关标记让它们被跳过的 —— 只有这个数才说明
   * 预筛真正生效了，单纯被预算挤掉的不算。 */
  droppedLowRelevance: number;
  /** 被优先丢弃的低相关消息的**原始下标**：调用方据此归因（哪些来自语义预筛、
   * 哪些来自 BM25），compaction 自己只有一个合并集，分不清来源。 */
  droppedLowRelevanceIndices: number[];
  tokensBefore: number;
  tokensAfter: number;
};

/**
 * 压缩只关心「角色 + 正文」，所以约束放宽到这两个字段就够。
 * 用 type alias（不是 interface）是为了吃到隐式索引签名，好接住 AgentMessage 这类
 * 带联合成员的窄类型 —— 否则调用点得先 `as unknown as` 一层，很容易被后人删掉。
 */
export type RoughMessage = { role?: string; content?: unknown };

/** M3（第七批）：判断一条消息是否为「负面结论」工具结果。
 *  这类消息记录"已确认 X 不存在/失败"，被裁掉会让模型丢失"已经试过并失败"的记忆，
 *  转而反复重试同类动作（conv31 的 `Not found: …/bun/agent` 即典型）。
 *  只针对工具结果消息；普通对话即使含负面词也不算（避免把模型自身的措辞保护起来）。 */
export function isNegativeConclusionMessage(message: RoughMessage): boolean {
  if (!isToolResult(message)) return false;
  // 兼容 string content 与 content blocks 两种形态（messageTextOf 只吃后者）。
  let text = "";
  if (typeof message.content === "string") text = message.content;
  else text = messageTextOf(message as { content?: unknown });
  return /not\s*found|不存在|没有找到|no such file|failed|\berror\b|失败/i.test(text);
}

/** 工具结果消息：`transformContext` 里是 `toolResult`，线上协议里是 `tool`。 */
function isToolResult(message: RoughMessage | undefined): boolean {
  return message?.role === "toolResult" || message?.role === "tool";
}

/**
 * 按预算裁剪消息列表：
 * - 开头 `protectedCount` 条永远保留（默认 1 = 任务陈述；小模型还会把「工作台账」
 *   放在任务陈述之后，一起钉住 —— 见 agent-working-state.ts）；
 * - 从后往前保留，直到接近预算；
 * - 中间被省略的部分换成一条说明消息，明确告诉模型"这里断过"。
 *
 * 预算默认按上下文的 60% 算（其余留给系统提示、工具定义和模型的回答）。
 *
 * **语义预筛优先级**：如果传入了 `lowRelevanceIndices`，裁剪时优先保留高相关消息——
 * 低相关的消息在预算已用 80%+ 时被跳过，让预算留给高相关消息。
 *
 * `placeholder` 回调第二参数是**被裁掉的消息段**（InfiAgent 状态快照的数据来源）：
 * 调用方可以用它生成工作区状态快照，钉在占位里 —— 历史可以丢，事实要沉淀。
 */
export function compactMessages<T extends RoughMessage>(
  messages: T[],
  budgetTokens: number,
  placeholder: (dropped: number, droppedMessages: T[]) => T,
  protectedCount = 1,
  lowRelevanceIndices?: Set<number>,
  negativeKeep = 0,
): CompactionResult<T> {
  const tokensBefore = estimateMessagesTokens(messages);
  // 保护段（任务陈述 / 工作台账）+ 占位 + 至少 4 条最近消息：再少就没得裁了。
  const keep = Math.max(1, Math.min(protectedCount, messages.length));
  if (messages.length <= keep + 2 || tokensBefore <= budgetTokens) {
    return {
      messages,
      dropped: 0,
      droppedLowRelevance: 0,
      droppedLowRelevanceIndices: [],
      tokensBefore,
      tokensAfter: tokensBefore,
    };
  }

  const protectedHead = messages.slice(0, keep);
  let used = estimateMessagesTokens(protectedHead);
  const kept: T[] = [];
  const keptIndices = new Set<number>(); // 被保留消息的原始下标（推导"被裁段"用）
  const keptIdxList: number[] = []; // 与 kept 逐位对应（kept 可能因语义预筛有洞，推不出下标）
  // M3：预扫描"最近 negativeKeep 条负面结论工具结果"的原始下标并强制保留。
  // 必须从全量里先挑出来——倒序遍历一旦因预算 break，更早的负面结论就再也够不到。
  const protectedNegativeIdx = new Set<number>();
  if (negativeKeep > 0) {
    let found = 0;
    for (let i = messages.length - 1; i >= keep && found < negativeKeep; i -= 1) {
      if (isNegativeConclusionMessage(messages[i] as RoughMessage)) {
        protectedNegativeIdx.add(i);
        found += 1;
      }
    }
  }
  let droppedLowRelevance = 0; // 本可以留下、因低相关被优先跳过的条数
  const droppedLowRelevanceIdx: number[] = []; // 同上，原始下标（调用方归因用）
  for (let index = messages.length - 1; index >= keep; index -= 1) {
    const message = messages[index]!;
    const cost = estimateMessagesTokens([message]);
    const isProtectedNegative = protectedNegativeIdx.has(index);
    // 至少保留最后 4 条（否则模型看不到刚刚发生了什么）。
    // M3：受保护的负面结论豁免预算 break 与语义预筛，即使超预算也保留。
    if (!isProtectedNegative && kept.length >= 4 && used + cost > budgetTokens) break;
    // 语义预筛：低相关消息在预算紧张时优先跳过（不保留），让预算留给高相关消息。
    // 但前 4 条与受保护的负面结论不受此影响。
    if (
      !isProtectedNegative &&
      kept.length >= 4 &&
      lowRelevanceIndices?.has(index) &&
      used + cost > budgetTokens * 0.8 // 预算已用 80%+ 时才跳过低相关消息
    ) {
      droppedLowRelevance += 1;
      droppedLowRelevanceIdx.push(index);
      continue; // 跳过这条低相关消息，不保留也不计入预算
    }
    kept.unshift(message);
    keptIndices.add(index);
    keptIdxList.unshift(index);
    used += cost;
  }

  // M3：被预扫描选中、但因 break 早于它而漏掉的负面结论，补回 kept（按原始顺序）。
  for (const idx of protectedNegativeIdx) {
    if (!keptIndices.has(idx)) {
      kept.unshift(messages[idx] as T);
      keptIndices.add(idx);
      keptIdxList.unshift(idx);
    }
  }

  // 尾部不能以「工具结果」开头：它的 tool_call 已经被裁掉了，
  // 真实的 OpenAI 兼容服务会因此直接 400（tool 消息必须紧跟带 tool_calls 的助手消息）。
  // 注意角色名：`transformContext` 拿到的是 AgentMessage，工具结果在这里叫 `toolResult`；
  // 线上协议里才叫 `tool`。两个都认，免得哪天又只匹配到其中一个。
  // M3：该守卫不得删掉受保护的负面结论（否则"已试过失败"的记忆又丢了）。
  while (kept.length > 1 && isToolResult(kept[0]) && !protectedNegativeIdx.has(keptIdxList[0]!)) {
    kept.shift();
    keptIndices.delete(keptIdxList.shift()!);
  }

  const dropped = messages.length - kept.length - keep;
  if (dropped <= 0) {
    return {
      messages,
      dropped: 0,
      droppedLowRelevance: 0,
      droppedLowRelevanceIndices: [],
      tokensBefore,
      tokensAfter: tokensBefore,
    };
  }
  // 被裁段 = 保护头之后、没被保留的所有消息（含被语义预筛跳过的）。
  const droppedMessages = messages.filter((_, index) => index >= keep && !keptIndices.has(index));
  const compacted = [...protectedHead, placeholder(dropped, droppedMessages), ...kept];
  return {
    messages: compacted,
    dropped,
    droppedLowRelevance,
    droppedLowRelevanceIndices: droppedLowRelevanceIdx,
    tokensBefore,
    tokensAfter: estimateMessagesTokens(compacted),
  };
}

/**
 * 「按路径复用」的工具：同一路径的旧结果可以被更新的结果取代。
 * 只收 **幂等且按路径取值** 的读工具 —— `grep` / `glob` 每次参数不同，结果互不取代。
 */
const PATH_KEYED_READ_TOOLS = new Set(["read_file", "list_dir"]);

export type PruneResult<T> = {
  messages: T[];
  /** 被替换成占位的工具结果条数（0 = 没有可省）。 */
  pruned: number;
  tokensSaved: number;
};

function readKey(name: string, args: unknown): string | null {
  if (!PATH_KEYED_READ_TOOLS.has(name)) return null;
  if (!args || typeof args !== "object") return null;
  const path = (args as Record<string, unknown>).path;
  return typeof path === "string" && path ? `${name}\u0000${path}` : null;
}

/** 整份读取（没有 offset / limit）才敢说"旧的那份没有信息量了"。 */
function isWholeRead(name: string, args: unknown): boolean {
  if (name !== "read_file") return true;
  const record = (args ?? {}) as Record<string, unknown>;
  return record.offset == null && record.limit == null;
}

/**
 * 把「同一份文件更早的读取结果」换成占位，不调模型、不改顺序、不删消息。
 *
 * 为什么需要：本地窗口只有 8k，而 Agent 很爱把同一个文件读上三四遍
 * （改一行 → 重读 → 再改 → 再读）。这些旧副本占了窗口的大头，却没有任何
 * 增量信息 —— 后面那次完整读取已经包含了它们。
 *
 * 安全性来自判据本身：**只有更新的那次是整份读取**时，才认为旧副本可省。
 * 反过来（最新一次只读了 40-60 行）绝不动旧的那次全量读取 —— 那会真的丢内容。
 * 只替换 `content`，消息本身留在原位，工具调用与结果的配对不受影响。
 */
export function pruneSupersededReads<T extends RoughMessage>(
  messages: T[],
  placeholder: (path: string) => string,
): PruneResult<T> {
  if (messages.length < 3) return { messages, pruned: 0, tokensSaved: 0 };

  // 先按 toolCallId 找回每次调用的工具名与参数（结果消息上只有 id 和工具名）。
  const callArgs = new Map<string, { name: string; args: unknown }>();
  for (const message of messages) {
    if (message.role !== "assistant" || !Array.isArray(message.content)) continue;
    for (const part of message.content as {
      type?: string;
      id?: string;
      name?: string;
      arguments?: unknown;
    }[]) {
      if (
        part?.type === "toolCall" &&
        typeof part.id === "string" &&
        typeof part.name === "string"
      ) {
        callArgs.set(part.id, { name: part.name, args: part.arguments });
      }
    }
  }

  // 从后往前走：记住哪些 key 已经被"更完整的一次读取"覆盖过。
  const covered = new Set<string>();
  const replaceAt = new Map<number, string>();
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index]!;
    if (!isToolResult(message)) continue;
    const fields = message as { toolName?: unknown; toolCallId?: unknown };
    const toolName = typeof fields.toolName === "string" ? fields.toolName : undefined;
    const toolCallId = typeof fields.toolCallId === "string" ? fields.toolCallId : undefined;
    const call = toolCallId ? callArgs.get(toolCallId) : undefined;
    const name = call?.name ?? toolName;
    if (!name) continue;
    const key = readKey(name, call?.args);
    if (!key) continue;
    if (covered.has(key)) {
      replaceAt.set(index, key.split("\u0000")[1] ?? "");
      continue;
    }
    if (isWholeRead(name, call?.args)) covered.add(key);
  }
  if (replaceAt.size === 0) return { messages, pruned: 0, tokensSaved: 0 };

  const before = estimateMessagesTokens(messages);
  const next = messages.map((message, index) => {
    const path = replaceAt.get(index);
    if (path === undefined) return message;
    return { ...message, content: [{ type: "text", text: placeholder(path) }] } as unknown as T;
  });
  const saved = before - estimateMessagesTokens(next);
  const minPrune = getMinPruneTokens(messages.length, replaceAt.size, before);
  if (saved < minPrune) return { messages, pruned: 0, tokensSaved: 0 };
  return { messages: next, pruned: replaceAt.size, tokensSaved: saved };
}

/**
 * Rolling Drop（对齐 arXiv:2610.28577 AKV 的 Tool-Response Rolling Drop，文本级近似）。
 *
 * 保留**全部 assistant 消息**（模型自己的推理/决策是高价值），仅保留**最近 keepN 条**
 * 工具响应的原文，更早的工具响应替换为极短占位。工具响应通常占轨迹 60-80% token，
 * 这一步省下的量直接减少 prefill 计算量。
 *
 * **白名单 + 保护窗**（对齐 CodeArts Agent agentkernel 的 history_prune）：
 * - 只有**只读类工具**的旧结果才允许丢（read_file / list_dir / grep / glob / search_history；
 *   bash / execute 仅当命令本身是只读时）。edit_file / write_file 等有副作用的工具结果
 *   是"我改了什么"的唯一凭据，丢了模型就不知道自己做过什么 —— 一律不碰。
 * - 未知名单里的工具按**不可丢**处理（fail-closed）：新工具默认受保护，宁可少省 token，
 *   也不静默丢掉不知道内容的输出。
 * - 保护窗：最近一轮**用户指令**之后的工具结果不丢（用户刚下完指令模型的头几个动作
 *   最珍贵）。整段历史只有开头一条任务陈述时（单目标长任务）保护窗等于全部工具结果，
 *   会让 rolling drop 失效 —— 此时退化为仅靠 keepN 的近因保护（CodeArts 单轮场景同样如此）。
 *
 * **证据保留**（SoL-Pi Evidence-Preserving Reducer）：被丢的工具响应若含错误证据
 * （报错原文 / 退出码），占位里保留精简证据行——整条丢弃等于把唯一的排障凭据丢掉，
 * 模型之后只能盲试。每条至多 1 行、全程至多 10 行，避免证据自己把窗口吃回来。
 *
 * 与 `pruneSupersededReads` 的区别：prune 只处理「同路径被整份覆盖」的窄场景；rolling
 * drop 处理「所有超过 N 条的工具响应」宽场景。两者可叠加。
 *
 * **必须搭摘要的车**：原地替换 content 同样使替换点之后的 `cache_prompt` 失效，所以不能
 * 单独做（在缓存命中高的会话里是负优化）。只在摘要**确定要执行**之后、摘要调用之前做
 * —— 摘要本来就破坏缓存，同次请求里顺手做不额外增加失效次数。
 */

/** 只读工具白名单：这些工具的旧结果可以放心丢（信息已被最新一次覆盖或本就廉价可重取）。 */
const READONLY_DROP_TOOLS = new Set(["read_file", "list_dir", "grep", "glob", "search_history"]);

/** bash / execute 的只读命令前缀（对齐 CodeArts agentkernel 的白名单口径）。 */
const BASH_READONLY_PREFIXES = [
  "ls",
  "find",
  "rg",
  "grep",
  "cat",
  "head",
  "tail",
  "wc",
  "pwd",
  "which",
  "dir",
  "get-content",
  "select-string",
  "type",
];

/**
 * 判定一个工具结果是否允许被 rolling drop / AKV 丢掉。
 * 白名单外（含副作用的、未知的）一律 false —— fail-closed。
 */
export function isDroppableToolResult(name: string, args: unknown): boolean {
  if (READONLY_DROP_TOOLS.has(name)) return true;
  if (name === "bash" || name === "execute") {
    const command = (args as { command?: unknown } | null | undefined)?.command;
    if (typeof command !== "string") return false;
    const first = command.trim().split(/\s+/)[0]?.toLowerCase() ?? "";
    return first.length > 0 && BASH_READONLY_PREFIXES.includes(first);
  }
  return false;
}

/**
 * 保护窗起点：最近一条用户消息的下标；它就是整段历史的开头（单指令会话）时返回 -1
 * （不启用回合保护，避免保护窗覆盖全部工具结果使 rolling drop 失效）。
 */
function userTurnProtectedFrom(messages: RoughMessage[]): number {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index]?.role === "user") return index > 0 ? index : -1;
  }
  return -1;
}

export function rollingDropToolResults<T extends RoughMessage>(
  messages: T[],
  keepN: number,
  placeholder: (toolName: string) => string,
): { messages: T[]; dropped: number; tokensSaved: number; skippedProtected: number } {
  if (messages.length < 3 || keepN <= 0)
    return { messages, dropped: 0, tokensSaved: 0, skippedProtected: 0 };

  // 按 toolCallId 找回每次调用的工具名与参数（白名单判定需要参数，比如 bash 的 command）。
  const callArgs = new Map<string, { name: string; args: unknown }>();
  for (const message of messages) {
    if (message.role !== "assistant" || !Array.isArray(message.content)) continue;
    for (const part of message.content as {
      type?: string;
      id?: string;
      name?: string;
      arguments?: unknown;
    }[]) {
      if (
        part?.type === "toolCall" &&
        typeof part.id === "string" &&
        typeof part.name === "string"
      ) {
        callArgs.set(part.id, { name: part.name, args: part.arguments });
      }
    }
  }

  // 从后往前收集工具响应的索引：toolResultIdx[0] 是最近一条。
  const toolResultIdx: number[] = [];
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    if (isToolResult(messages[i])) toolResultIdx.push(i);
  }
  // 前 keepN 条是最近的、要保留的；slice(keepN) 是更早的、要替换的。
  const toReplace = toolResultIdx.slice(keepN);
  if (toReplace.length === 0) return { messages, dropped: 0, tokensSaved: 0, skippedProtected: 0 };

  const protectedFrom = userTurnProtectedFrom(messages);
  const ROLLING_EVIDENCE_BUDGET = 10;
  let evidenceBudget = ROLLING_EVIDENCE_BUDGET;
  // ObservationPack 句柄（SoL-Pi arXiv:2609.20519）：被丢的大输出不只是一句
  // "已省略"——保留**原文规模 + 读回路径 / 精确取回编号**，模型能判断值不值得找回、
  // 找回的路也是明确的。句柄有全程预算，防止它自己把窗口吃回来。
  const HANDLE_BUDGET = 20;
  let handleBudget = HANDLE_BUDGET;
  let skippedProtected = 0;
  const replaceSet = new Set<number>();
  for (const index of toReplace) {
    if (protectedFrom >= 0 && index >= protectedFrom) {
      skippedProtected += 1; // 用户刚下完指令后的工具结果，保护窗内不丢
      continue;
    }
    const fields = messages[index] as { toolName?: unknown; toolCallId?: unknown };
    const call =
      typeof fields.toolCallId === "string" ? callArgs.get(fields.toolCallId) : undefined;
    const name = call?.name ?? (typeof fields.toolName === "string" ? fields.toolName : undefined);
    if (!name || !isDroppableToolResult(name, call?.args)) {
      skippedProtected += 1; // 白名单外（副作用工具 / 未知名单）fail-closed
      continue;
    }
    replaceSet.add(index);
  }
  if (replaceSet.size === 0) return { messages, dropped: 0, tokensSaved: 0, skippedProtected };
  const before = estimateMessagesTokens(messages);
  const next = messages.map((message, index) => {
    if (!replaceSet.has(index)) return message;
    const fields = message as { toolName?: string; toolCallId?: string };
    const name = fields.toolName ?? "tool";
    let text = placeholder(name);
    const original = messageTextOf(message.content);
    if (evidenceBudget > 0) {
      const evidence = extractEvidenceLines(original, 1);
      if (evidence.length > 0) {
        evidenceBudget -= evidence.length;
        text += `\n（丢弃前保留关键证据：${evidence.join("；").replace(/\n/g, " ｜ ")}）`;
      }
    }
    if (handleBudget > 0 && original.length > HANDLE_MIN_CHARS) {
      handleBudget -= 1;
      // 转存文件路径（若当初输出超 24K 被转存过，truncateForModel 的文案里有绝对路径）。
      const spill = /完整输出已经存到 (.+?)，/.exec(original)?.[1];
      const handle = spill
        ? `完整原文已存到 ${spill}（read_file 可分页读取）`
        : fields.toolCallId
          ? `凭 search_history 的 tool_call_id=${fields.toolCallId} 可精确取回`
          : "需要时可用 search_history 关键词检索";
      text += `\n（此响应原文约 ${original.length} 字符，${handle}。）`;
    }
    return { ...message, content: [{ type: "text", text }] } as unknown as T;
  });
  const saved = before - estimateMessagesTokens(next);
  if (saved < 1) return { messages, dropped: 0, tokensSaved: 0, skippedProtected };
  return { messages: next, dropped: replaceSet.size, tokensSaved: saved, skippedProtected };
}

/** 超过这个字符数的输出才值得带句柄（小输出句柄的开销比原文还贵）。 */
const HANDLE_MIN_CHARS = 4000;

/**
 * B5 AKV 缓存工程协议（arXiv:2610.28577）：算出 `drop_message` / `reposition` 操作。
 *
 * 与 `rollingDropToolResults` 同源策略（保留最近 N 条工具响应），但输出的是 **KV 级操作**
 * 而非文本替换 —— 历史文本不动，只排除 KV，前缀缓存始终命中。需要 AKV System（SGLang fork）
 * 执行。AKV 是 SGLang-based，YANZHITI 已有 `runtimes/sglang.ts`，协议只是 payload 附加两个
 * JSON 字段，可在 TS 侧实现无需 Python 包。
 *
 * 协议格式（OpenAI 兼容 payload 附加字段，见 github.com/thu-nics/AKV README）：
 * - `drop_message`: `{"<trigger_idx>": [<drop_idx>, ...]}` —— 处理到 trigger_idx 后 drop 这些消息的 KV
 * - `reposition`: `[<trigger_idx>, ...]` —— 处理到这些 idx 后 compact 保留 token 的位置编码
 *
 * 集成点：pi-ai 请求组装层的扩展点（需支持 extra_body 或自定义字段注入），仅对 sglang 引擎
 * + `AGENT_AKV_PROTOCOL="sglang"` 生效。支持 Qwen3 / GPT-OSS / MiniMax-M2 架构。
 */
export function buildAkvOperations(
  messages: RoughMessage[],
  keepN: number,
): { drop_message: Record<string, number[]>; reposition: number[] } {
  const drop_message: Record<string, number[]> = {};
  const reposition: number[] = [];
  if (keepN <= 0 || messages.length < 3) return { drop_message, reposition };
  // 白名单（与 rollingDropToolResults 同口径）：KV 级 drop 等于让模型看不见这条结果，
  // 副作用工具 / 未知名单的结果一律不进 drop_message —— fail-closed。
  const callArgs = new Map<string, { name: string; args: unknown }>();
  for (const message of messages) {
    if (message.role !== "assistant" || !Array.isArray(message.content)) continue;
    for (const part of message.content as {
      type?: string;
      id?: string;
      name?: string;
      arguments?: unknown;
    }[]) {
      if (
        part?.type === "toolCall" &&
        typeof part.id === "string" &&
        typeof part.name === "string"
      ) {
        callArgs.set(part.id, { name: part.name, args: part.arguments });
      }
    }
  }
  // 从后往前找工具响应 index
  const toolResultIdx: number[] = [];
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    if (messages[i]?.role === "toolResult" || messages[i]?.role === "tool") toolResultIdx.push(i);
  }
  if (toolResultIdx.length <= keepN) return { drop_message, reposition };
  // 保护窗（与 rollingDropToolResults 同口径）：最近用户指令之后的工具结果不进 drop。
  const protectedFrom = userTurnProtectedFrom(messages);
  // trigger = 最近一条工具响应（toolResultIdx[0]），drop = 更早的超出 keepN 的工具响应
  const trigger = toolResultIdx[0]!;
  const toDrop = toolResultIdx.slice(keepN).filter((index) => {
    if (protectedFrom >= 0 && index >= protectedFrom) return false;
    const fields = messages[index] as { toolName?: unknown; toolCallId?: unknown };
    const call =
      typeof fields.toolCallId === "string" ? callArgs.get(fields.toolCallId) : undefined;
    const name = call?.name ?? (typeof fields.toolName === "string" ? fields.toolName : undefined);
    return !!name && isDroppableToolResult(name, call?.args);
  });
  if (toDrop.length > 0) {
    drop_message[String(trigger)] = toDrop;
    reposition.push(trigger);
  }
  return { drop_message, reposition };
}
