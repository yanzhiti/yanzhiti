/**
 * G-C: 兼容性检查（对齐 RSI-Anything 的兼容性检查）。
 *
 * 做什么：扩展 `gateSkillChange` 的门禁，在采纳新技能前检查跨组件兼容性：
 * 1. 路由键仍匹配：新技能的 intent 与路由器期望的一致
 * 2. 验证器仍适用：新技能的步骤格式能被现有验证器处理
 * 3. 与兄弟技能无冲突：同维度的技能间没有矛盾（用 conflict-factor-detector）
 *
 * 不兼容 → rejectStrategy（拒绝采纳）。
 *
 * 对齐 RSI-Anything：策略/世界模型互相污染 → 兼容性检查，不兼容即拒。
 * 对齐文档 G-C：扩展 gateSkillChange 或新增 checkSkillCompatibility。
 *
 * 设计原则：
 * 1. **纯函数**（除读 DB 外），秒级返回，不调模型
 * 2. **no_raise**：检查失败不阻断采纳（降级为"兼容"，让行为门禁继续卡）
 * 3. **与 C1/C3 互补**：C1 查语义正确性，G-C 查跨组件兼容性
 */
import { eq } from "drizzle-orm";

import { db } from "./db";
import { agentMinedSkills } from "./db/schema";
import { logEvent } from "./app-log";
import { normalizeIntent } from "./agent-skill-mining";

// ── 类型定义 ──────────────────────────────────────────────────────

/** 兼容性检查结果。 */
export interface CompatibilityResult {
  /** 是否兼容。 */
  compatible: boolean;
  /** 不兼容的原因（compatible=false 时有值）。 */
  reason?: string;
  /** 检查的维度列表。 */
  checks: Array<{ name: string; passed: boolean; detail: string }>;
}

// ── 核心函数 ──────────────────────────────────────────────────────

/**
 * G-C: 检查新技能与现有系统的兼容性。
 *
 * 三个维度检查：
 * 1. **路由键匹配**：新技能的 intent 能被 INTENT_PATTERNS 匹配（否则路由器找不到它）
 * 2. **验证器适用**：新技能的步骤格式能被 verifyByExecution 处理（有可执行内容或纯 NL）
 * 3. **兄弟技能无冲突**：同维度已有技能的步骤不与新技能矛盾
 *
 * 对齐 RSI-Anything：不兼容即拒。
 */
export function checkSkillCompatibility(input: {
  skillId: string;
  intent: string;
  steps: string[];
}): CompatibilityResult {
  const checks: Array<{ name: string; passed: boolean; detail: string }> = [];

  // Check 1: 路由键匹配 —— normalizeIntent 能稳定归类（不是 intent_xxx 哈希退化键）
  const normalizedIntent = normalizeIntent(input.intent);
  const intentMatched = !normalizedIntent.startsWith("intent_");
  checks.push({
    name: "route_key",
    passed: intentMatched || input.intent.startsWith("intent_"),
    detail: intentMatched
      ? `intent 可被路由模式匹配（归一化为 "${normalizedIntent}"）`
      : input.intent.startsWith("intent_")
        ? "intent 为哈希退化键（路由器通过累积集兜底）"
        : "intent 不匹配任何路由模式",
  });

  // Check 2: 验证器适用（步骤格式检查）
  const hasExecutableContent = input.steps.some((s) => /```(?:bash|sh)?\n/.test(s));
  const hasNaturalLanguage = input.steps.some((s) => s.trim().length > 0);
  checks.push({
    name: "validator_applicable",
    passed: hasNaturalLanguage,
    detail: hasExecutableContent
      ? "步骤含可执行命令（verifyByExecution 可处理）"
      : hasNaturalLanguage
        ? "步骤为自然语言（verifySkill LLM-as-Judge 可处理）"
        : "步骤为空（无法验证）",
  });

  // Check 3: 兄弟技能无冲突
  let siblingConflict = false;
  let conflictDetail = "无兄弟技能冲突";
  try {
    const siblings = db
      .select()
      .from(agentMinedSkills)
      .where(eq(agentMinedSkills.intent, input.intent))
      .all()
      .filter((s) => s.skillId !== input.skillId && s.adopted === 1);

    if (siblings.length > 0) {
      // 检查步骤是否直接矛盾（一方说"先做 X"另一方说"避免先做 X"）
      for (const sibling of siblings) {
        const siblingAnti = (() => {
          try {
            const parsed = JSON.parse(sibling.antiPatterns ?? "[]");
            return Array.isArray(parsed) ? parsed.map(String) : [];
          } catch {
            return [];
          }
        })();

        // 检查新技能步骤是否与兄弟技能的反模式直接矛盾
        for (const step of input.steps) {
          for (const anti of siblingAnti) {
            // 反模式格式："避免首先执行：XXX" 或 "避免重复执行：XXX"
            const antiAction = anti.replace(/避免.*执行[：:]/, "").trim();
            if (antiAction && step.includes(antiAction)) {
              siblingConflict = true;
              conflictDetail = `与兄弟技能 ${sibling.skillId} 的反模式矛盾：新技能步骤包含"${antiAction}"，但 ${sibling.skillId} 标记为"避免执行"`;
              break;
            }
          }
          if (siblingConflict) break;
        }
        if (siblingConflict) break;
      }
    }
  } catch {
    // 检查失败不阻断（降级为兼容）
    conflictDetail = "兄弟技能检查失败，降级为兼容";
  }

  checks.push({
    name: "sibling_compatibility",
    passed: !siblingConflict,
    detail: conflictDetail,
  });

  const compatible = checks.every((c) => c.passed);
  const reason = compatible
    ? undefined
    : checks
        .filter((c) => !c.passed)
        .map((c) => `${c.name}: ${c.detail}`)
        .join("; ");

  if (!compatible) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.skill.compatibility_failed",
      message: `技能 ${input.skillId} 兼容性检查未通过：${reason}`,
      detail: { skillId: input.skillId, checks },
    });
  }

  return { compatible, reason, checks };
}
