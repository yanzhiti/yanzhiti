/**
 * 本地模型发现与调用（L0 基础设施）。
 *
 * 发现顺序：
 *   1. 显式环境变量 YZT_RSI_BASE_URL / YZT_RSI_MODEL
 *   2. 运行中应用的控制 socket（能拿到运行期端口 override，最准）
 *   3. 离线设置库（SERVER_HOST / 引擎端口 / CHAT_MODEL）
 *   4. 常见端口探测（LM Studio 1234、llama.cpp 18080/8080、Ollama 11434…）
 *
 * 所有请求只走 loopback；全局 fetch 的代理补丁对 loopback 天然放行。
 * no_raise：任何失败都返回 { ok:false, reason }，绝不中断 RSI 循环。
 */
import { existsSync } from "node:fs";
import { rsiConfig } from "./config";
import { extractJson, isRecord, truncate } from "./util";
import type { ModelEndpoint, RsiResult } from "./types";

const CANDIDATE_PORTS = [18080, 1234, 8080, 8081, 8082, 11434, 8000, 9000];

/** 只接受本机端点：RSI 引擎默认走本地模型，不误用云端 API 余额。 */
function isLoopback(host: string): boolean {
  try {
    const ip = new URL(`http://${host}`).hostname;
    return ip === '127.0.0.1' || ip === '::1' || ip === 'localhost';
  } catch {
    return false;
  }
}

/** 控制 socket 的 status 响应里我们只关心的字段。 */
interface StatusSnapshot {
  mode?: string;
  server?: { host?: string; port?: number; status?: string; engine?: string };
}

function normalizeRoot(root: string): string {
  const trimmed = root.trim();
  const isAbsolute = trimmed.startsWith('/') || trimmed.startsWith('http://') || trimmed.startsWith('https://');
  const normalized = isAbsolute ? trimmed : '/' + trimmed;
  return normalized;
}

async function probeModels(base: string, apiKey: string, timeoutMs: number): Promise<string[] | undefined> {
  try {
    const headers: Record<string, string> = {};
    if (apiKey && apiKey !== "EMPTY") headers.Authorization = `Bearer ${apiKey}`;
    const res = await fetch(`${normalizeRoot(base)}/models`, {
      headers,
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) return undefined;
    const body: unknown = await res.json();
    if (!isRecord(body) || !Array.isArray(body.data)) return undefined;
    const ids = body.data
      .map((entry) => (isRecord(entry) && typeof entry.id === "string" ? entry.id : ""))
      .filter((id) => id.length > 0);
    return ids.length > 0 ? ids : undefined;
  } catch {
    return undefined;
  }
}

/** 从运行中应用的控制 socket 读取状态（socket 文件残留时自动失败）。 */
async function fromControlSocket(): Promise<ModelEndpoint | undefined> {
  try {
    const { resolveControlSocket } = await import("../../cli/data-dir");
    const socket = await resolveControlSocket();
    if (!socket || !existsSync(socket)) return undefined;
    const res = await fetch("http://control", {
      unix: socket,
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ cmd: "status", payload: {} }),
      signal: AbortSignal.timeout(5_000),
    });
    if (!res.ok) return undefined;
    const body: unknown = await res.json();
    if (!isRecord(body) || !isRecord(body.data)) return undefined;
    const status = body.data as StatusSnapshot;
    const server = status.server;
    if (!server?.port || status.mode && status.mode !== "local") return undefined;
    const host = server.host || "127.0.0.1";
    const base = `http://${host}:${server.port}`;
    if (!isLoopback(base)) return undefined;
    const { getAllSettingsFallback } = await import("../../cli/db");
    const settings = await getAllSettingsFallback();
    const apiKey = settings.VLLM_API_KEY ?? "";
    const ids = await probeModels(base, apiKey, 3_000);
    const model = settings.CHAT_MODEL || ids?.[0] || "";
    if (!model) return undefined;
    return { baseUrl: normalizeRoot(base), model, apiKey, source: "control-socket" };
  } catch {
    return undefined;
  }
}

/** 应用未运行时从设置库读取（注意：运行期端口 override 不持久化）。 */
async function fromSettings(): Promise<ModelEndpoint | undefined> {
  try {
    const { getAllSettingsFallback } = await import("../../cli/db");
    const { ENGINE_PORT_KEYS } = await import("../../shared/engines");
    const settings = await getAllSettingsFallback();
    if (settings.SERVER_MODE && settings.SERVER_MODE !== "local") return undefined;
    const engine = settings.INFERENCE_ENGINE || "llama.cpp";
    const portKey = (ENGINE_PORT_KEYS as Record<string, string | undefined>)[engine] ?? "SERVER_PORT";
    const port = settings[portKey] || settings.SERVER_PORT || "18080";
    const host = settings.SERVER_HOST || "127.0.0.1";
    const base = settings.VLLM_API_BASE
      ? settings.VLLM_API_BASE.replace(/\/+$/, "")
      : `http://${host}:${port}`;
    if (!isLoopback(base)) return undefined; // 远端 API 不算本地模型，避免误烧云端额度
    const apiKey = settings.VLLM_API_KEY ?? "";
    const ids = await probeModels(base, apiKey, 3_000);
    const model = settings.CHAT_MODEL || settings.LOCAL_MODEL_NAME || ids?.[0] || "";
    if (!model) return undefined;
    return { baseUrl: normalizeRoot(base), model, apiKey, source: "settings-db" };
  } catch {
    return undefined;
  }
}

/** 兜底：扫描常见本地端口，取 /v1/models 第一个模型。 */
async function fromPortScan(): Promise<ModelEndpoint | undefined> {
  for (const port of CANDIDATE_PORTS) {
    const base = `http://127.0.0.1:${port}`;
    const ids = await probeModels(base, "", 1_500);
    if (ids?.[0]) {
      return { baseUrl: normalizeRoot(base), model: ids[0], apiKey: "", source: `port-scan:${port}` };
    }
  }
  return undefined;
}

/** 自动发现可用的本地 OpenAI 兼容端点。 */
export async function discoverEndpoint(): Promise<RsiResult<ModelEndpoint>> {
  const explicit = rsiConfig().model;
  if (explicit.baseUrl && explicit.model) {
    return {
      ok: true,
      data: {
        baseUrl: normalizeRoot(explicit.baseUrl),
        model: explicit.model,
        apiKey: explicit.apiKey,
        source: "explicit-env",
      },
    };
  }

  const found =
    (await fromControlSocket()) ??
    (await fromSettings()) ??
    (await fromPortScan());
  if (found) return { ok: true, data: found };

  return {
    ok: false,
    reason:
      "未发现本地模型端点：先启动 YANZHITI 本地服务/LM Studio，或设置 YZT_RSI_BASE_URL + YZT_RSI_MODEL",
  };
}

export interface ChatOptions {
  system?: string;
  endpoint?: ModelEndpoint;
  maxTokens?: number;
  temperature?: number;
  timeoutMs?: number;
  /** LM Studio / OpenAI json_schema 结构化输出；弱模型靠它才能稳定产出 JSON。 */
  jsonSchema?: unknown;
}

async function chatRaw(prompt: string, options: ChatOptions): Promise<RsiResult<string>> {
  let endpoint: ModelEndpoint;
  if (options.endpoint) {
    endpoint = options.endpoint;
  } else {
    const discovered = await discoverEndpoint();
    if (!discovered.ok) return discovered;
    endpoint = discovered.data;
  }

  const cfg = rsiConfig();
  const messages: Array<{ role: string; content: string }> = [];
  if (options.system) messages.push({ role: "system", content: options.system });
  messages.push({ role: "user", content: prompt });

  const headers: Record<string, string> = { "content-type": "application/json" };
  if (endpoint.apiKey && endpoint.apiKey !== "EMPTY") {
    headers.Authorization = `Bearer ${endpoint.apiKey}`;
  }

  try {
    const res = await fetch(`${endpoint.baseUrl}/chat/completions`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        model: endpoint.model,
        messages,
        stream: false,
        max_tokens: options.maxTokens ?? cfg.model.maxTokens,
        temperature: options.temperature ?? 0.2,
        // Qwen3.5 这类思考模型默认把预算烧在 reasoning 上，content 会空；
        // 不支持的服务端会忽略此参数。
        chat_template_kwargs: { enable_thinking: cfg.model.enableThinking },
        // 严格档：让 serve 层按 json_schema 强校验（稳定但弱模型易 502）；
        // 宽松档（YZT_RSI_STRICT_SCHEMA=0）：不发 response_format，靠 extractJson 容错，
        // 由 G9b 等静态门兜底格式之外的语义错误。两档可 A/B 对比。
        ...(options.jsonSchema && cfg.strictJsonSchema
          ? {
              response_format: {
                type: "json_schema",
                json_schema: { name: "rsi_structured_output", strict: true, schema: options.jsonSchema },
              },
            }
          : {}),
      }),
      signal: AbortSignal.timeout(options.timeoutMs ?? cfg.model.timeoutMs),
    });
    if (!res.ok) {
      return { ok: false, reason: `模型返回 HTTP ${res.status}: ${truncate(await res.text(), 200)}` };
    }
    const body: unknown = await res.json();
    if (!isRecord(body) || !Array.isArray(body.choices) || body.choices.length === 0) {
      return { ok: false, reason: "模型响应缺少 choices" };
    }
    const first = body.choices[0];
    if (!isRecord(first) || !isRecord(first.message)) {
      return { ok: false, reason: "模型响应缺少 message" };
    }
    const message = first.message;
    const content = typeof message.content === "string" ? message.content : "";
    const reasoning = typeof message.reasoning_content === "string" ? message.reasoning_content : "";
    // 兜底：某些模板把最终答案塞进 reasoning_content；content 为空时用它解析。
    const text = content.trim().length > 0 ? content : reasoning;
    if (text.trim().length === 0) {
      return { ok: false, reason: "模型响应 content 与 reasoning_content 都为空" };
    }
    return { ok: true, data: text };
  } catch (error) {
    return { ok: false, reason: `模型调用失败: ${truncate(String(error), 200)}` };
  }
}

/** 文本补全。 */
export async function chatText(prompt: string, options: ChatOptions = {}): Promise<RsiResult<string>> {
  return chatRaw(prompt, options);
}

/** JSON 补全：解析失败也返回 ok:false，交给上层重试/降级。 */
export async function chatJson(prompt: string, options: ChatOptions = {}): Promise<RsiResult<unknown>> {
  const result = await chatRaw(prompt, {
    ...options,
    system: `${options.system ? `${options.system}\n` : ""}只输出严格 JSON，不要 markdown 围栏，不要解释文字。`,
  });
  if (!result.ok) return result;
  const parsed = extractJson(result.data);
  if (parsed === undefined) {
    return { ok: false, reason: `模型输出不是合法 JSON: ${truncate(result.data, 200)}` };
  }
  return { ok: true, data: parsed };
}
