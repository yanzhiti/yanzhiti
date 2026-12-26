/**
 * 强模型检测器：判断当前是否使用强模型，用于自动开关脚手架。
 *
 * 操作性定义（"强模型无伤害"）：
 * - 同一 bench 先跑强模型基线（不开脚手架），再跑强模型 + 开脚手架
 * - 聚合分降幅 ≤1 题（15 题中完成数差异 ≤1）= 无伤害
 * - 开关按模型档位自动切换：弱模型自动开脚手架，强模型自动关
 *
 * 检测规则：
 * - SERVER_MODE === "remote" → 强模型（云端 API）
 * - SERVER_MODE === "local" → 看模型参数量：> 30B → 强模型，≤ 30B → 弱模型
 * - 不确定 → 弱模型（保守：开脚手架）
 */
import { getSetting } from "./db/settings";
import { getChatModelLabel } from "./chat-model";
import { logEvent } from "./app-log";
import {
  PENDING_STRONG_MODEL_LABEL_WHITELIST,
  PENDING_WEAK_CLOUD_MODEL_PATTERNS,
} from "./agent-scaffold-params";

/** 模型档位。 */
export type ModelTier = "weak" | "strong" | "unknown";

// E13: 模型 label 白名单充底——参数量启发式对不含数字的名称会误判。
// 白名单先于参数量检查。
const STRONG_MODEL_LABEL_WHITELIST = PENDING_STRONG_MODEL_LABEL_WHITELIST;
const WEAK_CLOUD_MODEL_PATTERNS = PENDING_WEAK_CLOUD_MODEL_PATTERNS;

/**
 * 从模型名里解析参数量（纯通用规则，不维护任何模型名清单）。
 *
 * - `8x7b` / `8x22b`：MoE 总参数（乘以专家数）；
 * - `a3b` / `a22b`：激活参数，先剥掉，避免 `qwen4-35b-a3b` 被当成 3B；
 * - `7b` / `0.5b` / `235b`：单值参数。
 * 解析不到返回 null（交给调用方走保守默认）。
 */
export function parseParamBillion(label: string): number | null {
  const lower = label.toLowerCase();
  // MoE 激活参数标记 a3b / a22b：并入参数量前先移除。
  const stripped = lower.replace(/a\d+(?:\.\d+)?b/g, "");
  const moe = stripped.match(/(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*b(?![a-z0-9])/);
  if (moe) return Number.parseFloat(moe[1]!) * Number.parseFloat(moe[2]!);
  const single = stripped.match(/(\d+(?:\.\d+)?)\s*b(?![a-z0-9])/);
  if (single) return Number.parseFloat(single[1]!);
  return null;
}

/** 超过这个参数量（十亿）视为强模型；否则弱模型。 */
export const STRONG_PARAM_THRESHOLD_B = 30;

/**
 * 从本地模型名推断参数量档位（纯函数，便于单测）。
 *
 * 不再维护「7b/8b/13b/70b…」白名单——模型名千变万化，白名单永远列不全。
 * 统一按名字里的参数标记判断；没有参数标记返回 unknown，由 detectModelTier 保守处理。
 */
export function inferParamTierFromLabel(label: string): ModelTier {
  const params = parseParamBillion(label);
  if (params === null) return "unknown";
  return params > STRONG_PARAM_THRESHOLD_B ? "strong" : "weak";
}

/**
 * 检测当前模型档位。
 *
 * 规则：
 * 1. SERVER_MODE === "remote" → 先看模型名里的**体积词**（flash/mini/haiku/lite/small/nano）
 *    判弱，否则按强模型处理（云端 API 通常是 GPT-4o/Claude 级别）。
 * 2. SERVER_MODE === "local" → 用通用参数解析（`parseParamBillion`）判断：
 *    - 解析到参数量：> 30B → strong，否则 weak；
 *    - 解析不到（名字里没有参数）→ unknown，最终按弱模型保守处理。
 * 不维护任何具体模型名/架构名清单——名字千变万化，名单永远列不全。
 */
export function detectModelTier(): ModelTier {
  try {
    const serverMode = getSetting("SERVER_MODE");
    const modelLabel = getChatModelLabel() ?? "";
    const lower = modelLabel.toLowerCase();

    if (serverMode === "remote") {
      for (const p of WEAK_CLOUD_MODEL_PATTERNS) {
        if (lower.includes(p)) return "weak";
      }
      return "strong";
    }

    // E13: 白名单充底——先检查白名单，再检查参数量。
    for (const prefix of STRONG_MODEL_LABEL_WHITELIST) {
      if (lower.includes(prefix.toLowerCase())) return "strong";
    }

    // 参数量启发式（阶段 1：走纯函数，内含 a3b/3b 误匹配修复）。
    const inferred = inferParamTierFromLabel(lower);
    if (inferred !== "unknown") return inferred;

    // 无法判断 → 保守判为弱模型
    return "weak";
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.model_tier.detect_error",
      message: `detectModelTier 异常，保守判为弱模型：${e instanceof Error ? e.message : String(e)}`,
    });
    return "weak";
  }
}

/**

 * 解析 "auto" 模式为有效模式。
 *
 * - raw === "auto" → 弱模型返回 weakMode，强模型返回 "off"
 * - raw !== "auto" → 原样返回（由调用方自行校验）
 *
 * 各模块的 mode() 函数用这个把 "auto" 展开为实际行为，
 * 避免在每个模块里重复写 detectModelTier 逻辑。
 */
export function resolveAutoMode(raw: string, weakMode: string): string {
  if (raw === "auto") {
    return detectModelTier() === "strong" ? "off" : weakMode;
  }
  return raw;
}

/**
 * 获取当前模型档位 + 所有脚手架的推荐开关状态。
 * 用于 UI 展示和 bench runner 配置。
 */
export function scaffoldAutoConfig(): {
  tier: ModelTier;
  scaffolds: Record<string, "auto-on" | "auto-off">;
} {
  const tier = detectModelTier();
  const scaffoldKeys = [
    "AGENT_DOOM_LOOP_MODE",
    "AGENT_VERIFY_GATE_MODE",
    "AGENT_GOAL_ANCHOR_MODE",
    "AGENT_BM25_CONTEXT_MODE",
    "AGENT_TOOL_DESC_MODE",
    "AGENT_PROMPT_TRIM_MODE",
  ];

  const scaffolds: Record<string, "auto-on" | "auto-off"> = {};
  for (const key of scaffoldKeys) {
    scaffolds[key] = tier === "strong" ? "auto-off" : "auto-on";
  }

  return { tier, scaffolds };
}
