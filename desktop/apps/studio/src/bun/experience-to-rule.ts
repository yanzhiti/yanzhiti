import { eq } from "drizzle-orm";
import { deviceDb } from "./db";
import { orgRules, type OrgRuleRow } from "./db/device-schema";
import { logEvent } from "./app-log";

export interface PrecipitateRuleRequest {
  ruleId: string;
  precipitatedFrom: string;
  correction: string;
  applicableScenario: string;
  orgId: string;
  departmentId?: string;
  dimension?: string;
  pattern?: string;
  action?: string;
}

export interface PrecipitateRuleResult {
  ok: boolean;
  error?: string;
}

export function precipitateRule(req: PrecipitateRuleRequest): PrecipitateRuleResult {
  try {
    deviceDb
      .insert(orgRules)
      .values({
        ruleId: req.ruleId,
        orgId: req.orgId,
        departmentId: req.departmentId ?? "",
        dimension: req.dimension ?? `scenario:${req.applicableScenario}`,
        pattern: req.pattern ?? req.correction,
        action: req.action ?? "apply",
      })
      .onConflictDoUpdate({
        target: orgRules.ruleId,
        set: {
          dimension: req.dimension ?? `scenario:${req.applicableScenario}`,
          pattern: req.pattern ?? req.correction,
          action: req.action ?? "apply",
        },
      })
      .run();
    return { ok: true };
  } catch (e) {
    logEvent({
      level: "error",
      source: "agent",
      event: "precipitate_rule_failed",
      message: `经验沉淀规则失败：${e instanceof Error ? e.message : String(e)}`,
      detail: { error: String(e) },
    });
    return { ok: false, error: String(e) };
  }
}

export interface QueryApplicableRulesRequest {
  scenario: string;
  orgId: string;
  departmentId?: string;
  limit?: number;
}

export interface ApplicableRule extends OrgRuleRow {
  matchScore: number;
}

export function queryApplicableRules(req: QueryApplicableRulesRequest): ApplicableRule[] {
  const limit = Math.min(req.limit ?? 10, 50);
  const rows = deviceDb.select().from(orgRules).where(eq(orgRules.orgId, req.orgId)).all();

  return rows
    .filter(
      (r) => !req.departmentId || r.departmentId === "" || r.departmentId === req.departmentId,
    )
    .map((r) => {
      const scenarioMatch = r.dimension.includes(req.scenario) || r.pattern.includes(req.scenario);
      const matchScore = scenarioMatch ? 1 : 0.1;
      return { ...r, matchScore };
    })
    .sort((a, b) => b.matchScore - a.matchScore)
    .slice(0, limit);
}
