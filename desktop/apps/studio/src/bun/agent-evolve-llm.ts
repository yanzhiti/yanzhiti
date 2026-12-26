/**
 * 自进化用的**本地模型**通道。
 *
 * 为什么单独一个文件：自进化必须在**本机模型**上跑（不能把用户的运行轨迹、报错、
 * 记忆内容发到云端），而且它是后台任务 —— 不能跟前台对话抢同一条链路的构造逻辑。
 *
 * 两条硬规矩：
 * 1. **只读判定、绝不改设置**。判据是 `SERVER_MODE === "local"` + 端口探测；
 *    用户切了云端就说明他不想用本地，这里就安静降级，**绝不**去
 *    `updateSettings({ SERVER_MODE: "local" })` 抢回来。
 * 2. **不可用是常态，不是错误**。本地模型经常没启动（用户没开、在下载、崩了），
 *    所以这里一律返回 `{ ok: false, reason }` 而不抛异常，调用方降级为纯规则模式
 *    —— 自进化不能因为模型没起就把应用拖挂。
 */
import { createModels, createProvider, type Model } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";

import { getChatBaseUrl } from "./chat";
import { openAiApiRoot } from "./chat-endpoint";
import { chatModelSupportsImages, getChatModelLabel, getChatRequestModelId } from "./chat-model";
import { getSetting } from "./db/settings";
import { recordTokenUsage } from "./usage";
import * as ServerManager from "./server-manager";
import * as CloudProviders from "./cloud-providers";
import { detectEvolveTimeoutMs } from "./evolve-timeout-detector";
import { inferenceTimeoutMs } from "./inference-timeout-policy";
import { detectEvolveMaxTokens } from "./evolve-max-tokens-detector";
import { LOCAL_CONTEXT_WINDOW_DEFAULT, REMOTE_CONTEXT_WINDOW_DEFAULT } from "./agent-context";

/**
 * 自进化推理用的上下文窗口（单一事实来源）。
 *
 * - 本地：跟随 SERVER_CTX_SIZE（与 buildModel / currentModelKey 同口径），非法值回落本地默认；
 * - 云端：用远端窗口默认 262144。旧代码这里写死 32768，与 chat / Agent 的远端口径不一致 ——
 *   云端模型窗口远大于本地，用本地小窗口算 available（见 detectEvolveMaxTokens）会把
 *   长 prompt 场景的输出预算压到下限，导致进化反思文本被截断。
 */
export function evolveContextWindow(useCloud: boolean, serverCtx: string | number): number {
  if (useCloud) return REMOTE_CONTEXT_WINDOW_DEFAULT;
  const n = Number(serverCtx);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : LOCAL_CONTEXT_WINDOW_DEFAULT;
}

/**
 * 本地模型现在能不能用。
 *
 * 两种都算可用：应用自己拉起的推理服务（status === "running"），或端口上本来就
 * 有个 OpenAI 兼容服务（用户外部起的 llama-server / ollama 之类）。
 */
export async function localModelReady(): Promise<boolean> {
  // 用户在设置里选了云端：不抢，直接判定不可用。
  if (getSetting("SERVER_MODE") !== "local") return false;
  if (ServerManager.getStatus() === "running") return true;
  return ServerManager.probeLocalServer();
}

/**
 * 按当前设置组装一个本地 Model。
 *
 * 与 `agent.ts` 的 `buildModel()` 同源的取值（那三个函数都是 export 的），但有两处
 * 刻意不同：
 * - `reasoning: false`：后台自进化不需要思考参数，弱模型遇到不支持的推理字段会 400；
 * - `maxTokens` 取小值：反思文本短，给大了只是拖慢本地推理。
 */
export function buildLocalModel(): Model<"openai-completions"> {
  const base = getChatBaseUrl().replace(/\/+$/, "");
  const id = getChatRequestModelId();
  const contextWindow = evolveContextWindow(false, getSetting("SERVER_CTX_SIZE"));
  return {
    id,
    name: getChatModelLabel() || id,
    api: "openai-completions",
    provider: "yanzhiti-desk",
    baseUrl: openAiApiRoot(base),
    reasoning: false,
    input: chatModelSupportsImages() ? ["text", "image"] : ["text"],
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow,
    maxTokens: detectEvolveMaxTokens({ contextWindow }),
  };
}

/** 一次性补全的结果：失败也只给 reason，不抛。 */
export type LocalCompletion = { ok: true; text: string } | { ok: false; reason: string };

/**
 * 用本地模型做一次 non-streaming 补全。
 *
 * 重试设为 0：后台任务重试只会让本就吃紧的本地推理更慢，宁可这一轮跳过、
 * 下一轮再来。所有异常都被吞成 `ok:false`，这是调用方能无条件 await 的前提。
 */
export async function completeWithLocalModel(
  prompt: string,
  opts: { systemPrompt?: string; maxTokens?: number; signal?: AbortSignal } = {},
): Promise<LocalCompletion> {
  // 进化模型来源：配了云厂商+模型就用云（出网、产生费用），否则用本地模型。
  const evolveProviderId = (getSetting("AGENT_EVOLVE_PROVIDER_ID") ?? "").trim();
  const evolveModelName = (getSetting("AGENT_EVOLVE_PROVIDER_MODEL") ?? "").trim();
  const useCloud = evolveProviderId !== "" && evolveModelName !== "";

  let model: Model<"openai-completions">;
  let apiKey: string | undefined;
  let keyless: boolean;

  if (useCloud) {
    const provider = CloudProviders.resolveCloudProvider(evolveProviderId);
    if (!provider) return { ok: false, reason: "进化云模型服务商不可用（已删除或 Key 过期）" };
    const base = provider.baseUrl.replace(/\/+$/, "");
    const ctxWindow = evolveContextWindow(true, "");
    model = {
      id: evolveModelName,
      name: evolveModelName,
      api: "openai-completions",
      provider: "yanzhiti-evolve-cloud",
      baseUrl: openAiApiRoot(base),
      reasoning: false,
      input: ["text"],
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
      contextWindow: ctxWindow,
      maxTokens: detectEvolveMaxTokens({ contextWindow: ctxWindow }),
    };
    apiKey = provider.apiKey.trim() || undefined;
    keyless = !apiKey;
  } else {
    if (!(await localModelReady())) return { ok: false, reason: "本地模型未运行" };
    model = buildLocalModel();
    const key = getSetting("VLLM_API_KEY");
    apiKey = key && key !== "EMPTY" ? key : undefined;
    keyless = !apiKey;
  }

  const models = createModels();
  models.setProvider(
    createProvider({
      id: "yanzhiti-desk",
      name: "YANZHITI DESK",
      baseUrl: model.baseUrl,
      auth: {
        apiKey: {
          name: "EVOLVE_API_KEY",
          resolve: async () => ({ auth: { apiKey }, source: "env" as const }),
        },
      },
      models: [model],
      api: openAICompletionsApi() as never,
    }),
  );

  const effectiveMaxTokens =
    opts.maxTokens ??
    detectEvolveMaxTokens({
      contextWindow: model.contextWindow,
      promptLength: prompt.length,
      systemPromptLength: opts.systemPrompt?.length,
    });
  const timeout = AbortSignal.timeout(
    inferenceTimeoutMs(
      detectEvolveTimeoutMs({
        contextWindow: model.contextWindow,
        maxTokens: effectiveMaxTokens,
        promptLength: prompt.length,
        systemPromptLength: opts.systemPrompt?.length,
        serverRunning: ServerManager.getStatus() === "running",
      }),
    ),
  );
  const signal = opts.signal ? AbortSignal.any([opts.signal, timeout]) : timeout;
  // 免密网关 / 本地 llama.cpp 要求请求里的 Authorization 头要么为空 Bearer，要么不带。
  // pi-ai 适配器强制加 `Bearer <apiKey>`，这里注入空 Bearer 头覆盖掉哨兵，避免 401。
  try {
    const reply = await models.completeSimple(
      model,
      {
        ...(opts.systemPrompt ? { systemPrompt: opts.systemPrompt } : {}),
        messages: [
          { role: "user", content: [{ type: "text", text: prompt }], timestamp: Date.now() },
        ],
      },
      {
        maxTokens: effectiveMaxTokens,
        maxRetries: 0,
        signal,
        ...(keyless ? { headers: { authorization: "Bearer " } } : {}),
      },
    );
    // 后台调用同样是实打实的推理开销，记进用量账本，否则这部分算力完全看不见。
    recordTokenUsage({ channel: "agent", model: model.name, usage: reply.usage });
    const text = (reply.content ?? [])
      .map((block) =>
        block && typeof block === "object" && "text" in block ? String(block.text ?? "") : "",
      )
      .join("")
      .trim();
    if (!text) return { ok: false, reason: "模型返回空内容" };
    return { ok: true, text };
  } catch (error) {
    return { ok: false, reason: error instanceof Error ? error.message : String(error) };
  }
}
