import { useCallback, useRef, useState } from "react";
import { buildAuthHeaders } from "../../../api/authHeaders";
import { getApiUrl } from "../../../api/config";
import { isNetworkError } from "../../../api/backendHealth";
import { providerApi } from "../../../api/modules/provider";
import {
  getCachedActiveModels,
  setActiveModelsCache,
  invalidateActiveModelsCache,
  type ActiveModelsResponse,
} from "./activeModelsCache";
import sessionApi from "../sessionApi";
import {
  buildModelError,
  buildBackendOfflineError,
  normalizeContentUrls,
  extractUserMessageText,
  throttleResponseBody,
} from "../utils";
import { isAutoModeEnabled } from "./autoMode";

/**
 * SSE flush interval (ms). The chat library re-parses the full Markdown
 * content on every token (O(n²) over response length) — the main cause of
 * "长时间聊天会很卡". Buffering the stream and flushing every 50ms cuts
 * re-parse frequency from ~100/s to ~20/s (5x less work) with imperceptible
 * latency. SSE parsers split on "\n\n" so merging raw bytes is safe.
 */
const SSE_THROTTLE_INTERVAL_MS = 50;
export { SSE_THROTTLE_INTERVAL_MS };

export function mergeStreamText(current: string, incoming: string): string {
  if (!incoming) return current;
  if (!current) return incoming;
  if (incoming === current) return current;
  if (incoming.startsWith(current)) return incoming;
  // Stream chunks are appended verbatim: overlap/dedup matching on repeated tokens
  // (e.g. "ha" + "ha") drops real content and corrupts incremental rendering.
  return current + incoming;
}

interface CustomWindow extends Window {
  currentSessionId?: string;
  currentUserId?: string;
  currentChannel?: string;
}

declare const window: CustomWindow;

const DEFAULT_USER_ID = "default";
const DEFAULT_CHANNEL = "console";

/**
 * 连接/首字节超时（毫秒）。后端彻底无响应或端口被其它服务占用时，
 * 原生 fetch 可能永久挂起（不 resolve 也不 reject），导致 finally 永不执行、
 * loading 永久为 true（输入框禁用 + 停止按钮转圈）。加超时后会在限定时间内
 * abort，进入 catch 分支解除 loading 并提示用户，避免界面永久卡死。
 */
const FETCH_TIMEOUT_MS = 60000;

/**
 * 对 fetch 增加超时保护，并与调用方传入的 signal（取消用）合并。
 * 任一信号触发即 abort：超时或用户取消。
 */
async function fetchWithTimeout(
  url: string,
  init: RequestInit,
  timeoutMs: number,
  externalSignal?: AbortSignal,
): Promise<Response> {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
    if (externalSignal) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
    // 超时导致的 abort 需要抛明确错误，让上层提示用户（区别于用户主动取消）。
    // 用户主动取消（externalSignal abort）保持 AbortError 语义，由上层静默忽略。
    if (timedOut) {
      throw new DOMException(
        `请求超时（${timeoutMs}ms），请确认后端服务已启动，或检查访问端口是否正确。`,
        "TimeoutError",
      );
    }
  }
}

/**
 * /evolve 指令处理器：研究外部输入（一段文字或一个网址）并**立即落地到自进化源码**，
 * 走 /rsi/evolve-from-input（后端复用 llm_rsi 的熔断/退避/兜底 + agent_dev 的落地管线）。
 * 同步等后端完成后，把结果合成一条 SSE 帧，让聊天实时通道渲染成一条 assistant 消息，
 * 不占用对话模型预算。
 */
/** SSE `data:` → JSON 的解析结果（后端 emit 的 evolve 进度/结果）。 */
interface EvolveStreamEvent {
  evt: "progress" | "result";
  stage?: string;
  data?: Record<string, any>;
  research?: Record<string, any>;
  success?: boolean;
  summary?: string;
  error?: string;
  ts?: number;
}

/** 把后端进度阶段/状态映射成一条展示行（markdown）。 */
function evolveStageLine(e: EvolveStreamEvent): string {
  const d = e.data || {};
  switch (e.stage) {
    case "start":
      return "✅ **已接收**，开始研究外部输入…";
    case "research":
      return d.status === "done"
        ? `🧠 **研究完成** · 来源 \`${d.source || "-"}\`\n${d.summary ? `> ${d.summary}` : ""}`
        : "🧠 **研究外部输入**（抓取+提炼 hint）…";
    case "planning":
      return d.status === "done"
        ? `🗺️ **规划完成**（${d.n ?? 0} 个文件目标），开始落地…`
        : "🗺️ **源码感知与规划**…";
    case "applied":
      return `📝 [${d.i ?? ""}/${d.n ?? ""}] ${d.file} — ${d.ok ? "✅ 已落地" : "❌ 失败"}`;
    case "landing":
      if (d.status === "done") return d.success ? `🚀 **落地完成**：${d.msg || ""}` : `🚧 **落地结束**：${d.msg || ""}`;
      return `🚀 **落地中**：${d.msg || ""}`;
    default:
      return d.msg ? `${d.msg}` : "";
  }
}

/** 以 SSE 流式消费 /rsi/evolve-from-input，逐步渲染进度，最后回填最终结果。 */
async function rsiEvolveResponse(text: string): Promise<Response> {
  const payload = text.replace(/^\/evolve\s*/, "").trim();
  if (!payload) {
    return streamTextFrame(
      "⚠️ 用法：`/evolve <一段文字或网址>`\n\n" +
        "可选两类输入：\n" +
        "- 一个网址（公众号文章 / GitHub 仓库 / 任意网页）\n" +
        "- 一段技术描述或开源项目说明",
    );
  }
  const isUrl = /^https?:\/\//.test(payload);

  // 用 ReadableStream 把后端 SSE 事件翻译成聊天可整体替换的 content 帧，
  // 连接全程保持（后端有心跳），不受 FETCH_TIMEOUT_MS 影响。
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      const enc = new TextEncoder();
      const emit = (md: string) =>
        controller.enqueue(
          enc.encode(
            `data: ${JSON.stringify({ object: "content", text: md, delta: false })}\n\n`,
          ),
        );

      let res: Response;
      try {
        res = await fetch(getApiUrl("/rsi/evolve-from-input"), {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...buildAuthHeaders(),
          },
          body: JSON.stringify(isUrl ? { url: payload } : { text: payload }),
        });
      } catch (err) {
        emit(`⚠️ 触发失败：\n\`\`\`\n${String((err as any)?.message ?? err)}\n\`\`\``);
        controller.close();
        return;
      }
      if (!res.ok || !res.body) {
        emit(`⚠️ 触发失败：HTTP ${res.status || "no body"}`);
        controller.close();
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      const mdPrelude = "**`/evolve` 执行中**";
      const lines: string[] = [];
      emit(`${mdPrelude}\n\n🔄 正在请求后端…`);

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx: number;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          const dataLine = chunk.split("\n").find((l) => l.startsWith("data:"));
          if (!dataLine) continue; // 心跳/注释行
          let ev: EvolveStreamEvent;
          try {
            ev = JSON.parse(dataLine.slice(5).trim());
          } catch {
            continue;
          }

          if (ev.evt === "result") {
            if (ev.success) {
              const src = ev.research?.source ? `\`${ev.research.source}\`` : "-";
              const summary = ev.research?.summary;
              const finalMd = [
                `**研究来源**：${src}`,
                summary ? `> ${summary}` : "",
                "",
                "**落地结果**：",
                ev.summary || "（无摘要）",
              ]
                .filter(Boolean)
                .join("\n");
              emit(finalMd);
            } else {
              emit(`⚠️ 落地失败：\n\`\`\`\n${ev.error || "未知错误"}\n\`\`\``);
            }
            controller.close();
            return;
          }

          if (ev.evt === "progress") {
            const line = evolveStageLine(ev);
            lines.push(line);
            emit(`${mdPrelude}\n\n${lines.join("\n")}`);
          }
        }
      }
      // 流未含 result 就结束 → 兜底
      emit(`⚠️ 后端流提前结束（未收到结果）。\n\n${lines.join("\n")}`);
      controller.close();
    },
  });

  return new Response(stream, {
    headers: { "Content-Type": "text/event-stream" },
  });
}

/** 把 markdown 文本封装成一条 SSE 帧（object=content + delta=false 整体替换）。 */
function streamTextFrame(md: string): Response {
  const frame = JSON.stringify({ object: "content", text: md, delta: false });
  return new Response(new TextEncoder().encode(`data: ${frame}\n\n`), {
    headers: { "Content-Type": "text/event-stream" },
  });
}

interface SessionInfo {
  session_id?: string;
  user_id?: string;
  channel?: string;
}

function messageRequestsHistoryClear(message: unknown): boolean {
  if (!message || typeof message !== "object") return false;
  const metadata = (message as Record<string, unknown>).metadata;
  if (!metadata || typeof metadata !== "object") return false;

  const meta = metadata as Record<string, unknown>;
  if (meta.clear_history === true) return true;

  const nested = meta.metadata;
  return (
    !!nested &&
    typeof nested === "object" &&
    (nested as Record<string, unknown>).clear_history === true
  );
}

function payloadRequestsHistoryClear(payload: unknown): boolean {
  if (!payload || typeof payload !== "object") return false;

  const record = payload as Record<string, unknown>;
  const candidates: unknown[] = [];

  if (record.object === "message") {
    candidates.push(record);
  }

  if (record.object === "response" && Array.isArray(record.output)) {
    candidates.push(...record.output);
  }

  return candidates.some(messageRequestsHistoryClear);
}

function payloadCompletesResponse(payload: unknown): boolean {
  if (!payload || typeof payload !== "object") return false;

  const record = payload as Record<string, unknown>;
  return record.object === "response" && record.status === "completed";
}

export interface UseChatFetchParams {
  selectedAgent: string;
  chatIdRef: React.MutableRefObject<string | undefined>;
  isChatActiveRef: React.MutableRefObject<boolean>;
  removeAllMessages: () => void;
}

export interface UseChatFetchReturn {
  customFetch: (data: {
    input?: Array<Record<string, unknown>>;
    biz_params?: Record<string, unknown>;
    signal?: AbortSignal;
  }) => Promise<Response>;
  showModelPrompt: boolean;
  setShowModelPrompt: React.Dispatch<React.SetStateAction<boolean>>;
  scheduleHistoryClear: () => void;
  pendingClearHistoryRef: React.MutableRefObject<boolean>;
}

export function useChatFetch({
  selectedAgent,
  chatIdRef,
  removeAllMessages,
}: UseChatFetchParams): UseChatFetchReturn {
  const [showModelPrompt, setShowModelPrompt] = useState(false);
  const pendingClearHistoryRef = useRef(false);

  const scheduleHistoryClear = useCallback(() => {
    queueMicrotask(() => {
      if (!pendingClearHistoryRef.current) return;
      pendingClearHistoryRef.current = false;
      removeAllMessages();
    });
  }, [removeAllMessages]);

  const customFetch = useCallback(
    async (data: {
      input?: Array<Record<string, unknown>>;
      biz_params?: Record<string, unknown>;
      signal?: AbortSignal;
    }): Promise<Response> => {
      // /evolve 指令：研究外部输入（文字/网址）并立即落地到自进化源码。
      // 拦截后直连 /rsi/evolve-from-input，不进入普通对话/模型通道。
      const evolveText = (data.input ?? [])
        .filter((m: any) => m.role === "user")
        .map(extractUserMessageText)
        .join(" ")
        .trim();
      if (evolveText.startsWith("/evolve")) {
        return rsiEvolveResponse(evolveText);
      }

      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...buildAuthHeaders(),
      };

      // Auto Mode: route the request to the backend auto-mode scheduler,
      // which picks the optimal built-in model. Skips the active-model
      // check since no manual model selection is required.
      if (isAutoModeEnabled()) {
        const { input = [] } = data;
        const session: SessionInfo = input[input.length - 1]?.session || {};
        const userText = input
          .filter((m: any) => m.role === "user")
          .map(extractUserMessageText)
          .join("\n")
          .trim();
        const history = input
          .slice(0, -1)
          .map((m: any) => ({
            role: typeof m.role === "string" ? m.role : "user",
            content: extractUserMessageText(m) || "",
          }));

        const response = await fetchWithTimeout(
          getApiUrl("/auto-mode/execute"),
          {
            method: "POST",
            headers,
            body: JSON.stringify({
              message: userText,
              context: { history_messages: history },
              session_id:
                window.currentSessionId || session?.session_id || "",
            }),
          },
          FETCH_TIMEOUT_MS,
          data.signal,
        );

        return throttleResponseBody(response, SSE_THROTTLE_INTERVAL_MS);
      }

      try {
        // OPT-A1: TTL 缓存命中时跳过 getActiveModels 网络请求，
        // 失效/未命中时回退到原逻辑。缓存按 agentId 隔离。
        const cached = getCachedActiveModels(selectedAgent);
        let activeModels: ActiveModelsResponse | null = cached;
        if (activeModels === null) {
          activeModels = await providerApi.getActiveModels({
            scope: "effective",
            agent_id: selectedAgent,
          });
          // 仅缓存有效模型，避免无效结果被复用
          if (
            activeModels?.active_llm?.provider_id &&
            activeModels?.active_llm?.model
          ) {
            setActiveModelsCache(selectedAgent, activeModels);
          }
        }
        console.log("[CHAT-DEBUG] customFetch activeModels:", JSON.stringify(activeModels), "agent:", selectedAgent);
        if (
          !activeModels?.active_llm?.provider_id ||
          !activeModels?.active_llm?.model
        ) {
          console.warn("[CHAT-DEBUG] customFetch: No active model! showModelPrompt=true");
          setShowModelPrompt(true);
          return buildModelError();
        }
      } catch (activeModelsErr) {
        // 错误时失效缓存，下次重试
        console.error("[CHAT-DEBUG] customFetch: getActiveModels failed:", activeModelsErr);
        invalidateActiveModelsCache(selectedAgent);
        // 区分后端失联 vs 后端在线但无模型：
        // 网络层错误时明确提示"后端未启动"，不弹模型选择（避免误导用户以为要配模型）。
        if (isNetworkError(activeModelsErr)) {
          return buildBackendOfflineError();
        }
        setShowModelPrompt(true);
        return buildModelError();
      }

      const { input = [], biz_params } = data;
      const session: SessionInfo = input[input.length - 1]?.session || {};
      const lastInput = input.slice(-1);
      const lastMsg = lastInput[0];
      const rewrittenInput =
        lastMsg?.content && Array.isArray(lastMsg.content)
          ? [
              {
                ...lastMsg,
                content: lastMsg.content.map(normalizeContentUrls),
              },
            ]
          : lastInput;

      const requestBody = {
        input: rewrittenInput,
        session_id: window.currentSessionId || session?.session_id || "",
        user_id: window.currentUserId || session?.user_id || DEFAULT_USER_ID,
        channel: window.currentChannel || session?.channel || DEFAULT_CHANNEL,
        stream: true,
        // Explicit multi-agent "team mode" opt-in (frontend-only switch).
        // Persisted in localStorage so useChatOptions' toggle stays in sync
        // without threading state through the Chat page. Single-agent
        // semantics are fully preserved when this is falsy.
        team_mode: window.localStorage?.getItem("yanzhiti_team_mode") === "1",
        ...biz_params,
      };

      const backendChatId =
        sessionApi.getRealIdForSession(requestBody.session_id) ??
        chatIdRef.current ??
        requestBody.session_id;
      if (backendChatId) {
        const userText = rewrittenInput
          .filter((m: any) => m.role === "user")
          .map(extractUserMessageText)
          .join("\n")
          .trim();
        if (userText) {
          sessionApi.setLastUserMessage(backendChatId, userText);
        }
      }

      console.log("[CHAT-DEBUG] customFetch sending POST /console/chat, sessionId:", requestBody.session_id, "userId:", requestBody.user_id, "channel:", requestBody.channel, "X-Agent-Id:", headers["X-Agent-Id"]);
      const response = await fetchWithTimeout(
        getApiUrl("/console/chat"),
        {
          method: "POST",
          headers,
          body: JSON.stringify(requestBody),
        },
        FETCH_TIMEOUT_MS,
        data.signal,
      );
      console.log("[CHAT-DEBUG] customFetch response received, status:", response.status, "ok:", response.ok, "hasBody:", !!response.body, "contentType:", response.headers?.get("content-type"));

      // Throttle the SSE byte stream so the chat library processes tokens
      // in batches (~20/s) instead of per-token (~100/s). This cuts the
      // O(n²) Markdown re-parse cost 5x — the main fix for long-chat lag.
      return throttleResponseBody(response, SSE_THROTTLE_INTERVAL_MS);
    },
    [selectedAgent],
  );

  return {
    customFetch,
    showModelPrompt,
    setShowModelPrompt,
    scheduleHistoryClear,
    pendingClearHistoryRef,
  };
}

export {
  messageRequestsHistoryClear,
  payloadRequestsHistoryClear,
  payloadCompletesResponse,
};
