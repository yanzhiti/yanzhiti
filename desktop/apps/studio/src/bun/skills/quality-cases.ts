/**
 * 质量回归用例管理（Palantir 启示 13 + 14：Bench-making + Learning Efficiency）。
 *
 * 闭环：
 *   skillUsage(failure) → convertSkillFailureToCase → qualityCases(待标注)
 *   → annotateQualityCase(填 expected) → qualityCases(已标注)
 *   → benchmark quality 模式跑回归 → 更新 lastResult
 *
 * 这条链路把"技能失败了"变成"可复现的回归测试"，让每一次修复都能被验证，
 * 而不是改完就忘、下次再踩同一个坑。
 */
import { and, desc, eq } from "drizzle-orm";

import { db } from "../db";
import { qualityCases, skillUsage } from "../db/schema";
import { logEvent } from "../app-log";
import { audit } from "./audit";

export type QualityCaseSource = "skill_failure" | "manual" | "from_session";

export type QualityCase = typeof qualityCases.$inferSelect;

// ---------------------------------------------------------------------------
// 创建
// ---------------------------------------------------------------------------

export type CreateCaseResult = { ok: true; id: number } | { ok: false; reason: string };

/**
 * 手动创建一个质量回归用例。
 *
 * expected 可为空（创建为"待标注"），后续用 annotateQualityCase 补上。
 * 这是给"从会话里看到一个问题，想把它固化成回归测试"的路径用的。
 */
export function createQualityCase(input: {
  input: string;
  expected?: string;
  note?: string;
  source?: QualityCaseSource;
  skillId?: string;
}): CreateCaseResult {
  const prompt = input.input?.trim();
  if (!prompt) return { ok: false, reason: "input 不能为空" };
  const expected = input.expected?.trim() ?? "";
  const annotated = expected.length > 0;
  try {
    const row = db
      .insert(qualityCases)
      .values({
        source: input.source ?? "manual",
        skillId: input.skillId ?? null,
        input: prompt,
        expected: expected || null,
        note: input.note?.slice(0, 500) ?? null,
        annotated,
      })
      .returning({ id: qualityCases.id })
      .get();
    if (!row) return { ok: false, reason: "插入失败" };
    audit(
      "quality_case_create",
      `#${row.id}（source=${input.source ?? "manual"}${annotated ? "，已标注" : "，待标注"}）`,
    );
    return { ok: true, id: row.id };
  } catch (e) {
    return { ok: false, reason: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 从 skillUsage 的一条 failure 记录转化成质量回归用例（P1b 闭环入口）。
 *
 * skillUsage 的 note 存了失败原因短说明，作为 input；
 * expected 留空（待标注）—— 自动转化只负责"把失败结构化"，期望输出需要人判断。
 * 同一条 skillUsage 不重复转化（skillUsageId 去重）。
 */
export function convertSkillFailureToCase(skillUsageId: number): CreateCaseResult {
  try {
    const usage = db.select().from(skillUsage).where(eq(skillUsage.id, skillUsageId)).get();
    if (!usage) return { ok: false, reason: `skillUsage #${skillUsageId} 不存在` };
    if (usage.outcome !== "failure")
      return {
        ok: false,
        reason: `skillUsage #${skillUsageId} 不是 failure 记录（outcome=${usage.outcome}）`,
      };

    // 去重：同一条 skillUsage 不重复转
    const existing = db
      .select({ id: qualityCases.id })
      .from(qualityCases)
      .where(eq(qualityCases.skillUsageId, skillUsageId))
      .get();
    if (existing) return { ok: true, id: existing.id };

    const input = usage.note?.trim() || `技能 ${usage.skillId} 失败（无 note）`;
    const row = db
      .insert(qualityCases)
      .values({
        source: "skill_failure",
        skillId: usage.skillId,
        skillUsageId,
        input,
        expected: null,
        note: `从 skillUsage #${skillUsageId} 转化`,
        annotated: false,
      })
      .returning({ id: qualityCases.id })
      .get();
    if (!row) return { ok: false, reason: "插入失败" };
    audit(
      "quality_case_from_failure",
      `#${row.id} ← skillUsage #${skillUsageId}（技能 ${usage.skillId}）`,
    );
    logEvent({
      level: "info",
      source: "agent",
      event: "agent.quality_case.from_failure",
      message: `技能 ${usage.skillId} 的失败记录 #${skillUsageId} 转化为质量用例 #${row.id}`,
    });
    return { ok: true, id: row.id };
  } catch (e) {
    return { ok: false, reason: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 批量把某技能的所有 failure 记录转化成待标注用例。
 *
 * 给"这个技能最近老出问题，把它们全转成回归测试"的路径用。
 * 返回转化数量（已存在的跳过）。
 */
export function convertAllSkillFailures(skillId: string): { converted: number; skipped: number } {
  try {
    const failures = db
      .select({ id: skillUsage.id })
      .from(skillUsage)
      .where(and(eq(skillUsage.skillId, skillId), eq(skillUsage.outcome, "failure")))
      .all();
    let converted = 0;
    let skipped = 0;
    for (const f of failures) {
      const existing = db
        .select({ id: qualityCases.id })
        .from(qualityCases)
        .where(eq(qualityCases.skillUsageId, f.id))
        .get();
      if (existing) {
        skipped++;
        continue;
      }
      const r = convertSkillFailureToCase(f.id);
      if (r.ok) converted++;
      else skipped++;
    }
    return { converted, skipped };
  } catch {
    return { converted: 0, skipped: 0 };
  }
}

// ---------------------------------------------------------------------------
// 标注
// ---------------------------------------------------------------------------

/**
 * 给待标注用例填上期望输出，让它可以被 quality benchmark 跑。
 *
 * 这是闭环里"人"的环节：自动转化只把失败结构化，期望输出需要人判断。
 */
export function annotateQualityCase(
  id: number,
  expected: string,
): { ok: boolean; reason?: string } {
  const exp = expected?.trim();
  if (!exp) return { ok: false, reason: "expected 不能为空" };
  try {
    const row = db
      .update(qualityCases)
      .set({ expected: exp, annotated: true })
      .where(eq(qualityCases.id, id))
      .returning({ id: qualityCases.id })
      .get();
    if (!row) return { ok: false, reason: `用例 #${id} 不存在` };
    audit("quality_case_annotate", `#${id}`);
    return { ok: true };
  } catch (e) {
    return { ok: false, reason: e instanceof Error ? e.message : String(e) };
  }
}

// ---------------------------------------------------------------------------
// 查询
// ---------------------------------------------------------------------------

/** 全部用例（按创建时间倒序）。 */
export function listQualityCases(): QualityCase[] {
  try {
    return db.select().from(qualityCases).orderBy(desc(qualityCases.createdAt)).all();
  } catch {
    return [];
  }
}

/** 待标注用例（expected 为空）。 */
export function listPendingCases(): QualityCase[] {
  try {
    return db
      .select()
      .from(qualityCases)
      .where(eq(qualityCases.annotated, false))
      .orderBy(desc(qualityCases.createdAt))
      .all();
  } catch {
    return [];
  }
}

/**
 * 已标注用例（给 benchmark quality 模式用）。
 *
 * 只有 annotated=true 且 expected 非空的才返回 —— 这些才是能跑回归的。
 */
export function listAnnotatedCases(): QualityCase[] {
  try {
    return db
      .select()
      .from(qualityCases)
      .where(eq(qualityCases.annotated, true))
      .orderBy(desc(qualityCases.createdAt))
      .all();
  } catch {
    return [];
  }
}

// ---------------------------------------------------------------------------
// 更新回归结果
// ---------------------------------------------------------------------------

/**
 * 回归跑完后更新用例的 lastResult（给 benchmark quality 模式调用）。
 */
export function updateCaseResult(
  id: number,
  result: "pass" | "fail" | "skip",
  runId?: number,
): void {
  try {
    db.update(qualityCases)
      .set({ lastResult: result, lastRunId: runId ?? null })
      .where(eq(qualityCases.id, id))
      .run();
  } catch {
    // 更新失败不影响 benchmark 流程
  }
}

// ---------------------------------------------------------------------------
// 删除
// ---------------------------------------------------------------------------

export function deleteQualityCase(id: number): { ok: boolean } {
  try {
    db.delete(qualityCases).where(eq(qualityCases.id, id)).run();
    return { ok: true };
  } catch {
    return { ok: false };
  }
}
