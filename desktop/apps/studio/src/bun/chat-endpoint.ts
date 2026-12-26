/**
 * OpenAI 兼容端点解析（从设置推导 base URL 与 API 根）。
 *
 * 独立成模块是为了打破依赖环：chat.ts 被 knowledge.ts / kb-ingest.ts 间接依赖，
 * 而三元组抽取（kb-triples.ts）和摄取管道都需要端点解析，却不能 import chat.ts
 * （否则 chat → knowledge → kb-triples → chat 成环）。chat.ts 通过 re-export
 * 保持既有的 `import { getChatBaseUrl } from "./chat"` 引用全部不变。
 *
 * 只依赖 db/settings，不 import chat.ts / knowledge.ts。
 */
import { getActiveServerPort, getSetting } from "./db/settings";

/** Resolve the OpenAI-compatible base URL (without the /v1 suffix). */
export function getChatBaseUrl(): string {
  const isLocal = getSetting("SERVER_MODE") === "local";
  if (isLocal) {
    const host = getSetting("SERVER_HOST") || "127.0.0.1";
    const port = getActiveServerPort();
    return `http://${host}:${port}`;
  }
  return (getSetting("VLLM_API_BASE") || "").replace(/\/+$/, "").replace(/\/v1$/, "");
}

/**
 * OpenAI 兼容 API 根：pi-ai / OpenAI SDK 会直接在它后面拼 `/chat/completions`。
 *
 * 只有末段**不是**版本段时才补 `/v1` —— `https://api.openai.com` 要补，但
 * 火山方舟的 `https://ark.cn-beijing.volces.com/api/plan/v3` 本身就是 API 根，
 * 再补一次会拼出 `…/api/plan/v3/v1/chat/completions`，服务端返回 **404 且空 body**，
 * 界面上就是那句没头没尾的「404 status code (no body)」。
 */
export function openAiApiRoot(base: string): string {
  const trimmed = base.replace(/\/+$/, "");
  return /\/v\d[\w.]*$/i.test(trimmed) ? trimmed : `${trimmed}/v1`;
}
