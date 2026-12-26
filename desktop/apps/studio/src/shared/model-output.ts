/**
 * 模型输出处理：安全 token 预算 + 思考段剥离。
 *
 * 这两个都是「所有调用模型的地方都该做、但历史上各自实现一遍」的横切逻辑，
 * 放在 shared（纯函数、无 electrobun / db 依赖），主进程与 webview 都能用。
 *
 * ## 为什么需要 safeOutputBudget
 *
 * OpenAI 兼容协议的硬约束是 `prompt_tokens + max_tokens ≤ context_window`。
 * 历史上翻译 / 同传写的是 `min(期望, max(512, window - input))` —— 这个 `max(512, …)`
 * 把「下限 512」作用在了**剩余空间**上：当输入接近窗口时，`window - input` 已经
 * 小于 512，却被强行抬到 512，于是 `input + 512 > window`，服务端直接 400
 * context length exceeded。「把默认窗口调大」只是让这个边界更难触发，没有消除它。
 *
 * 正确做法：
 * - 下限（floor）只作用在**期望输出**上，保证至少够一次有意义的生成；
 * - **剩余空间（room）是硬上限**，任何下限都不能突破它；
 * - room 本身就不足 floor 时返回 `enough: false`，让调用方明确报错 / 切块，
 *   而不是发一个注定被拒的请求。
 */

/** 默认安全余量：token 估算是粗估（CJK 1 字/token、英文 4 字符/token），给消息
 *  包装、结束符等没算进去的部分留一点空间，避免估算偏低导致刚好顶到窗口。 */
export const DEFAULT_OUTPUT_SAFETY_RESERVE = 64;

export type OutputBudgetInput = {
  /** 模型上下文窗口（token）。非法值回落到 32768。 */
  contextWindow: number;
  /** 本轮输入 token（system + user 全部算上）。 */
  inputTokens: number;
  /** 业务期望的输出上限；会被 floor 托底、被 room 封顶。 */
  desired: number;
  /** 最小可用输出，仅作用于 desired；默认 256。 */
  floor?: number;
  /** 给消息包装 / 结束符留的余量，默认 64。 */
  safetyReserve?: number;
};

export type OutputBudget = {
  /** 可以安全填进 `max_tokens` 的值（0 表示窗口已无输出空间）。 */
  maxTokens: number;
  /** 窗口扣掉输入与余量后的真实剩余空间。 */
  room: number;
  /** room 是否够 floor；false 表示输入过长，应报错或切块而非硬发请求。 */
  enough: boolean;
};

function saneInt(value: number, fallback: number): number {
  return Number.isFinite(value) && value > 0 ? Math.floor(value) : fallback;
}

/**
 * 计算一次安全的输出预算。
 *
 * 关键不变量：`maxTokens ≤ room = contextWindow - inputTokens - safetyReserve`。
 * 因此 `inputTokens + maxTokens ≤ contextWindow` 恒成立，永远不会因超窗被拒。
 */
export function safeOutputBudget(input: OutputBudgetInput): OutputBudget {
  const window = saneInt(input.contextWindow, 32768);
  const used =
    Number.isFinite(input.inputTokens) && input.inputTokens > 0 ? Math.ceil(input.inputTokens) : 0;
  const reserve =
    Number.isFinite(input.safetyReserve) && input.safetyReserve! >= 0
      ? Math.floor(input.safetyReserve!)
      : DEFAULT_OUTPUT_SAFETY_RESERVE;
  const floor = saneInt(input.floor ?? 256, 256);

  // 真实剩余空间是硬上限：下限绝不作用在这里。
  const room = Math.max(0, window - used - reserve);
  // 下限只托底期望值，让短输出场景也有足够预算（如译文扩展、思考冗余）。
  const desired = Math.max(floor, saneInt(input.desired, floor));
  const maxTokens = Math.min(desired, room);
  return { maxTokens, room, enough: room >= floor };
}

/**
 * 剥掉模型输出里的思考段，只留正文。
 *
 * 覆盖三种模板变体：
 * 1. 完整块 `<think>…</think>正文` → `正文`；
 * 2. 未闭合 `<think>…`（思考吃满预算，正文没出来）→ 空串，调用方据此报错；
 * 3. 开标签留在 prompt 里、输出只有 `</think>正文` → `正文`。
 * 另有全角标签 `＜think＞` 变体（部分国产模型）一并处理。
 */
export function stripThinkContent(text: string): string {
  if (!text) return "";
  return text
    .replace(/<think>[\s\S]*?(?:<\/think>|$)/gi, "")
    .replace(/＜think＞[\s\S]*?(?:＜\/think＞|$)/gi, "")
    .replace(/^\s*<\/think>/i, "")
    .replace(/^\s*＜\/think＞/i, "")
    .trim();
}

/**
 * 流式思考过滤器：逐 token 场景下，思考段必须在推送给用户前就被挡掉，
 * 不能等聚合完再 stripThinkContent —— 那样用户会实时看到「让我想想…」。
 *
 * 标签可能被 SSE chunk 切断（`<thi` + `nk>`），因此用 pending 缓冲尾部
 * 「可能是标签前缀」的字符，下一块再拼回来判断。
 */
export function createThinkStreamFilter(emit: (text: string) => void): {
  push: (delta: string) => void;
  flush: () => void;
} {
  const OPEN = "<think>";
  const FULL_WIDTH_OPEN = "＜think＞";
  const CLOSE = "</think>";
  const FULL_WIDTH_CLOSE = "＜/think＞";

  let inThink = false;
  let seenBody = false;
  let pending = "";

  /** 正文出口：一旦吐出过正文，流首的 `</think>` 就该当作正文的一部分，不再吞。 */
  function emitBody(text: string): void {
    if (!text) return;
    seenBody = true;
    emit(text);
  }

  /** 从 buf 尾部截出「可能是 tag 前缀」的最短片段继续缓冲，其余可安全输出。 */
  function splitTagPrefix(buf: string, tags: string[]): { safe: string; hold: string } {
    let maxKeep = 0;
    for (const tag of tags) maxKeep = Math.max(maxKeep, tag.length - 1);
    for (let k = Math.min(maxKeep, buf.length); k > 0; k--) {
      const tail = buf.slice(buf.length - k);
      if (tags.some((tag) => tag.startsWith(tail))) {
        return { safe: buf.slice(0, buf.length - k), hold: tail };
      }
    }
    return { safe: buf, hold: "" };
  }

  function drain(buf: string): void {
    let work = buf;
    while (work.length > 0) {
      if (inThink) {
        const closeIdx = work.indexOf(CLOSE);
        const fwIdx = work.indexOf(FULL_WIDTH_CLOSE);
        let idx = closeIdx < 0 ? fwIdx : fwIdx < 0 ? closeIdx : Math.min(closeIdx, fwIdx);
        if (idx >= 0) {
          const len = work.slice(idx).startsWith(CLOSE) ? CLOSE.length : FULL_WIDTH_CLOSE.length;
          inThink = false;
          work = work.slice(idx + len);
          continue;
        }
        pending = splitTagPrefix(work, [CLOSE, FULL_WIDTH_CLOSE]).hold;
        return;
      }
      // 模板把开标签留在 prompt 里时，模型输出的 content 直接以 `</think>` 开头
      //（stripThinkContent 的第 3 种变体）。必须在推送前吞掉，否则实时字幕先出现
      // 字面量、最终结果再被 stripThinkContent 修好，前后不一致。
      if (!seenBody) {
        const wsLen = work.match(/^\s*/)?.[0].length ?? 0;
        const rest = work.slice(wsLen);
        const closeLen = rest.startsWith(CLOSE)
          ? CLOSE.length
          : rest.startsWith(FULL_WIDTH_CLOSE)
            ? FULL_WIDTH_CLOSE.length
            : 0;
        if (closeLen > 0) {
          work = rest.slice(closeLen);
          continue;
        }
        // 还没拼够完整闭标签（含前导空白只有空白的情况）：整段缓冲到下一块。
        if (rest.length === 0 || [CLOSE, FULL_WIDTH_CLOSE].some((tag) => tag.startsWith(rest))) {
          pending = work;
          return;
        }
      }
      const openIdx = work.indexOf(OPEN);
      const fwOpenIdx = work.indexOf(FULL_WIDTH_OPEN);
      const candidates = [openIdx, fwOpenIdx].filter((i) => i >= 0);
      if (candidates.length > 0) {
        const idx = Math.min(...candidates);
        const body = work.slice(0, idx);
        emitBody(body);
        const len = work.slice(idx).startsWith(OPEN) ? OPEN.length : FULL_WIDTH_OPEN.length;
        work = work.slice(idx + len);
        inThink = true;
        continue;
      }
      const { safe, hold } = splitTagPrefix(work, [OPEN, FULL_WIDTH_OPEN]);
      emitBody(safe);
      pending = hold;
      return;
    }
    pending = "";
  }

  return {
    push(delta: string) {
      if (!delta) return;
      drain(pending + delta);
    },
    flush() {
      // 流结束时若卡在未闭合思考里，pending 一律丢弃；否则作为正文吐出。
      if (!inThink) emitBody(pending);
      pending = "";
      inThink = false;
    },
  };
}
