import { db } from "./db/index";
import { usageTurns, agentEvents } from "./db/schema";
import { accountCost } from "./cost-accounting";

export interface TokenBreakdown {
  brainTokens: number;
  visionTokens: number;
  judgeTokens: number;
  cloudTokens: number;
  totalTokens: number;
}

export interface CollectTurnUsageRequest {
  conversationId: number;
  turnId: string;
  accountId: string;
  tokenBreakdown: TokenBreakdown;
  modelIds: { brain?: string; vision?: string; judge?: string; cloud?: string };
  taskType: string;
  durationMs: number;
  success: boolean;
  costUsd?: number;
}

export async function collectTurnUsage(
  req: CollectTurnUsageRequest,
): Promise<{ ok: boolean; error?: string }> {
  try {
    let costUsd = req.costUsd;
    if (costUsd === undefined) {
      costUsd = 0;
      if (req.modelIds.brain) {
        costUsd += accountCost({
          modelId: req.modelIds.brain,
          inputTokens: req.tokenBreakdown.brainTokens,
          outputTokens: 0,
        }).costUsd;
      }
      if (req.modelIds.vision) {
        costUsd += accountCost({
          modelId: req.modelIds.vision,
          inputTokens: req.tokenBreakdown.visionTokens,
          outputTokens: 0,
        }).costUsd;
      }
      if (req.modelIds.judge) {
        costUsd += accountCost({
          modelId: req.modelIds.judge,
          inputTokens: req.tokenBreakdown.judgeTokens,
          outputTokens: 0,
        }).costUsd;
      }
      if (req.modelIds.cloud) {
        costUsd += accountCost({
          modelId: req.modelIds.cloud,
          inputTokens: req.tokenBreakdown.cloudTokens,
          outputTokens: 0,
        }).costUsd;
      }
    }

    const breakdownJson = JSON.stringify(req.tokenBreakdown);
    const modelIdsJson = JSON.stringify(req.modelIds);
    const now = Date.now();

    db.insert(usageTurns)
      .values({
        turnId: req.turnId,
        conversationId: req.conversationId,
        accountId: req.accountId,
        tokenBreakdown: breakdownJson,
        modelIds: modelIdsJson,
        taskType: req.taskType,
        durationMs: req.durationMs,
        success: req.success ? 1 : 0,
        costUsd,
        createdAt: now,
      })
      .run();

    db.insert(agentEvents)
      .values({
        conversationId: req.conversationId,
        kind: "status",
        output: `turn ${req.turnId} ${req.success ? "ok" : "fail"} (${req.durationMs}ms)`,
        tokenBreakdown: breakdownJson,
        taskType: req.taskType,
        costUsd,
        turnId: req.turnId,
        isError: req.success ? 0 : 1,
        createdAt: now,
      })
      .run();

    return { ok: true };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}
