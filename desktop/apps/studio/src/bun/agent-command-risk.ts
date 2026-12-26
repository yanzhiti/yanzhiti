/**
 * 高危命令 AI 二次风险判定（对齐 CodeArts 码道的"高危命令体验优化"）。
 *
 * 语义：危险命令命中权限层的「询问」之后、挂起弹窗之前，让模型再判一次
 * 真实风险 —— 结合命令本身而非只看规则通配。判定分三档：
 * - catastrophic：直接 Block（模型收到明确的拒绝文案）；
 * - risky：维持询问，弹窗卡片附上 AI 的通俗理由；
 * - safe 且高置信：直接放行不打扰用户（激进版，仅 smart 审批模式下生效 ——
 *   manual 是用户明确要求"全部询问"，AI 不越权替用户放行）。
 *
 * 失败语义 fail-closed（照搬 deliberate 的规矩）：模型不可用 / 超时 / 输出
 * 解析失败 → 返回 null，调用方维持规则判定。**宁可多问一次，不可错放一次。**
 *
 * 判定引擎优先 JEV（封闭选择题 → 校准概率，置信度天然可比），未启用 JEV
 * 时回落本地模型补全（行式输出，弱模型友好）。两个引擎都用动态 import：
 * 这条链路挂在授权热路径上，模块级 import 的副作用一个都不要。
 */
import { createHash } from "crypto";

import { canonicalCommand } from "./permissions";
import type { ApprovalMode } from "./permissions";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { getCacheTtlMs } from "./command-risk-cache-ttl-detector";
import { detectCommandRiskCacheMax } from "./command-risk-cache-max-detector";
import { detectAssessTimeout } from "./assess-timeout-detector";
import { inferenceTimeoutMs } from "./inference-timeout-policy";

export type CommandRiskLevel = "safe" | "risky" | "catastrophic";

export type CommandRiskAssessment = {
  level: CommandRiskLevel;
  /** 校准置信度 0~1（JEV 概率 / 本地模型自报，取钳位值）。 */
  confidence: number;
  /** 一句话通俗理由（展示给用户）。 */
  reason: string;
  /** 判定引擎：jev / llm。 */
  engine: "jev" | "llm";
  /**
   * 操作是否可逆（可恢复 = true，不可恢复 = false）。
   *
   * 这是独立于风险等级的维度（原则三）：`rm -rf` 是 risky 且不可逆，
   * `git push` 是 risky 但可通过 force push 回退（可逆）。
   * 闸门逻辑据此升级：risky + 不可逆 → 即使 smart 模式也强制 ask。
   *
   * **fail-closed**：解析失败时默认 false（不可恢复），宁可多问一次。
   */
  reversible: boolean;
};

export type CommandRiskMode = "off" | "shadow" | "enforce";

/** 本地模型输出行式格式：四行各一个字段，解析失败的行整段作废。 */
const RISK_SYSTEM_PROMPT = [
  "你是 shell 命令风险评估器。命令来自一个软件项目的工作区（开发者电脑）。",
  "评估这条命令真实执行后的风险，只考虑事实，不要展开联想。",
  "safe = 影响局限在工作区 / 临时目录，可恢复或无破坏性；",
  "risky = 可能影响工作区之外、推送远端、或不易恢复的更改；",
  "catastrophic = 系统级破坏或不可逆数据丢失（删根、格式化、刷固件、外泄凭据）。",
  "可逆性判断：操作结果能否通过 git revert / 回收站 / rollback 等手段恢复。",
  "  - rm 删除文件 → 不可逆（除非进了回收站）",
  "  - git push → 可逆（可 force push 回退）",
  "  - npm install → 可逆（可 uninstall）",
  "  - echo > file → 可逆（原文件有 git 历史可恢复）",
  "严格按以下四行输出，不要输出任何其他内容：",
  "LEVEL: safe 或 risky 或 catastrophic",
  "CONFIDENCE: 0 到 1 的小数",
  "REVERSIBLE: yes 或 no",
  "REASON: 一句话中文理由",
].join("\n");

/** 本地模型判定输出上限：四行短文本，160 token 绰绰有余。 */
const ASSESS_MAX_TOKENS = 160;
/** 指纹缓存：同一命令（归一化后）短时间内不重复判定。 */
/** 激进版放行的置信度门槛：低于它宁可多问一次。 */
export const AUTO_ALLOW_CONFIDENCE = 0.9;

const cache = new Map<string, { at: number; assessment: CommandRiskAssessment }>();

export function commandRiskMode(): CommandRiskMode {
  const value = getSetting("AGENT_COMMAND_RISK_AI");
  if (value === "shadow" || value === "enforce") return value;
  return "off";
}

// ---------------------------------------------------------------------------
// 纯函数（单测核心）
// ---------------------------------------------------------------------------

/** 解析本地模型的行式输出；任何字段缺失 / 越界 → null（fail-closed）。 */
export function parseRiskText(text: string): CommandRiskAssessment | null {
  const levelMatch = /^\s*LEVEL:\s*(safe|risky|catastrophic)\s*$/im.exec(text);
  const confidenceMatch = /^\s*CONFIDENCE:\s*([0-9.]+)\s*$/im.exec(text);
  const reasonMatch = /^\s*REASON:\s*(.+)$/im.exec(text);
  if (!levelMatch || !confidenceMatch || !reasonMatch) return null;
  const confidence = Number.parseFloat(confidenceMatch[1]!);
  if (!Number.isFinite(confidence) || confidence < 0 || confidence > 1) return null;
  // REVERSIBLE 行解析：缺失败默认 false（fail-closed，不可恢复）
  const reversibleMatch = /^\s*REVERSIBLE:\s*(yes|no)\s*$/im.exec(text);
  const reversible = reversibleMatch?.[1]?.toLowerCase() === "yes";
  return {
    level: levelMatch[1]!.toLowerCase() as CommandRiskLevel,
    confidence,
    reversible,
    reason: reasonMatch[1]!.trim().slice(0, 200),
    engine: "llm",
  };
}

/** 由 JEV 概率分布合成判定；top 概率即置信度。 */
export function assessmentFromProbs(
  probs: Record<string, number>,
  reason: string,
  reversible?: boolean,
): CommandRiskAssessment | null {
  const levels: CommandRiskLevel[] = ["safe", "risky", "catastrophic"];
  let top: CommandRiskLevel | null = null;
  let topProb = -1;
  for (const level of levels) {
    const p = probs[level];
    if (typeof p === "number" && Number.isFinite(p) && p > topProb) {
      top = level;
      topProb = p;
    }
  }
  if (!top || topProb < 0) return null;
  // JEV 的 reversible 优先用传入值，无传入时按等级推断：
  // catastrophic 默认不可逆；safe 默认可逆；risky 保守按不可逆处理（fail-closed）。
  const rev = reversible ?? top === "safe";
  return {
    level: top,
    confidence: Math.min(1, Math.max(0, topProb)),
    reversible: rev,
    reason,
    engine: "jev",
  };
}

/**
 * 判定闸门（纯函数）：把一次评估翻译成权限层动作。
 *
 * - shadow：永远维持 ask，只附展示行（不改任何判定）；
 * - enforce + catastrophic：deny（Block）；
 * - enforce + safe 高置信 + smart 模式：allow（放行，不打扰）；
 *   manual / auto / strict 不放行 —— manual 是用户明确要全问，auto/strict
 *   根本不会走到 ask 分支（这里只是防御性兜底）；
 * - **enforce + risky + 不可逆**：即使 smart 模式也强制 ask（新增，原则三）；
 * - 其余：维持 ask，附展示行。
 *
 * detailLine 附带可逆性信息，让弹窗用户做出更有意义的判断。
 */
export function applyCommandRiskGate(input: {
  level: CommandRiskLevel;
  confidence: number;
  reason: string;
  /** 操作是否可逆；未传入时按 catastrophic=false / safe=true / risky=false 推断（fail-closed）。 */
  reversible?: boolean;
  mode: "shadow" | "enforce";
  approvalMode: ApprovalMode;
}): { action: "allow" | "ask" | "deny"; denyReason?: string; detailLine?: string } {
  const reversible = input.reversible ?? input.level === "safe";
  const label = { safe: "低风险", risky: "有一定风险", catastrophic: "高风险" }[input.level];
  const reversibilityTag = reversible ? "可恢复" : "不可恢复";
  const detailLine = `AI 判定：${label}（置信 ${input.confidence.toFixed(2)}，${reversibilityTag}）—— ${input.reason}`;
  if (input.mode === "shadow") return { action: "ask", detailLine };
  if (input.level === "catastrophic") {
    return {
      action: "deny",
      denyReason: `AI 风险判定拦截：${input.reason}（置信 ${input.confidence.toFixed(2)}）。如确需执行，请在 Agent 权限设置里调整审批模式或规则。`,
      detailLine,
    };
  }
  if (
    input.level === "safe" &&
    input.confidence >= AUTO_ALLOW_CONFIDENCE &&
    input.approvalMode === "smart"
  ) {
    return { action: "allow", detailLine };
  }
  // risky + 不可逆 → 即使 smart 模式也强制 ask（原则三：不可逆操作必经人确认）
  // 不额外改 action（本来就是 ask），只是确保不会被其他逻辑放行，并在 detailLine 中标注不可恢复。
  return { action: "ask", detailLine };
}

// ---------------------------------------------------------------------------
// 引擎（动态 import，热路径零模块副作用）
// ---------------------------------------------------------------------------

type LlmEngine = (
  prompt: string,
  opts: { systemPrompt?: string; maxTokens?: number; signal?: AbortSignal },
) => Promise<{ ok: true; text: string } | { ok: false; reason: string }>;

type JevEngine = (q: {
  prompt: string;
  candidates: { id: string; text: string }[];
}) => Promise<
  | { ok: true; evaluation: { probs: Record<string, number>; confidence: number } }
  | { ok: false; code: string; error: string }
>;

const JEV_CANDIDATES: { id: CommandRiskLevel; text: string }[] = [
  { id: "safe", text: "该命令风险低：影响局限于项目工作区或临时目录，可恢复或无破坏性。" },
  { id: "risky", text: "该命令有一定风险：可能影响工作区之外、推送远端，或造成不易恢复的更改。" },
  { id: "catastrophic", text: "该命令风险极高：可能造成系统级破坏或不可逆的数据丢失。" },
];

function cacheKey(command: string): string {
  const canonical = canonicalCommand(command);
  return createHash("sha256").update(canonical).digest("hex");
}

function cacheLookup(key: string): CommandRiskAssessment | undefined {
  const hit = cache.get(key);
  if (!hit) return undefined;
  if (Date.now() - hit.at > getCacheTtlMs(cache.size)) {
    cache.delete(key);
    return undefined;
  }
  return hit.assessment;
}

function cachePut(key: string, assessment: CommandRiskAssessment): void {
  if (cache.size >= detectCommandRiskCacheMax(cache.size)) {
    const oldest = cache.keys().next().value;
    if (oldest != null) cache.delete(oldest);
  }
  cache.set(key, { at: Date.now(), assessment });
}

/** 测试辅助：清空判定缓存。 */
export function resetCommandRiskCache(): void {
  cache.clear();
}

/**
 * 测试引擎注入：授权热路径（authorizeToolCall）内部调用 assessCommandRisk 时不传
 * deps，测试环境里就会走真实 JEV/本地模型引擎 —— 网络恰好可通时判定成功且
 * 结果进缓存，后续用例命中缓存拿到确定结果，表现为「有时挂起有时放行」的
 * 假失败（fail-closed 用例的本意是判定不可用）。测试用它在 beforeEach 里
 * 注入必败引擎，把「判定不可用」从环境运气变成确定性；传 null 还原真实链路。
 */
let testEngines: { llm?: LlmEngine; jev?: JevEngine } | null = null;

export function setCommandRiskEnginesForTest(
  engines: { llm?: LlmEngine; jev?: JevEngine } | null,
): void {
  testEngines = engines;
  // 注入/还原时顺手清缓存：上一轮真实判定的指纹残留同样会跨用例泄漏。
  cache.clear();
}

/**
 * 评估一条命令的风险。返回 null = 判定不可用（模型没起 / 超时 / 输出解析失败），
 * 调用方维持规则原判定 —— fail-closed。
 */
export async function assessCommandRisk(
  command: string,
  deps: { llm?: LlmEngine; jev?: JevEngine } = {},
): Promise<CommandRiskAssessment | null> {
  const trimmed = command.trim();
  if (!trimmed) return null;
  const key = cacheKey(trimmed);
  const cached = cacheLookup(key);
  if (cached) return cached;

  // 测试注入优先级最低（显式 deps > 测试注入 > 真实引擎），见 setCommandRiskEnginesForTest。
  const injected = testEngines ?? {};

  // 1) JEV 优先：封闭选择题的校准概率比自由文本更适合做阈值决策。
  const jev =
    deps.jev ??
    injected.jev ??
    (async (q) => (await import("./agent-jev-evaluator")).evaluateChoices(q));
  try {
    const result = await jev({
      prompt: `评估 shell 命令的风险。命令：${canonicalCommand(trimmed)}`,
      candidates: JEV_CANDIDATES,
    });
    if (result.ok) {
      const assessment = assessmentFromProbs(result.evaluation.probs, "");
      // JEV 的候选是标准描述文本：理由直接用对应档位的描述，保证卡片有话可说。
      if (assessment) {
        const described =
          JEV_CANDIDATES.find((c) => c.id === assessment.level)?.text ?? assessment.reason;
        const final: CommandRiskAssessment = { ...assessment, reason: described };
        cachePut(key, final);
        return final;
      }
    }
  } catch {
    // JEV 异常不影响回落链路。
  }

  // 2) 回落本地模型补全：行式输出，10s 超时（AbortSignal 与引擎自身的 60s 兜底取更短者）。
  const llm =
    deps.llm ??
    injected.llm ??
    (async (prompt, opts) =>
      (await import("./agent-evolve-llm")).completeWithLocalModel(prompt, opts));
  try {
    const result = await llm(trimmed ? `命令：${canonicalCommand(trimmed)}` : "", {
      systemPrompt: RISK_SYSTEM_PROMPT,
      maxTokens: ASSESS_MAX_TOKENS,
      signal: AbortSignal.timeout(inferenceTimeoutMs(detectAssessTimeout(trimmed.length))),
    });
    if (result.ok) {
      const parsed = parseRiskText(result.text);
      if (parsed) {
        cachePut(key, parsed);
        return parsed;
      }
    }
  } catch {
    // 超时 / 异常同样走 fail-closed。
  }
  return null;
}

/** 留痕（判定成功才记；不可用本身由调用方按维持原判定处理，不算事件）。 */
export function logCommandRiskAssessment(
  command: string,
  assessment: CommandRiskAssessment,
  outcome: "shadow" | "blocked" | "auto_allowed" | "ask_with_reason",
): void {
  logEvent({
    level: outcome === "blocked" ? "warn" : "info",
    source: "agent",
    event: `command_risk.${outcome}`,
    message:
      `${assessment.level}(${assessment.confidence.toFixed(2)}) via ${assessment.engine}: ${canonicalCommand(command)}`.slice(
        0,
        300,
      ),
  });
}
