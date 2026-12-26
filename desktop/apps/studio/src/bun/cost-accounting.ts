import { eq } from "drizzle-orm";
import { deviceDb } from "./db/index";
import { modelPricing } from "./db/device-schema";

export interface AccountCostRequest {
  modelId: string;
  inputTokens: number;
  outputTokens: number;
}

export interface AccountCostResult {
  costUsd: number;
  isLocal: boolean;
}

export interface SetModelPricingRequest {
  modelId: string;
  inputPricePerM: number;
  outputPricePerM: number;
  isLocal: boolean;
}

export function accountCost(req: AccountCostRequest): AccountCostResult {
  const row = deviceDb
    .select()
    .from(modelPricing)
    .where(eq(modelPricing.modelId, req.modelId))
    .get();
  if (!row) {
    return { costUsd: 0, isLocal: false };
  }
  if (row.isLocal === 1) {
    return { costUsd: 0, isLocal: true };
  }
  const cost =
    (req.inputTokens / 1_000_000) * row.inputPricePerM +
    (req.outputTokens / 1_000_000) * row.outputPricePerM;
  return { costUsd: cost, isLocal: false };
}

export function setModelPricing(req: SetModelPricingRequest): {
  ok: boolean;
  error?: string;
} {
  try {
    const existing = deviceDb
      .select()
      .from(modelPricing)
      .where(eq(modelPricing.modelId, req.modelId))
      .get();
    if (existing) {
      deviceDb
        .update(modelPricing)
        .set({
          inputPricePerM: req.inputPricePerM,
          outputPricePerM: req.outputPricePerM,
          isLocal: req.isLocal ? 1 : 0,
        })
        .where(eq(modelPricing.modelId, req.modelId))
        .run();
    } else {
      deviceDb
        .insert(modelPricing)
        .values({
          modelId: req.modelId,
          inputPricePerM: req.inputPricePerM,
          outputPricePerM: req.outputPricePerM,
          isLocal: req.isLocal ? 1 : 0,
        })
        .run();
    }
    return { ok: true };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}
