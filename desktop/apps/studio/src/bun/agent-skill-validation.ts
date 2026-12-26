/**
 * 技能验证集评估（对齐 WikiSkill 论文的"把关人"角色）。
 *
 * 做什么：采纳一条候选技能前，在验证集上跑前后两版对比，分数掉了就回滚。
 * 验证集 = 同 intent 的历史成功轨迹（agent_trajectories 里 ok=1 的步骤序列）。
 * 评估指标 = 步骤覆盖率（新技能 body 里出现的步骤 ∩ 验证轨迹步骤 / 验证轨迹步骤总数）。
 *
 * 为什么用步骤覆盖率而不是真跑模型：
 * 1. 真跑模型要占本地推理服务 ~10 分钟（AGENT_EVOLVE_BENCH_ENABLED 已有那条路），
 *    这里是更轻的代理分数，纯函数，秒级返回；
 * 2. 步骤覆盖率直接反映"新技能是否还能指导完成同类任务"——
 *    如果新 body 把关键步骤删了，覆盖率掉，就该回滚；
 * 3. 与 skills/evolution.ts 的 effectivenessOf 同口径：用历史数据当 ground truth。
 *
 * 对齐 WikiSkill 论文：把关人拿改动去验证集上跑，分数涨了就留，掉了就回滚到上一版。
 */
import { and, desc, eq } from "drizzle-orm";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { db } from "./db";
import { agentTrajectories } from "./db/schema";
import { centralSkillDir } from "./skills/central-repo";
import { logEvent } from "./app-log";

/** 验证集大小上限（最新的 N 条成功轨迹，太老的不代表当前任务形态）。 */
const VALIDATION_SET_LIMIT = 20;

/** 分数掉多少才算"明显退步"（容忍噪声，避免微调被误杀）。 */
const REGRESSION_MARGIN = 0.05;

export interface SkillValidationResult {
  /** 0..1，步骤覆盖率。 */
  score: number;
  /** 验证集大小（轨迹条数）。 */
  setSize: number;
  /** 验证集里的步骤总数（去重）。 */
  totalSteps: number;
  /** body 覆盖到的步骤数。 */
  coveredSteps: number;
}

/**
 * 评估一段技能 body 在同 intent 成功轨迹上的步骤覆盖率。
 *
 * 纯函数（除读 DB 拉验证集外），秒级返回，不调模型。
 * body 为空或验证集为空时返回 score=0（不阻断，但也不背书）。
 */
export function evaluateSkillBody(intent: string, body: string): SkillValidationResult {
  const validationSteps = collectValidationSteps(intent);
  if (validationSteps.length === 0 || !body) {
    return { score: 0, setSize: 0, totalSteps: 0, coveredSteps: 0 };
  }
  const bodyLower = body.toLowerCase();
  let covered = 0;
  for (const step of validationSteps) {
    if (bodyLower.includes(step.toLowerCase())) covered += 1;
  }
  return {
    score: covered / validationSteps.length,
    setSize: countSuccessTraces(intent),
    totalSteps: validationSteps.length,
    coveredSteps: covered,
  };
}

/**
 * 把关人：对比新旧 body 在验证集上的分数。
 *
 * @returns `accept=true` 表示新版本没退步（或没验证集可对比），可采纳；
 *          `accept=false` 表示明显退步，应回滚。
 */
export function gateSkillChange(
  intent: string,
  oldBody: string,
  newBody: string,
): { accept: boolean; oldScore: number; newScore: number; reason?: string } {
  const oldR = evaluateSkillBody(intent, oldBody);
  const newR = evaluateSkillBody(intent, newBody);

  // 验证集为空：没 ground truth，不阻断（与现有 adoptSkill 行为一致）。
  if (oldR.totalSteps === 0 && newR.totalSteps === 0) {
    return { accept: true, oldScore: 0, newScore: 0 };
  }

  // 首次采纳（oldBody 为空）：只要有验证集且新 body 覆盖到一些步骤就放行。
  if (!oldBody) {
    if (newR.totalSteps > 0 && newR.coveredSteps === 0) {
      return {
        accept: false,
        oldScore: 0,
        newScore: newR.score,
        reason: `新技能 body 未覆盖验证集任何步骤（验证集 ${newR.totalSteps} 步，覆盖 0）`,
      };
    }
    return { accept: true, oldScore: 0, newScore: newR.score };
  }

  // 对比：新分数 < 旧分数 - margin → 退步，拒绝
  if (newR.score < oldR.score - REGRESSION_MARGIN) {
    return {
      accept: false,
      oldScore: oldR.score,
      newScore: newR.score,
      reason: `验证集分数退步：${oldR.score.toFixed(2)} → ${newR.score.toFixed(2)}（margin=${REGRESSION_MARGIN}，覆盖步骤 ${oldR.coveredSteps} → ${newR.coveredSteps}）`,
    };
  }
  return { accept: true, oldScore: oldR.score, newScore: newR.score };
}

/** 读当前 SKILL.md 的正文（不含 frontmatter），用于对比。 */
export function readCurrentSkillBody(skillId: string): string {
  try {
    const dir = centralSkillDir(skillId);
    if (!dir) return "";
    const file = join(dir, "SKILL.md");
    if (!existsSync(file)) return "";
    const raw = readFileSync(file, "utf8");
    // 去掉 frontmatter
    const m = raw.match(/^---\n[\s\S]*?\n---\n([\s\S]*)$/);
    return m ? m[1]!.trim() : raw.trim();
  } catch {
    return "";
  }
}

// ── 内部 ──────────────────────────────────────────────────────

/** 收集同 intent 的成功轨迹里出现过的步骤（去重，作为验证集 ground truth）。 */
function collectValidationSteps(intent: string): string[] {
  try {
    const rows = db
      .select({ steps: agentTrajectories.steps })
      .from(agentTrajectories)
      .where(and(eq(agentTrajectories.intent, intent), eq(agentTrajectories.ok, 1)))
      .orderBy(desc(agentTrajectories.createdAt))
      .limit(VALIDATION_SET_LIMIT)
      .all();
    const set = new Set<string>();
    for (const row of rows) {
      if (!row.steps) continue;
      try {
        const parsed = JSON.parse(row.steps);
        if (!Array.isArray(parsed)) continue;
        for (const step of parsed) {
          if (typeof step === "string" && step.trim()) set.add(step.trim());
        }
      } catch {
        // skip malformed
      }
    }
    return [...set];
  } catch {
    return [];
  }
}

function countSuccessTraces(intent: string): number {
  try {
    const rows = db
      .select({ id: agentTrajectories.id })
      .from(agentTrajectories)
      .where(and(eq(agentTrajectories.intent, intent), eq(agentTrajectories.ok, 1)))
      .limit(VALIDATION_SET_LIMIT)
      .all();
    return rows.length;
  } catch {
    return 0;
  }
}

/** 把 gateSkillChange 的拒绝记到日志（adoptSkill 调用）。 */
export function logSkillGateRejection(
  skillId: string,
  intent: string,
  gate: { oldScore: number; newScore: number; reason?: string },
): void {
  logEvent({
    level: "warn",
    source: "agent",
    event: "agent.evolve.skill_rejected_by_gate",
    message: `技能 ${skillId} 被把关人拒绝：${gate.reason ?? "验证集分数退步"}`,
    detail: { skillId, intent, oldScore: gate.oldScore, newScore: gate.newScore },
  });
}
