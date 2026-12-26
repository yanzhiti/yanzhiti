/**
 * 上下文占用（对齐 Codex 的 get_context_remaining / 状态行）。
 *
 * 为什么需要：本地模型窗口往往只有 8k~32k，长任务跑到一半"还剩多少"直接决定
 * 它该继续读文件还是先收尾。现在压缩发生时才在轨迹里说一句，模型和用户
 * 都看不见占用曲线，于是要么过早收手、要么一头撞上压缩。
 *
 * 两个数据来源，优先用真实的：
 * 1. **上一轮的真实用量**（服务端返回的 `usage.prompt_tokens`）：本轮请求发出去
 *    多少 token 是实测值，会话内一直有效；
 * 2. 没有实测值时按消息估算 —— 用的就是压缩那套 `estimateTokens`，
 *    所以显示的"预算占比"和真正触发压缩的判据是同一个数，不会互相打架。
 */
import { estimateMessagesTokens } from "./agent-compaction";
import { getHistory } from "./chat";
import { getActiveInferenceEngine, getSetting } from "./db/settings";
import { classifyAttentionArch, type AttentionArch } from "../shared/modelscope";
import { clampContextWindow, detectModelContextLimit } from "./model-context-limit";
import { inklingFastCtxSize } from "./runtimes/llama-inkling-speedup";

export type ContextUsage = {
  /** 模型窗口（本地按引擎取 SERVER_CTX_SIZE / STRATA_CTX_SIZE，远端 REMOTE_CTX_SIZE）。 */
  windowTokens: number;
  /** 压缩预算（= 活跃上下文上限；小窗口会被收紧，见 effectiveActiveBudget）。 */
  budgetTokens: number;
  /** 已占用（实测优先，其次估算）。 */
  usedTokens: number;
  remainingTokens: number;
  /** 已占用 / 预算，0–100（超过 100 表示已经顶到压缩线）。 */
  percent: number;
  /** usedTokens 的来源：usage = 上一轮实测，estimate = 按消息估算。 */
  source: "usage" | "estimate";
  /** 窗口来源：setting = 显式设置/自动校正，default = 模式默认值。 */
  windowSource?: "setting" | "default";
};

/** 会话里最近一轮实测的 prompt tokens（由 agent.ts 在回合结束时写入）。 */
const lastPromptTokens = new Map<number, number>();

/**
 * 回合进行中的实时上下文占用（由 `makeContextTransform` 每次请求前写入）。
 *
 * 为什么需要：`contextUsage` 原来只读 DB 历史，而 Agent 回合会跑很久（多个工具步骤），
 * 工具结果只存在于内存 transcript、回合结束才落库 —— 输入框上的占用环整个回合都停在
 * 上一轮的值（新会话就是 0%）。把请求前那一次真实装配结果（assembled + 固定开销）
 * 记下来，前端轮询就能看到它在长。
 */
type LiveContextUsage = ContextUsage & { at: number };
const liveContextUsage = new Map<number, LiveContextUsage>();
/** 实时值的新鲜期：超过就丢弃，回落到实测 / DB 估算（避免回合结束后一直显示旧值）。 */
const LIVE_CONTEXT_TTL_MS = 20_000;

/** 回合进行中写入实时占用（contextUsage 会在 TTL 内优先返回它）。 */
export function rememberLiveContextUsage(
  conversationId: number,
  usage: Omit<ContextUsage, "remainingTokens" | "percent">,
): void {
  const budget = Math.max(1, usage.budgetTokens);
  const used = Math.max(0, usage.usedTokens);
  liveContextUsage.set(conversationId, {
    ...usage,
    usedTokens: used,
    remainingTokens: Math.max(0, budget - used),
    percent: Math.min(100, Math.round((used / budget) * 100)),
    at: Date.now(),
  });
}

/** 丢弃实时占用（切会话 / 重置缓存时用）。 */
export function forgetLiveContextUsage(conversationId: number): void {
  liveContextUsage.delete(conversationId);
}

/**
 * 连续超窗次数：上一轮请求被服务端以 context length 拒掉时累加。
 *
 * 为什么单独记账：超窗错误响应**没有 usage**，`rememberPromptTokens` 拿不到实测值，
 * 压缩的实测校准（makeContextTransform 的 scale）就永远没有证据 —— 预算不收紧、
 * 压缩不触发，重发多少次都同样被拒，用户看到的就是"上下文满了，没有压缩，
 * 而是停止"。记下这笔压力，下一轮 transformContext 就能把预算压下来。
 */
const contextOverflowCount = new Map<number, number>();

export function rememberPromptTokens(
  conversationId: number,
  tokens: number,
  clearOverflow = true,
): void {
  if (tokens > 0) {
    lastPromptTokens.set(conversationId, tokens);
    // 拿到实测 usage = 这次请求真的放进了窗口：溢出压力解除。
    // 但超窗重试路径上，失败的 400 响应也会被 pi-ai 记出一笔 usage（流式 step 里
    // 的 input/cacheWrite）；此时若清掉溢出计数，下一次 rememberContextOverflow
    // 又从 0 开始 → overflowCount 恒 1 → pressure 恒 pressureDecay¹，6 次重试
    // 其实同一强度重复 6 遍，永远压不到位（日志实证）。故失败路径传 false，
    // 让溢出压力在整轮重试里持续累加。
    if (clearOverflow) contextOverflowCount.delete(conversationId);
  }
}

export function forgetPromptTokens(conversationId: number): void {
  lastPromptTokens.delete(conversationId);
  contextOverflowCount.delete(conversationId);
  liveContextUsage.delete(conversationId);
}

/** 上一轮实测的 prompt tokens（压缩阈值校准用）；没有实测值返回 0。 */
export function getPromptTokens(conversationId: number): number {
  return lastPromptTokens.get(conversationId) ?? 0;
}

/** 请求被服务端以超窗拒绝时记账；返回连续溢出次数。 */
export function rememberContextOverflow(conversationId: number): number {
  const next = (contextOverflowCount.get(conversationId) ?? 0) + 1;
  contextOverflowCount.set(conversationId, next);
  return next;
}

/** 连续超窗次数（0 = 无压力，压缩预算按正常的预算线走）。 */
export function contextOverflowCountOf(conversationId: number): number {
  return contextOverflowCount.get(conversationId) ?? 0;
}

/**
 * 整轮成功收尾后显式解除溢出压力。
 * 与 `rememberPromptTokens` 的自动清不同：那个会在每个成功 turn_end 触发，
 * 而一个 agent turn 里成功工具步骤夹在两次超窗重试之间，会把压力误清 →
 * 预算回弹 → 又超窗。压力只能由「整轮真正成功」解除（锯齿自愈的下降沿）。
 */
export function clearContextOverflow(conversationId: number): void {
  contextOverflowCount.delete(conversationId);
}

/** 压缩预算（= 活跃上下文上限），下限 256（与 `agent.ts` 的 transformContext 同一算法）。 */
export function contextBudgetTokens(windowTokens: number): number {
  return effectiveActiveBudget(windowTokens);
}

/**
 * 活跃上下文预算上限（压缩触发线）。
 *
 * 为什么不直接用 60% 窗口：标称窗口大不等于**有效**上下文大。本地 7B 级模型
 * 即便标称 32K / 64K，长上下文里的注意力也会明显衰减（lost-in-the-middle）——
 * 塞到 60% 窗口时，中段指令的遵循率已经掉下来了，于是"没触发压缩也会失忆"。
 * 经验上把活跃区压到 ~16K 以内，小模型的指令保持度显著更好；超过 16K 的部分
 * 本来就留给系统提示 / 工具定义 / 一轮输出，并不浪费。
 *
 * 只对 < 64K 窗口生效：128K 以上的（云端强模型）按 60% 走，不做多余裁剪。
 */
export const SMALL_WINDOW_THRESHOLD = 65_536;
export const SMALL_WINDOW_ACTIVE_BUDGET = 16_384;

/** 当前活跃模型的注意力架构（缓存当前模型名判定结果，避免每次调预算都算）。 */
let currentAttentionArch: AttentionArch = "dense";
let currentArchModelName = "";

/**
 * 设置当前模型的注意力架构（由 agent.ts 在模型切换 / 会话开始时调用）。
 * 如果传入的名字和上次相同则不重复判定。
 */
export function setActiveModelArch(modelName: string): void {
  if (modelName === currentArchModelName) return;
  currentArchModelName = modelName;
  currentAttentionArch = classifyAttentionArch(modelName);
}

/** 获取当前模型的注意力架构。 */
export function getActiveModelArch(): AttentionArch {
  return currentAttentionArch;
}

export function effectiveActiveBudget(windowTokens: number, budgetRatio?: number): number {
  const ratio = budgetRatio ?? 0.6;
  const base = Math.max(256, Math.floor(windowTokens * ratio));
  // 稀疏注意力模型不做小窗口收紧：它们的有效注意力不会在长上下文中衰减
  if (currentAttentionArch === "sparse") return base;
  if (windowTokens <= SMALL_WINDOW_THRESHOLD) {
    return Math.max(256, Math.min(base, SMALL_WINDOW_ACTIVE_BUDGET));
  }
  return base;
}

/** 本地模型（llama.cpp / vLLM / SGLang 等本地引擎）的默认上下文窗口。
 * 32k：8k 时 Agent 系统提示+工具已 ~6226 token，pi-ai 的 maxTokens 钳制（window − prompt − 4096）
 * 会把输出压成 1；32k 是当前主流本地小模型（Qwen/Llama 等）的原生窗口，留出足够生成空间。 */
export const LOCAL_CONTEXT_WINDOW_DEFAULT = 32768;

/** 远端网关（Kilo / Auto 等 OpenAI 兼容服务）的默认上下文窗口。
 * 本地小模型默认 32k，但远端通常 128k 起；用本地默认会让 pi-ai 把输出上限钳成 1 token。
 * 256k 而非 128k：glm-5.3-flash 真实窗口 1M（服务端实测接受 223k prompt），配置 128k 时
 * pi-ai 的 `clampMaxTokensToContext`（window − prompt − 4096）会把输出钳成 1 → 空回合。 */
export const REMOTE_CONTEXT_WINDOW_DEFAULT = 262144;

/** 当前上下文窗口大小：
 * - 本地模式跟随 `SERVER_CTX_SIZE`（默认 32768，见 LOCAL_CONTEXT_WINDOW_DEFAULT），
 *   并按当前本地模型的原生上下文上限钳制（见 model-context-limit.ts）——
 *   手动值超过模型训练窗口时，服务端已被钳到同样的大小，Agent 这边必须同口径，
 *   否则 pi-ai 的 maxTokens 钳制会算出一个服务端装不下的输出预算；
 * - 远端模式用 `REMOTE_CTX_SIZE`（默认 262144），因为远端网关窗口远大于本地——
 *   用本地默认会让 pi-ai 的 maxTokens 钳制（减去 4096 安全保留 + 提示 token）把输出压成 1。
 * 非法值回落到各自模式的默认。
 *
 * 本地模式还要按引擎分流：Strata 的窗口由 STRATA_CTX_SIZE 决定（serve-config.json 的
 * --max-context 由它覆盖，见 runtimes/strata.ts 的 resolveConfigPath）。若这里仍读
 * SERVER_CTX_SIZE，前端在 Strata 面板调了上下文档位，压缩预算却按另一个键算 —— 用户
 * 看到的窗口和实际生效的窗口不一致，超窗自愈按错的窗口收紧，永远压不到点子上。 */
export function contextWindowTokens(): number {
  if (getSetting("SERVER_MODE") === "remote") {
    return Number(getSetting("REMOTE_CTX_SIZE")) || REMOTE_CONTEXT_WINDOW_DEFAULT;
  }
  if (getActiveInferenceEngine() === "strata") {
    return Number(getSetting("STRATA_CTX_SIZE")) || LOCAL_CONTEXT_WINDOW_DEFAULT;
  }
  const base = Number(getSetting("SERVER_CTX_SIZE")) || LOCAL_CONTEXT_WINDOW_DEFAULT;
  // 钳制目标与推理服务器加载的是同一个 LOCAL_MODEL_PATH（GGUF 文件 / HF 仓库目录），
  // 两边读到的原生上限一致；MLX 等 LOCAL_MODEL_PATH 为空的引擎探不到，原样放行。
  const clamped = clampContextWindow(base, detectModelContextLimit(getSetting("LOCAL_MODEL_PATH"))).value;
  // Inkling-2-Mini 提速档会在服务器命令行注入更小的 --ctx-size（按机器内存分档，
  // 见 runtimes/llama-inkling-speedup.ts 的 inklingFastCtxSize）。应用这边必须同口径，
  // 否则 pi-ai 的 maxTokens 钳制与压缩预算都按大窗口算，请求发出去被服务端 400 拒掉
  //（实测：记账 32768、实际 n_ctx=1024，11597 tokens 连续超窗 7 次后整轮报废）。
  const fastCtx = activeInklingFastCtx();
  return fastCtx !== null ? Math.min(clamped, fastCtx) : clamped;
}

/**
 * 当前是否命中 Inkling-2-Mini 提速档；命中则返回它注入的 --ctx-size（服务器实际
 * 生效窗口），未命中返回 null。记账（contextWindowTokens）与超窗校正共用这一个
 * 判定，参数拼装（runtimes/llama.ts 的 buildArgs）用的也是同一个纯函数，三处不分叉。
 */
export function activeInklingFastCtx(): number | null {
  return inklingFastCtxSize({
    modelPathOrRef: getSetting("LOCAL_MODEL_PATH"),
    enabled: (getSetting("LLAMA_INKLING_FAST_ENABLED") || "1") === "1",
    extra: getSetting("SERVER_EXTRA_ARGS") ?? "",
  });
}

/** 当前模式/引擎下承载窗口的设置键（自动校正写回用）。 */
export function contextWindowSettingKey():
  | "REMOTE_CTX_SIZE"
  | "SERVER_CTX_SIZE"
  | "STRATA_CTX_SIZE" {
  if (getSetting("SERVER_MODE") === "remote") return "REMOTE_CTX_SIZE";
  if (getActiveInferenceEngine() === "strata") return "STRATA_CTX_SIZE";
  return "SERVER_CTX_SIZE";
}

/**
 * 是否要把报错解析出的真实窗口写回设置。
 *
 * 只在「解析值可信且明显小于当前窗口」时校正 —— 避免网关偶尔返回偏大的数把窗口
 * 越改越大，也避免每次超窗都反复微调。差 5% 以内视为同一窗口，不折腾。
 * 返回 null 表示不校正；返回 { key, value } 表示应写回那个设置键。
 */
export function planWindowCorrection(
  parsedWindow: number | null,
  currentWindow: number,
): {
    key: "REMOTE_CTX_SIZE" | "SERVER_CTX_SIZE" | "STRATA_CTX_SIZE";
    value: number;
  } | null {
  if (!parsedWindow || !Number.isFinite(parsedWindow) || parsedWindow < 1024) return null;
  if (!Number.isFinite(currentWindow) || currentWindow <= 0) return null;
  // 只接受把窗口往下校正（网关给的比应用假设小 —— 这才是超窗的根源）。
  if (parsedWindow >= currentWindow * 0.95) return null;
  // 下限保护：不允许一次校正到小于 2048，避免误解析把窗口砍废。
  const value = Math.max(2048, Math.floor(parsedWindow));
  return { key: contextWindowSettingKey(), value };
}

/**
 * 算一次上下文占用。`systemPromptTokens` 由调用方传入（Agent 手里的系统提示
 * 与工作区有关，只有 agent.ts 拿得到），估算路径下会被算进去。
 */
export function contextUsage(
  conversationId: number,
  opts: { systemPromptTokens?: number; toolTokens?: number } = {},
): ContextUsage {
  // 回合进行中：优先返回请求前记录的实时装配结果（前端每 1.5s 轮询即可看到它在长）。
  const liveNow = liveContextUsage.get(conversationId);
  if (liveNow) {
    if (Date.now() - liveNow.at >= LIVE_CONTEXT_TTL_MS) {
      liveContextUsage.delete(conversationId);
    } else {
      return {
        windowTokens: liveNow.windowTokens,
        budgetTokens: liveNow.budgetTokens,
        usedTokens: liveNow.usedTokens,
        remainingTokens: liveNow.remainingTokens,
        percent: liveNow.percent,
        source: liveNow.source,
        windowSource: liveNow.windowSource,
      };
    }
  }
  const windowTokens = contextWindowTokens();
  const budgetTokens = contextBudgetTokens(windowTokens);
  const measured = lastPromptTokens.get(conversationId);
  let usedTokens: number;
  let source: ContextUsage["source"];
  if (measured && measured > 0) {
    usedTokens = measured;
    source = "usage";
  } else {
    const history = getHistory(conversationId).map((message) => ({
      role: message.role,
      content: message.content,
    }));
    const extra = (opts.systemPromptTokens ?? 0) + (opts.toolTokens ?? 0);
    usedTokens = estimateMessagesTokens(history) + extra;
    source = "estimate";
  }
  const percent = Math.min(100, Math.round((usedTokens / budgetTokens) * 100));
  const remote = getSetting("SERVER_MODE") === "remote";
  const windowKey = remote ? "REMOTE_CTX_SIZE" : "SERVER_CTX_SIZE";
  const windowSource: ContextUsage["windowSource"] = getSetting(windowKey).trim()
    ? "setting"
    : "default";
  return {
    windowTokens,
    budgetTokens,
    usedTokens,
    remainingTokens: Math.max(0, budgetTokens - usedTokens),
    percent,
    source,
    windowSource,
  };
}

/** 给模型看的一行状态（get_context_remaining 工具的结果）。 */
export function describeContextUsage(usage: ContextUsage): string {
  const lines = [
    `上下文窗口 ${usage.windowTokens} tokens；活跃上下文预算 ${usage.budgetTokens}（窗口小的时候会收紧，让小模型始终工作在低冗余区）。`,
    `当前已用约 ${usage.usedTokens} tokens（${usage.percent}%，来源：${
      usage.source === "usage" ? "上一轮实测" : "按消息估算"
    }），剩余约 ${usage.remainingTokens}。`,
  ];
  if (usage.percent >= 80) {
    lines.push(
      "已经接近压缩线：继续做大范围读取会被裁掉中间历史。" +
        "建议先用 todo_write 把进度记下来，把结论写进文件，再继续下一步。",
    );
  } else if (usage.percent >= 50) {
    lines.push("已经用掉一半以上：优先读必要的片段，避免整文件通读。");
  }
  // 窗口小于服务端真实值时会被服务端整轮拒绝（中文云网关常见「超出模型上下文」）。
  // 明确提示模型：这个窗口如果和网关给的不一致，会在超窗时自动校正，别反复重试同一批历史。
  lines.push(
    `窗口来源：${usage.windowSource === "setting" ? "显式设置值/自动校正值" : "模式默认值"}。若服务端以「超出上下文」拒绝，窗口会自动按报错校正，无需切换模型或新开会话。`,
  );
  return lines.join("\n");
}

/** 测试用：清空实测缓存。 */
export function resetContextUsageCache(): void {
  lastPromptTokens.clear();
  contextOverflowCount.clear();
  liveContextUsage.clear();
}
