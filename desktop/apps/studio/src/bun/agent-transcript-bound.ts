/**
 * 会话 transcript 的内存硬上限（治本：Agent 长会话内存一直涨的根因）。
 *
 * 背景：pi-agent-core 在 `message_end` 事件里把每条消息 push 到 `Agent._state.messages`，
 * 这个数组**只增不减**。应用侧的上下文压缩（`makeContextTransform`：去重 / 摘要 /
 * 裁剪 / 收口）只作用于「发给模型的那份副本」，不会写回内存里的 transcript ——
 * 于是跑得越久，Bun 主进程 RSS 越高，直到 `model-memory-guard` 的看门狗判定系统
 * 空闲内存触底，把本地模型卸掉，Agent 的请求变成 `fetch failed`，整轮报废。
 *
 * 本模块提供一个**纯函数**兜底：在每轮收尾（`finishTurn`）把内存里的 transcript
 * 裁到硬上限内，再写回 `agent.state.messages`。它与上下文压缩互补：
 * - 上下文压缩负责「这一轮发给模型多少」（受窗口预算约束，可能很短）；
 * - 本函数负责「进程里最多留多少」（不受窗口约束，防止无界增长）。
 *
 * 设计约束：
 * - 不导入任何 electrobun / DB / 设置模块 —— 保持纯函数，便于单测；
 * - 只认 `role` 字段，兼容 AgentMessage / 普通对象；
 * - 保留头部（系统提示 + 任务陈述）与最近若干条，中间折叠成一条占位消息；
 * - 折叠边界（占位之后的第一条保留消息）不能是孤儿 `toolResult`（否则 OpenAI 兼容服务会 400）；
 *   最新尾部必须完整保留，绝不能从末尾剥工具结果；
 * - 单条内容已由 `agent-spill` 限制在 24000 字符，这里只管条数。
 */
import { estimateMessagesTokens } from "../shared/token-estimate";

/** 默认上限：120 条足够长任务用，又不会让单个会话无限吃内存。 */
export const DEFAULT_TRANSCRIPT_MAX_MESSAGES = 120;
/** 估算 token 的软上限；消息条数没超但 token 太多时也裁。 */
export const DEFAULT_TRANSCRIPT_MAX_TOKENS = 48_000;
/** 至少保留的最近消息条数（与 `compactMessages` 的 min-4 口径对齐）。 */
const MIN_RECENT = 4;

type RoughMessage = { role?: string; content?: unknown };

function isToolResult(message: RoughMessage | undefined): boolean {
  return message?.role === "toolResult" || message?.role === "tool";
}

export type TranscriptBoundOptions = {
  /** 最多保留多少条消息。 */
  maxMessages?: number;
  /** 估算 token 软上限（超过即触发裁剪）。 */
  maxTokens?: number;
  /** 占位消息工厂：入参是被折叠掉的条数。 */
  placeholder: (dropped: number) => unknown;
};

export type TranscriptBoundResult<T> = {
  messages: T[];
  /** 被折叠掉的消息条数（0 = 没有裁剪）。 */
  dropped: number;
  tokensBefore: number;
  tokensAfter: number;
};

/**
 * 把 transcript 裁到硬上限内。纯函数：不改入参。
 *
 * 保留策略：
 * 1. 头部保护段 —— 第一条 `system`（系统提示）与第一条 `user`（任务陈述）；
 * 2. 从后往前保留最近消息，直到「头部 + 占位 + 最近」不超过 `maxMessages`；
 * 3. 中间被省略的部分折叠成一条占位消息；
 * 4. 尾部若以 `toolResult` 开头则继续丢（它的 toolCall 已被裁掉，协议会 400）。
 *
 * 注意 `maxTokens` 只是「是否触发」的判据，裁剪后的实际大小由 `maxMessages` 决定。
 * 这样阈值语义清晰：条数是硬上限，token 是过早触发的软开关。
 */
export function boundTranscript<T extends RoughMessage>(
  messages: T[],
  opts: TranscriptBoundOptions,
): TranscriptBoundResult<T> {
  const maxMessages = Math.max(
    MIN_RECENT + 2,
    Math.floor(opts.maxMessages ?? DEFAULT_TRANSCRIPT_MAX_MESSAGES),
  );
  const maxTokens = Math.max(1, Math.floor(opts.maxTokens ?? DEFAULT_TRANSCRIPT_MAX_TOKENS));
  const tokensBefore = estimateMessagesTokens(messages as never);

  // 没超任何上限：原样返回（保持同一引用，避免无意义写回）。
  if (messages.length <= maxMessages && tokensBefore <= maxTokens) {
    return { messages, dropped: 0, tokensBefore, tokensAfter: tokensBefore };
  }

  // 头部保护：系统提示 + 第一条用户消息（任务陈述）。两者都可能不存在。
  const protectedIndices = new Set<number>();
  const systemIndex = messages.findIndex((m) => m?.role === "system");
  const userIndex = messages.findIndex((m) => m?.role === "user");
  if (systemIndex >= 0) protectedIndices.add(systemIndex);
  if (userIndex >= 0) protectedIndices.add(userIndex);

  // 预算：maxMessages 里要留 1 条给占位。
  const tailBudget = maxMessages - protectedIndices.size - 1;
  // token 软上限也要真正约束保留量：只有条数上限的话，一个会话攒了几十条超长
  // toolResult 时，条数没超但内存已经爆了 —— 看门狗就是被这种情况触发的。
  // 从后往前累计 token，超了就停，给占位和头部留出余量。
  const headTokens = estimateMessagesTokens(
    messages.filter((_, index) => protectedIndices.has(index)) as never,
  );
  const tokenBudget = Math.max(1, maxTokens - headTokens);

  // 先从后往前选候选（按 token 预算 + 条数预算双约束）。
  const candidates: number[] = [];
  let candidateTokens = 0;
  for (let index = messages.length - 1; index >= 0 && candidates.length < tailBudget; index -= 1) {
    if (protectedIndices.has(index)) continue;
    const cost = estimateMessagesTokens([messages[index]!] as never);
    // 至少保留 MIN_RECENT 条最近消息（模型必须知道刚刚发生了什么）。
    if (candidates.length >= MIN_RECENT && candidateTokens + cost > tokenBudget) break;
    candidates.push(index);
    candidateTokens += cost;
  }

  // 折叠边界必须落在「完整工具回合」之间：占位消息（user）之后的第一条保留消息
  // 不能是 toolResult —— 它的 assistant(tool_calls) 落在被折叠的中间段里，留下就是
  // 孤儿 toolResult，真实 OpenAI 兼容服务直接 400，整轮报废（用户观感「上下文一满
  // 就不工作」）。注意 candidates 是**从新到旧**收集的，边界在**最旧**那一端（数组
  // 末尾），不是最新那一端。绝不能从尾部剥：那会把刚刚执行完的工具结果删掉，
  // 让 assistant(tool_calls) 反过来变成孤儿，同样 400。
  const keptIndices = new Set<number>(candidates);
  let keptTokens = candidateTokens;
  const cursor = candidates.length > 0 ? Math.min(...candidates) - 1 : messages.length - 1;
  for (
    let index = cursor;
    index >= 0 && keptIndices.size < tailBudget;
    index -= 1
  ) {
    if (protectedIndices.has(index) || keptIndices.has(index)) continue;
    const cost = estimateMessagesTokens([messages[index]!] as never);
    if (keptIndices.size >= MIN_RECENT && keptTokens + cost > tokenBudget) break;
    keptIndices.add(index);
    keptTokens += cost;
  }

  // 从最旧的保留消息（折叠边界）向内剥掉连续的孤儿 toolResult，直到边界落在
  // user / assistant / system 上。protectedIndices 永不剥。
  for (;;) {
    let oldest = Number.POSITIVE_INFINITY;
    for (const index of keptIndices) {
      if (!protectedIndices.has(index) && index < oldest) oldest = index;
    }
    if (!Number.isFinite(oldest) || !isToolResult(messages[oldest]!)) break;
    keptIndices.delete(oldest);
  }

  const keepAll = new Set<number>([...protectedIndices, ...keptIndices]);
  const kept = messages
    .map((message, index) => ({ message, index }))
    .filter(({ index }) => keepAll.has(index))
    .sort((a, b) => a.index - b.index);

  const dropped = messages.length - kept.length;
  if (dropped <= 0) {
    return { messages, dropped: 0, tokensBefore, tokensAfter: tokensBefore };
  }

  // 占位插在头部保护段之后、最近消息之前。
  const headCount = protectedIndices.size;
  const compacted = [
    ...kept.slice(0, headCount).map((entry) => entry.message),
    opts.placeholder(dropped) as T,
    ...kept.slice(headCount).map((entry) => entry.message),
  ];
  return {
    messages: compacted,
    dropped,
    tokensBefore,
    tokensAfter: estimateMessagesTokens(compacted as never),
  };
}
