/**
 * 流式 token 帧合并（frame coalescing）。
 *
 * 问题：RPC 每个 token 推一次 `chatChunk` → 每次 `appendChunk` 都 `set()` 一次 store →
 * 全部订阅组件重渲染 → Markdown 全量重解析。50 个 token = 50 次重渲染，1:1 无合并。
 *
 * 方案：token 先进缓冲区，每帧（rAF）才合并写入 store 一次。一帧内到达的 N 个 token
 * 变成一次 `appendBatch` 调用 → 一次 store 更新 → 一次重渲染 → 一次 Markdown 解析。
 * 收尾（`chatDone`）前强制 flush，保证最后一个 token 不丢、不延迟。
 *
 * 来源：Anthropic 性能优化方法论「帧预算」—— 60fps 下每帧只有 16ms，
 * 一帧内多次更新 DOM 是浪费，合并到一次即可。
 */

interface PendingEntry {
  conversationId: number;
  messageId: number;
  /** 本帧累积的正文增量。 */
  content: string;
  /** 本帧累积的思考增量。 */
  reasoning: string;
}

export class StreamBatcher {
  private pending = new Map<string, PendingEntry>();
  private scheduled = false;
  private rafId: number | null = null;
  private timerId: ReturnType<typeof setTimeout> | null = null;

  constructor(private readonly onFlush: (entries: PendingEntry[]) => void) {}

  /**
   * 缓存一个 token 增量。同一帧内多次 push 只会触发一次 flush。
   * 按 (conversationId, messageId) 分桶：不同消息的 token 不会混在一起。
   */
  push(
    conversationId: number,
    messageId: number,
    delta: string,
    kind: "reasoning" | "content",
  ): void {
    const key = `${conversationId}:${messageId}`;
    const entry = this.pending.get(key) ?? {
      conversationId,
      messageId,
      content: "",
      reasoning: "",
    };
    if (kind === "reasoning") entry.reasoning += delta;
    else entry.content += delta;
    this.pending.set(key, entry);
    this.schedule();
  }

  /** 立即提交所有待处理 token（收尾 / 测试用）。取消已排期的 rAF，保证只 flush 一次。 */
  flush(): void {
    this.cancelSchedule();
    if (this.pending.size === 0) return;
    const entries = [...this.pending.values()];
    this.pending.clear();
    this.onFlush(entries);
  }

  /** 丢弃所有待处理 token（切换会话时，旧会话的残留 token 不该写入新会话）。 */
  discard(): void {
    this.cancelSchedule();
    this.pending.clear();
  }

  private schedule(): void {
    if (this.scheduled) return;
    this.scheduled = true;
    // rAF 对齐浏览器绘制：一帧一次更新，视觉上无延迟感。
    // 无 rAF 的环境（测试 / SSR）退化为 16ms 定时器（≈60fps）。
    if (typeof requestAnimationFrame === "function") {
      this.rafId = requestAnimationFrame(() => this.flush());
    } else {
      this.timerId = setTimeout(() => this.flush(), 16);
    }
  }

  private cancelSchedule(): void {
    this.scheduled = false;
    if (this.rafId != null && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(this.rafId);
    }
    if (this.timerId != null) clearTimeout(this.timerId);
    this.rafId = null;
    this.timerId = null;
  }
}
