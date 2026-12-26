// ---------------------------------------------------------------------------
// 流式输出本地缓存（边输出边保存，刷新不丢）
// ---------------------------------------------------------------------------
// 后端在流式过程中会逐步把消息持久化到会话存储，但持久化是分块/异步的，
// 刷新页面时 getSession 返回的内容可能滞后于前端已经渲染出来的「半截输出」。
// 为避免「输出一半的内容刷新后就没了」，这里把每次累积后的 assistant 输出
// 实时写入 sessionStorage（按 sessionId 隔离），刷新后由 loadSession 用本地
// 缓存补全后端落后的最新一段文本（详见 RuntimeWebUI 的合并逻辑）。
//
// 与 pendingUserMessages 的区别：
//   - pendingUserMessages 缓存的是「用户刚发出的输入」（用于重连补齐 user 卡片）
//   - 本文件缓存的是「助手已渲染的增量输出」（用于刷新补齐 assistant 卡片）

const STORAGE_PREFIX = "chatStreamOutput:";

/** 单条助手消息的缓存快照。 */
interface StreamOutputSnapshot {
  /** 主回复输出（已累积文本）。 */
  output: string;
  /** 思考/推理过程（已累积文本，可能很长）。 */
  thought: string;
}

function keyOf(sessionId: string): string {
  return `${STORAGE_PREFIX}${sessionId}`;
}

/**
 * 保存某条助手消息的当前流式输出快照。
 *
 * 仅在确有内容时写入；output 与 thought 都为空时视为无效、不写，
 * 避免用空快照覆盖既有内容。
 */
export function saveStreamOutput(
  sessionId: string,
  snapshot: StreamOutputSnapshot,
): void {
  if (!sessionId) return;
  try {
    if (!snapshot.output && !snapshot.thought) return;
    sessionStorage.setItem(keyOf(sessionId), JSON.stringify(snapshot));
  } catch {
    /* 隐私模式 / 配额超限：静默降级，不阻断流式渲染 */
  }
}

/**
 * 读取刷新前的助手输出缓存。无缓存或解析失败时返回 null。
 */
export function loadStreamOutput(
  sessionId: string,
): StreamOutputSnapshot | null {
  if (!sessionId) return null;
  try {
    const raw = sessionStorage.getItem(keyOf(sessionId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StreamOutputSnapshot>;
    return {
      output: typeof parsed.output === "string" ? parsed.output : "",
      thought: typeof parsed.thought === "string" ? parsed.thought : "",
    };
  } catch {
    return null;
  }
}

/**
 * 清除某会话的流式输出缓存（流式正常结束 / 被用户取消时调用）。
 */
export function clearStreamOutput(sessionId: string): void {
  if (!sessionId) return;
  try {
    sessionStorage.removeItem(keyOf(sessionId));
  } catch {
    /* ignore */
  }
}

// ---------------------------------------------------------------------------
// 进行中的 run 标记（刷新后续接用）
// ---------------------------------------------------------------------------
// 整页刷新会重置组件内存态（loadingRef），页面因此不知道后端还有 run 在跑，
// 也不会去调 reconnect —— 表现就是"刷新后任务没了"。这里把"本会话正在生成"
// 落盘到 localStorage（比 sessionStorage 更能扛标签页被丢弃/重建），刷新后用
// 它 + 后端 /console/tasks/active 探针决定是否续接流。

const ACTIVE_RUN_KEY = "chatActiveRun:v1";

interface ActiveRunSnapshot {
  sessionId: string;
  startedAt: number;
}

export function saveActiveRun(sessionId: string): void {
  if (!sessionId) return;
  try {
    localStorage.setItem(
      ACTIVE_RUN_KEY,
      JSON.stringify({ sessionId, startedAt: Date.now() }),
    );
  } catch {
    /* 隐私模式 / 配额超限：静默降级 */
  }
}

export function loadActiveRun(): ActiveRunSnapshot | null {
  try {
    const raw = localStorage.getItem(ACTIVE_RUN_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ActiveRunSnapshot>;
    if (typeof parsed.sessionId !== "string" || !parsed.sessionId) return null;
    return {
      sessionId: parsed.sessionId,
      startedAt:
        typeof parsed.startedAt === "number" ? parsed.startedAt : Date.now(),
    };
  } catch {
    return null;
  }
}

/** 只在标记属于该会话（或未指定会话）时清除，避免旧流误清新流标记。 */
export function clearActiveRun(sessionId?: string): void {
  try {
    if (sessionId) {
      const current = loadActiveRun();
      if (current && current.sessionId !== sessionId) return;
    }
    localStorage.removeItem(ACTIVE_RUN_KEY);
  } catch {
    /* ignore */
  }
}
