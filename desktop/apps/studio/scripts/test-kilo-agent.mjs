// 用与 agent.ts 完全相同的 pi-ai 代码路径（createProvider + streamSimple）直连 Kilo，
// 隔离「空回合」到底是 pi-ai 适配器 / Kilo 协议问题，还是 agent 的完整请求（系统提示+工具）问题。
import { createModels, createProvider } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";

const model = {
  id: "kilo-auto/free",
  name: "kilo-auto/free",
  api: "openai-completions",
  provider: "yanzhiti-desk",
  baseUrl: "https://api.kilo.ai/api/gateway/v1",
  reasoning: false,
  input: ["text"],
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  contextWindow: 8192,
  maxTokens: 4096,
};

const models = createModels();
models.setProvider(
  createProvider({
    id: "yanzhiti-desk",
    name: "YANZHITI DESK",
    baseUrl: model.baseUrl,
    auth: {
      apiKey: {
        name: "test",
        resolve: async () => ({ auth: { apiKey: undefined }, source: "env" }),
      },
    },
    models: [model],
    api: openAICompletionsApi(),
  }),
);

const context = {
  messages: [
    {
      role: "user",
      content: [{ type: "text", text: "用一句话介绍你自己，并说出你的名字。" }],
      timestamp: Date.now(),
    },
  ],
  tools: [],
};

let text = "";
let reasoning = "";
let hadTool = false;
try {
  const stream = models.streamSimple(model, context, {
    headers: { authorization: "Bearer " },
    maxRetries: 0,
  });
  for await (const ev of stream) {
    if (ev.type === "text_delta") text += ev.delta;
    else if (ev.type === "thinking_delta") reasoning += ev.delta;
    else if (ev.type === "toolcall_delta") hadTool = true;
    else if (ev.type === "error") console.log("STREAM ERROR:", ev.error?.errorMessage || ev.reason);
    else if (ev.type === "done") console.log("DONE stopReason=", ev.reason);
  }
  console.log("=== RESULT ===");
  console.log("TEXT_LEN=", text.length, "TEXT=", JSON.stringify(text.slice(0, 300)));
  console.log("REASONING_LEN=", reasoning.length);
  console.log("HAD_TOOL=", hadTool);
} catch (e) {
  console.log("THREW:", e?.message || e);
}
