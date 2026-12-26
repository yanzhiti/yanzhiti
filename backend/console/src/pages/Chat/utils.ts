// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------
import { chatApi } from "../../api/modules/chat";
export type CopyableContent = {
  type?: string;
  text?: string;
  refusal?: string;
};

export type CopyableMessage = {
  role?: string;
  content?: string | CopyableContent[];
};

export type CopyableResponse = {
  output?: CopyableMessage[];
};

export type RuntimeLoadingBridgeApi = {
  getLoading?: () => boolean | string;
  setLoading?: (loading: boolean | string) => void;
};

// ---------------------------------------------------------------------------
// Text extraction utilities
// ---------------------------------------------------------------------------

/** Extract copyable text from assistant response. */
export function extractCopyableText(response: CopyableResponse): string {
  const collectText = (assistantOnly: boolean) => {
    const chunks = (response.output || []).flatMap((item: CopyableMessage) => {
      if (assistantOnly && item.role !== "assistant") return [];

      if (typeof item.content === "string") {
        return [item.content];
      }

      if (!Array.isArray(item.content)) {
        return [];
      }

      return item.content.flatMap((content: CopyableContent) => {
        if (content.type === "text" && typeof content.text === "string") {
          return [content.text];
        }

        if (content.type === "refusal" && typeof content.refusal === "string") {
          return [content.refusal];
        }

        return [];
      });
    });

    return chunks.filter(Boolean).join("\n\n").trim();
  };

  return collectText(true) || JSON.stringify(response);
}

/** Extract plain text from user message content. */
export function extractUserMessageText(m: any): string {
  if (typeof m.content === "string") return m.content;
  if (!Array.isArray(m.content)) return "";
  return m.content
    .filter((p: any) => p.type === "text")
    .map((p: any) => p.text || "")
    .join("\n");
}

export function extractTextFromMessage(msg: any): string {
  const innerMessage = msg?.cards?.[0]?.data?.input?.[0];
  if (!innerMessage) return "";
  return extractUserMessageText(innerMessage);
}

// ---------------------------------------------------------------------------
// Clipboard utilities
// ---------------------------------------------------------------------------

/** Copy text to clipboard with fallback for non-secure contexts. */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }

  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "absolute";
  textarea.style.left = "-9999px";
  document.body.appendChild(textarea);

  let copied = false;
  try {
    textarea.focus();
    textarea.select();
    copied = document.execCommand("copy");
  } finally {
    document.body.removeChild(textarea);
  }

  if (!copied) {
    throw new Error("Failed to copy text");
  }
}

// ---------------------------------------------------------------------------
// Timestamp formatting utilities
// ---------------------------------------------------------------------------

/** Format a unix timestamp (seconds or milliseconds) to a short time string (HH:mm:ss). */
export function formatMessageTime(ts: number): string {
  if (!ts) return "";
  // Normalize to milliseconds
  const ms = ts < 1e12 ? ts * 1000 : ts;
  const date = new Date(ms);
  const now = new Date();
  const hours = date.getHours().toString().padStart(2, "0");
  const minutes = date.getMinutes().toString().padStart(2, "0");
  const seconds = date.getSeconds().toString().padStart(2, "0");
  const time = `${hours}:${minutes}:${seconds}`;

  const isToday =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();
  if (isToday) return time;

  const month = (date.getMonth() + 1).toString().padStart(2, "0");
  const day = date.getDate().toString().padStart(2, "0");
  if (date.getFullYear() === now.getFullYear()) {
    return `${month}-${day} ${time}`;
  }
  return `${date.getFullYear()}-${month}-${day} ${time}`;
}

// ---------------------------------------------------------------------------
// Error response utilities
// ---------------------------------------------------------------------------

/** Build a 400 error response when model is not configured. */
export function buildModelError(): Response {
  return new Response(
    JSON.stringify({
      error: "Model not configured",
      message: "Please configure a model first",
    }),
    { status: 400, headers: { "Content-Type": "application/json" } },
  );
}

/**
 * Build a 503 error response when the backend is unreachable.
 * 与 buildModelError 区分：后端失联时明确提示"后端服务未启动"，
 * 而非误导用户去选模型（避免把"连不上后端"误判为"没配模型"）。
 */
export function buildBackendOfflineError(): Response {
  return new Response(
    JSON.stringify({
      error: "Backend unreachable",
      message: "后端服务未启动或连接失败，请确认后端已启动后重试",
    }),
    { status: 503, headers: { "Content-Type": "application/json" } },
  );
}

// ---------------------------------------------------------------------------
// URL normalization utilities
// ---------------------------------------------------------------------------

/** Decode each path segment; keeps `/` delimiters (including repeated `/`). */
function decodeUriPathSegments(path: string): string {
  return path
    .split("/")
    .map((segment) => {
      if (!segment) return segment;
      try {
        return decodeURIComponent(segment);
      } catch {
        return segment;
      }
    })
    .join("/");
}

/** Convert file URL to stored path for backend: keep full path after `/files/preview/`. */
export function toStoredName(v: string): string {
  const marker = "/files/preview/";
  const idx = v.indexOf(marker);
  if (idx !== -1) {
    let rest = v.slice(idx + marker.length);
    const q = rest.indexOf("?");
    if (q !== -1) rest = rest.slice(0, q);
    const h = rest.indexOf("#");
    if (h !== -1) rest = rest.slice(0, h);
    if (rest) {
      const decoded = decodeUriPathSegments(rest);
      // Windows absolute path: C:\... or C:/...
      const isWindowsAbsolute = /^[a-zA-Z]:[\\/]/.test(decoded);
      if (isWindowsAbsolute) return decoded;
      return decoded.startsWith("/") ? decoded : `/${decoded}`;
    }
  }
  return v;
}

/** Convert content part URLs to stored name format. */
export function normalizeContentUrls(part: any): any {
  const p = { ...part };
  if (p.type === "image" && typeof p.image_url === "string")
    p.image_url = toStoredName(p.image_url);
  if (p.type === "file" && typeof p.file_url === "string")
    p.file_url = toStoredName(p.file_url);
  if (p.type === "audio" && typeof p.data === "string")
    p.data = toStoredName(p.data);
  if (p.type === "video" && typeof p.video_url === "string")
    p.video_url = toStoredName(p.video_url);
  return p;
}

/** Turn a backend content URL (path or full URL) into a full URL for display. */
export function toDisplayUrl(url: string | undefined): string {
  if (!url) return "";
  if (url.startsWith("http://") || url.startsWith("https://")) return url;
  if (url.startsWith("file://")) url = url.replace("file://", "");
  return chatApi.filePreviewUrl(url.startsWith("/") ? url : `/${url}`);
}

// ---------------------------------------------------------------------------
// DOM utilities
// ---------------------------------------------------------------------------

/** Set textarea value and trigger input event for React state sync.
 * Uses native value setter to bypass React's internal value tracker.
 */
export function setTextareaValue(textarea: HTMLTextAreaElement, value: string) {
  const nativeValueSetter = Object.getOwnPropertyDescriptor(
    HTMLTextAreaElement.prototype,
    "value",
  )?.set;
  if (nativeValueSetter) {
    nativeValueSetter.call(textarea, value);
  } else {
    textarea.value = value;
  }
  textarea.selectionStart = textarea.selectionEnd = value.length;
  const event = new Event("input", { bubbles: true });
  textarea.dispatchEvent(event);
}

// ---------------------------------------------------------------------------
// SSE stream throttling
// ---------------------------------------------------------------------------
// The chat library calls ``updateMessage`` on every SSE token, which triggers
// a full Markdown re-parse of the accumulated content (O(n²) over response
// length). For a 2000-token response that's ~2000 re-parses — the main cause
// of "长时间聊天会很卡". Throttling the byte stream from ~100 flushes/s to
// ~20/s (50ms interval) cuts re-parse cost 5x without perceptible latency.
//
// SSE parsers split on ``\n\n`` and are chunk-agnostic (HTTP chunks never
// align with event boundaries anyway), so merging raw bytes across flushes
// is safe — no event-splitting issues.

function mergeUint8Arrays(arrays: Uint8Array[]): Uint8Array {
  if (arrays.length === 1) return arrays[0];
  const total = arrays.reduce((sum: any, a: any) => sum + a.length, 0);
  const merged = new Uint8Array(total);
  let offset = 0;
  for (const a of arrays) {
    merged.set(a, offset);
    offset += a.length;
  }
  return merged;
}

/**
 * Wrap a Response so its body ReadableStream buffers chunks and flushes them
 * at a fixed interval, reducing downstream SSE event processing frequency.
 *
 * - ``flushIntervalMs <= 0`` or null body → returns the original response
 *   unchanged (backward compatible).
 * - Otherwise: chunks read from the underlying body are accumulated in a
 *   buffer; every ``flushIntervalMs`` the buffer is merged into one chunk
 *   and enqueued. On stream end the remaining buffer is flushed before
 *   close. On error the error is propagated. On cancel the timer and
 *   underlying reader are cleaned up.
 */
export function throttleResponseBody(
  response: Response,
  flushIntervalMs: number,
): Response {
  if (flushIntervalMs <= 0 || !response.body) return response;

  const reader = response.body.getReader();
  let buffer: Uint8Array[] = [];
  let flushTimer: ReturnType<typeof setInterval> | null = null;

  // Flush only *complete* SSE events (terminated by a blank line). This
  // preserves the SSE event boundary so downstream parsers never miss the
  // trailing `status: completed` event, which previously got merged across
  // a timer boundary and was silently dropped (UI stuck on "generating").
  const flush = (controller: ReadableStreamDefaultController<Uint8Array>) => {
    if (buffer.length === 0) return;
    const merged = mergeUint8Arrays(buffer);
    const SSE_SEP = new TextEncoder().encode('\n\n');
    const idx = lastIndexOf(merged, SSE_SEP);
    if (idx === -1) return; // no complete event yet, keep buffering
    const complete = merged.subarray(0, idx + SSE_SEP.length);
    const rest = merged.subarray(idx + SSE_SEP.length);
    controller.enqueue(complete);
    buffer = rest.length > 0 ? [rest] : [];
  };

  // On stream end, force-flush *everything* left in the buffer — including
  // partial events (e.g. a tail error frame emitted when the backend aborts
  // mid-stream). Without this, the trailing `status: completed` (or an error
  // envelope) could be silently dropped and the UI would stay stuck on
  // "generating". Never leave bytes un-enqueued before `controller.close()`.
  const forceFlush = (controller: ReadableStreamDefaultController<Uint8Array>) => {
    if (buffer.length === 0) return;
    const merged = mergeUint8Arrays(buffer);
    controller.enqueue(merged);
    buffer = [];
  };

  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      flushTimer = setInterval(() => flush(controller), flushIntervalMs);

      void (async () => {
        try {
          for (;;) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer.push(value);
          }
          if (flushTimer) clearInterval(flushTimer);
          // Emit any remaining complete events first, then force-flush
          // anything left (partial tail frames) so nothing is dropped, and
          // finally close.
          flush(controller);
          forceFlush(controller);
          controller.close();
        } catch (e) {
          if (flushTimer) clearInterval(flushTimer);
          controller.error(e);
        }
      })();
    },
    cancel() {
      if (flushTimer) clearInterval(flushTimer);
      void reader.cancel();
    },
  });

  return new Response(stream, {
    status: response.status,
    statusText: response.statusText,
    headers: response.headers,
  });
}

/** Returns the index of the last occurrence of `needle` in `haystack`, or -1. */
function lastIndexOf(haystack: Uint8Array, needle: Uint8Array): number {
  if (needle.length === 0 || haystack.length < needle.length) return -1;
  for (let i = haystack.length - needle.length; i >= 0; i--) {
    let ok = true;
    for (let j = 0; j < needle.length; j++) {
      if (haystack[i + j] !== needle[j]) {
        ok = false;
        break;
      }
    }
    if (ok) return i;
  }
  return -1;
}

// Re-export the shared SSE line parser so existing consumers that import
// from this module keep working.
export { parseSSEEventLine } from "../../utils/sse";
