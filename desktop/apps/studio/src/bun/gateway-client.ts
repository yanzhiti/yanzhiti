/**
 * 网关客户端适配层：供 Work2Skill 的归纳 Agent 调用。
 *
 * 复用 05 的 db/settings 读取网关地址，调 /v1/chat/completions。
 * 不依赖 04 的独立 gateway-client，而是走 05 的设置体系。
 */
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";

export type ChatMessage = {
  role: "system" | "user" | "assistant";
  content: string;
};

export type ChatCompletionOptions = {
  model?: string;
  messages: ChatMessage[];
  temperature?: number;
  maxTokens?: number;
  stream?: boolean;
  signal?: AbortSignal;
};

export type ChatCompletionResult = {
  content: string;
  model: string;
  usage?: { promptTokens: number; completionTokens: number };
};

function getGatewayUrl(): string {
  return getSetting("GATEWAY_URL") || "http://127.0.0.1:10000";
}

function getGatewayApiKey(): string {
  return getSetting("GATEWAY_API_KEY") || "";
}

/**
 * 调用网关 /v1/chat/completions（非流式）。
 */
export async function chatCompletion(opts: ChatCompletionOptions): Promise<ChatCompletionResult> {
  const url = `${getGatewayUrl()}/v1/chat/completions`;
  const apiKey = getGatewayApiKey();
  const model = opts.model || "default";

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (apiKey) {
    headers["Authorization"] = `Bearer ${apiKey}`;
  }

  const body = {
    model,
    messages: opts.messages,
    temperature: opts.temperature ?? 0.7,
    max_tokens: opts.maxTokens ?? 4096,
    stream: false,
  };

  logEvent({
    source: "work2skill",
    event: "gateway.chat.start",
    message: `chatCompletion: ${model}, ${opts.messages.length} messages`,
  });

  const resp = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal: opts.signal,
  });

  if (!resp.ok) {
    const text = await resp.text();
    logEvent({
      level: "error",
      source: "work2skill",
      event: "gateway.chat.failed",
      message: `chatCompletion failed: ${resp.status} ${text.slice(0, 500)}`,
    });
    throw new Error(`Gateway chat failed: ${resp.status} ${text.slice(0, 200)}`);
  }

  const data = (await resp.json()) as any;
  const content = data.choices?.[0]?.message?.content ?? "";
  const result: ChatCompletionResult = {
    content,
    model: data.model ?? model,
    usage: data.usage
      ? {
          promptTokens: data.usage.prompt_tokens ?? 0,
          completionTokens: data.usage.completion_tokens ?? 0,
        }
      : undefined,
  };

  logEvent({
    source: "work2skill",
    event: "gateway.chat.done",
    message: `chatCompletion done: ${result.content.length} chars`,
  });

  return result;
}
