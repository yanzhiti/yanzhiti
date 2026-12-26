// ---------------------------------------------------------------------------
// SSE 后台保活 Worker（Web Worker 保活）
// ---------------------------------------------------------------------------
// 浏览器在后台标签页会对主线程做「激进节流」（timer 最小 1s、fetch 被推迟、
// 甚至冻结），导致主线程的 SSE 消费循环卡住、连接被代理/服务端判定空闲而断开。
// 把保活 ping 放到 Web Worker 里：Worker 在后台基本不被节流，能稳定地按固定
// 间隔向后端 /console/chat 发 reconnect 探测，使链路保持「活跃」状态，
// 从而降低节流导致的主连接断连概率。
//
// 注意：Worker 只负责「保活探测」，真正的流式数据仍由主线程消费（RuntimeWebUI）。
// 主线程在页面可见性恢复时，会主动调用 api.reconnect 重建/续接 SSE 流。
//
// 通信协议（主线程 -> Worker）：
//   { type: "start", sessionId, userId, channel, intervalMs }
//   { type: "stop" }
//   { type: "setSession", sessionId, userId, channel }   // 切换会话时更新上下文

interface StartMsg {
  type: "start";
  sessionId: string;
  userId: string;
  channel: string;
  intervalMs: number;
  apiBase: string;
}

interface SetSessionMsg {
  type: "setSession";
  sessionId: string;
  userId: string;
  channel: string;
}

type InMsg = StartMsg | SetSessionMsg | { type: "stop" };

let timer: ReturnType<typeof setInterval> | null = null;
let ctx: {
  sessionId: string;
  userId: string;
  channel: string;
  intervalMs: number;
  apiBase: string;
} | null = null;

// 构建绝对 API 地址：支持 Vite 注入的 import.meta.env.BASE_URL 兜底。
// BASE_URL 形如 "/"（dev）或 "/xxx/"（子路径部署）；补齐 /api 前缀，
// 避免拼出 "//console/chat"（协议相对 URL，host 会被解析成 "console"）。
function buildUrl(): string {
  if (!ctx) return "";
  const base = ctx.apiBase || "/";
  const trimmed = base.endsWith("/") ? base : `${base}/`;
  return `${trimmed}api/console/chat`;
}

// 发送一次保活探测。用 reconnect:true 复用后端 attach 通道，
// 后端会返回心跳流并在 idle 时挂起，不触发任何业务副作用。
// 每次探测前 abort 上一次未完成的连接：后端的 reconnect 生成器是
// 无限循环（等待新 run），若不主动断开会在服务端堆积僵尸连接。
let inflight: AbortController | null = null;

async function ping(): Promise<void> {
  if (!ctx) return;
  try {
    if (inflight) {
      inflight.abort();
      inflight = null;
    }
    inflight = new AbortController();
    await fetch(buildUrl(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        reconnect: true,
        session_id: ctx.sessionId,
        user_id: ctx.userId,
        channel: ctx.channel,
      }),
      signal: inflight.signal,
      // 不读取响应体，仅建立连接并立即断开，目的是「保活」而非消费数据。
      keepalive: true,
    });
  } catch {
    // 网络抖动 / 后端重启 / 主动 abort：忽略，下一个周期再试。
  } finally {
    if (inflight && inflight.signal.aborted) inflight = null;
  }
}

function start(): void {
  if (timer || !ctx) return;
  // 立即先探一次，之后按固定间隔。
  void ping();
  timer = setInterval(() => void ping(), ctx.intervalMs);
}

function stop(): void {
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
}

self.onmessage = (e: MessageEvent<InMsg>) => {
  const msg = e.data;
  if (msg.type === "start") {
    ctx = {
      sessionId: msg.sessionId,
      userId: msg.userId,
      channel: msg.channel,
      intervalMs: msg.intervalMs,
      apiBase: msg.apiBase,
    };
    start();
  } else if (msg.type === "setSession") {
    if (!ctx) return;
    ctx = {
      ...ctx,
      sessionId: msg.sessionId,
      userId: msg.userId,
      channel: msg.channel,
    };
  } else if (msg.type === "stop") {
    stop();
  }
};

export {};
