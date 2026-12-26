/**
 * 反馈回路：D1 工具失败 / A1 用户评分 / B1 压缩事件账本（no_raise）。
 * 落盘走 JsonlStore，损坏行跳过；读取时按字段类型还原 FeedbackEvent。
 */
import { JsonlStore } from "./store";
import { nowIso, uid } from "./util";
import type { FeedbackEvent } from "./types";

const ledger = new JsonlStore<Record<string, unknown>>("rsi-feedback.jsonl");

const KINDS = new Set<string>([
  "tool_failure", "user_rating", "compaction", "adoption", "rejection", "candidate",
]);

/** 类型守卫：未知值是否是合法 FeedbackEvent.kind。 */
function isKind(value: unknown): value is FeedbackEvent["kind"] {
  return typeof value === "string" && KINDS.has(value);
}

/** 存储记录 → FeedbackEvent；kind 非法时丢弃。 */
function toEvent(row: Record<string, unknown>): FeedbackEvent | undefined {
  const kind = row["kind"];
  if (!isKind(kind)) return undefined;
  const id = typeof row["id"] === "string" && row["id"] ? row["id"] : uid("fb-");
  const target = typeof row["target"] === "string" ? row["target"] : "";
  const detail = typeof row["detail"] === "string" ? row["detail"] : "";
  const timestamp = typeof row["timestamp"] === "string" && row["timestamp"]
    ? row["timestamp"]
    : nowIso();
  const event: FeedbackEvent = { id, kind, target, detail, timestamp };
  const rating = row["rating"];
  if (typeof rating === "number" && Number.isFinite(rating)) event.rating = rating;
  return event;
}

export class FeedbackLoop {
  /** 追加一条反馈；字段异常时补安全默认，不抛错。 */
  record(event: FeedbackEvent): void {
    if (!event || typeof event !== "object") return;
    const kind = isKind(event.kind) ? event.kind : "tool_failure";
    const id = typeof event.id === "string" && event.id ? event.id : uid("fb-");
    const target = typeof event.target === "string" ? event.target : "";
    const detail = typeof event.detail === "string" ? event.detail : "";
    const row: Record<string, unknown> = {
      id,
      kind,
      target,
      detail,
      timestamp: typeof event.timestamp === "string" && event.timestamp ? event.timestamp : nowIso(),
    };
    if (typeof event.rating === "number" && Number.isFinite(event.rating)) {
      row["rating"] = event.rating;
    }
    ledger.append(row);
  }

  /** 最近 n 条（默认 10），按写入顺序。 */
  recent(n = 10): FeedbackEvent[] {
    const limit = Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
    const out: FeedbackEvent[] = [];
    for (const row of ledger.tail(limit)) {
      const event = toEvent(row);
      if (event) out.push(event);
    }
    return out;
  }

  /** 负面反馈：工具失败、拒绝、评分 < 3。 */
  negatives(): FeedbackEvent[] {
    const out: FeedbackEvent[] = [];
    for (const row of ledger.all()) {
      const event = toEvent(row);
      if (!event) continue;
      if (event.kind === "tool_failure" || event.kind === "rejection") {
        out.push(event);
        continue;
      }
      if (event.kind === "user_rating" && event.rating !== undefined && event.rating < 3) {
        out.push(event);
      }
    }
    return out;
  }

  /** 计数快照：总数 / 各 kind / 评分分桶 / 负面数。 */
  snapshot(): Record<string, number> {
    const counts: Record<string, number> = { total: 0, negatives: 0 };
    for (const row of ledger.all()) {
      const event = toEvent(row);
      if (!event) continue;
      counts["total"] = (counts["total"] ?? 0) + 1;
      counts[event.kind] = (counts[event.kind] ?? 0) + 1;
      if (event.kind === "user_rating" && event.rating !== undefined) {
        const bucket = `rating_${Math.max(1, Math.min(5, Math.floor(event.rating)))}`;
        counts[bucket] = (counts[bucket] ?? 0) + 1;
      }
      const bad = event.kind === "tool_failure"
        || event.kind === "rejection"
        || (event.kind === "user_rating" && event.rating !== undefined && event.rating < 3);
      if (bad) counts["negatives"] = (counts["negatives"] ?? 0) + 1;
    }
    return counts;
  }
}
