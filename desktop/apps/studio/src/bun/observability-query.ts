import { sqliteClient } from "./db/index";
import { getActiveAccount } from "./account-lifecycle";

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

export function queryUsage(req: QueryUsageRequest): QueryUsageResult {
  try {
    const accountId = req.accountId ?? getActiveAccount().accountId;
    const whereParts: string[] = [];
    const params: (string | number)[] = [];

    whereParts.push("account_id = ?");
    params.push(accountId);

    if (req.modelId) {
      whereParts.push("model_ids LIKE ?");
      params.push(`%"${req.modelId}"%`);
    }
    if (req.taskType) {
      whereParts.push("task_type = ?");
      params.push(req.taskType);
    }
    if (req.timeRange) {
      whereParts.push("created_at >= ? AND created_at <= ?");
      params.push(req.timeRange.start);
      params.push(req.timeRange.end);
    }
    if (req.conversationId) {
      whereParts.push("conversation_id = ?");
      params.push(req.conversationId);
    }

    const groupCols: string[] = [];
    const keyFields: string[] = [];
    for (const g of req.groupBy) {
      if (g === "accountId") {
        groupCols.push("account_id");
        keyFields.push("'accountId'", "account_id");
      } else if (g === "modelId") {
        groupCols.push("model_ids");
        keyFields.push("'modelId'", "COALESCE(model_ids, '{}')");
      } else if (g === "taskType") {
        groupCols.push("task_type");
        keyFields.push("'taskType'", "task_type");
      } else if (g === "conversationId") {
        groupCols.push("conversation_id");
        keyFields.push("'conversationId'", "CAST(conversation_id AS TEXT)");
      } else if (g === "day") {
        groupCols.push("CAST(created_at / 86400000 AS INTEGER)");
        keyFields.push("'day'", "CAST(created_at / 86400000 AS INTEGER)");
      }
    }

    const whereClause = whereParts.join(" AND ");
    const groupByClause = groupCols.length > 0 ? `GROUP BY ${groupCols.join(", ")}` : "";
    const keyExpr = keyFields.length > 0 ? keyFields.join(", ") : "'all', '1'";

    const sql = `SELECT json_object(${keyExpr}) as key_json, SUM(json_extract(token_breakdown, '$.totalTokens')) as total_tokens, SUM(cost_usd) as total_cost_usd, SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END) as success_count, SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) as failure_count, AVG(duration_ms) as avg_duration_ms FROM usage_turns WHERE ${whereClause} ${groupByClause}`;

    const rows = sqliteClient.query(sql).all(...params) as {
      key_json: string;
      total_tokens: number | null;
      total_cost_usd: number | null;
      success_count: number | null;
      failure_count: number | null;
      avg_duration_ms: number | null;
    }[];

    return {
      ok: true,
      results: rows.map((r) => ({
        key: JSON.parse(r.key_json) as Record<string, string>,
        totalTokens: r.total_tokens ?? 0,
        totalCostUsd: r.total_cost_usd ?? 0,
        successCount: r.success_count ?? 0,
        failureCount: r.failure_count ?? 0,
        avgDurationMs: r.avg_duration_ms ?? 0,
      })),
    };
  } catch (e) {
    return { ok: false, error: String(e), results: [] };
  }
}
