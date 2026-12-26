export interface QueryUsageRequest {
  accountId?: string;
  modelId?: string;
  taskType?: string;
  timeRange?: { start: number; end: number };
  conversationId?: number;
  groupBy: ("accountId" | "modelId" | "taskType" | "conversationId" | "day")[];
}

export interface UsageAggregate {
  key: Record<string, string>;
  totalTokens: number;
  totalCostUsd: number;
  successCount: number;
  failureCount: number;
  avgDurationMs: number;
}

export interface QueryUsageResult {
  ok: boolean;
  error?: string;
  results: UsageAggregate[];
}
