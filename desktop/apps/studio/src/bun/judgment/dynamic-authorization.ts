import { noul, type NoulResult } from "./judgment-kernel";

export type RiskLevel = "high" | "medium" | "low";

export interface AuthorizeByRiskRequest {
  action: string;
  riskLevel: RiskLevel;
  question: string;
  state?: string;
  policyDenies?: boolean;
  conversationId?: number;
}

export interface AuthorizeByRiskResult {
  decision: "allow" | "review" | "deny";
  riskLevel: RiskLevel;
  judgeResult: NoulResult;
  reason: string;
}

const CONFIDENCE_THRESHOLDS: Record<RiskLevel, number> = {
  high: 0.95,
  medium: 0.7,
  low: 0.5,
};

export async function authorizeByRisk(req: AuthorizeByRiskRequest): Promise<AuthorizeByRiskResult> {
  if (req.policyDenies) {
    return {
      decision: "deny",
      riskLevel: req.riskLevel,
      judgeResult: {
        probability: 0,
        confidence: 1,
        judgeVersion: "policy",
        latencyMs: 0,
        fallback: false,
        backend: "policy",
      },
      reason: "硬约束 policy.denies 命中，Judge 不覆盖硬约束",
    };
  }

  const judgeResult = await noul({
    question: req.question,
    state: req.state,
    point: `auth_risk_${req.riskLevel}`,
    policy: "ENFORCE",
    conversationId: req.conversationId,
  });

  if (req.riskLevel === "high") {
    if (judgeResult.confidence < CONFIDENCE_THRESHOLDS.high) {
      return {
        decision: "review",
        riskLevel: req.riskLevel,
        judgeResult,
        reason: `高风险动作 confidence ${judgeResult.confidence} < 阈值 ${CONFIDENCE_THRESHOLDS.high}，需 HITL 批准`,
      };
    }
    return {
      decision: "review",
      riskLevel: req.riskLevel,
      judgeResult,
      reason: "高风险动作必须 HITL 批准",
    };
  }

  if (req.riskLevel === "medium") {
    if (judgeResult.probability > 0.7 && judgeResult.confidence >= CONFIDENCE_THRESHOLDS.medium) {
      return {
        decision: "allow",
        riskLevel: req.riskLevel,
        judgeResult,
        reason: "中风险动作 Judge 判安全且 confidence 足阈值，自主执行留审计",
      };
    }
    return {
      decision: "review",
      riskLevel: req.riskLevel,
      judgeResult,
      reason: "中风险动作 Judge 未达自主执行阈值，需 review",
    };
  }

  return {
    decision: "allow",
    riskLevel: req.riskLevel,
    judgeResult,
    reason: "低风险动作自主执行留审计",
  };
}
