import { eq } from "drizzle-orm";
import { db } from "./db";
import { hitlReviewItems, type HitlReviewItemRow } from "./db/schema";
import { logEvent } from "./app-log";

/**
 * HITL 审核项变更事件：创建 / 处理都会触发（不区分动作）。
 * 灵动岛据此实时刷新待审列表 —— 审核表没有其它推送事件源。
 */
type ReviewItemListener = () => void;
const reviewListeners: Set<ReviewItemListener> = new Set();

/** 注册审核项变更回调（灵动岛启动时调用）。返回取消注册函数。 */
export function onReviewItemChanged(cb: ReviewItemListener): () => void {
  reviewListeners.add(cb);
  return () => reviewListeners.delete(cb);
}

function emitReviewChanged(): void {
  for (const cb of reviewListeners) {
    try {
      cb();
    } catch (e) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "hitl_listener_failed",
        message: `HITL 审核项监听回调异常：${e instanceof Error ? e.message : String(e)}`,
      });
    }
  }
}

export interface CreateReviewItemRequest {
  itemId: string;
  kind:
    | "pr_merge"
    | "sensitive_command"
    | "agent_type_register"
    | "org_asset_submit"
    | "destructive_delete";
  conversationId?: number;
  risk: "high" | "medium" | "low";
  context?: Record<string, unknown>;
  timeout?: number;
}

export interface CreateReviewItemResult {
  ok: boolean;
  error?: string;
}

export interface ListReviewItemsRequest {
  conversationId?: number;
  reviewStatus?: "pending" | "approved" | "rejected" | "corrected";
  limit?: number;
}

export interface ResolveReviewItemRequest {
  itemId: string;
  action: "approve" | "reject" | "correct";
  correction?: string;
}

export interface ResolveReviewItemResult {
  ok: boolean;
  error?: string;
}

export function createReviewItem(req: CreateReviewItemRequest): CreateReviewItemResult {
  try {
    db.insert(hitlReviewItems)
      .values({
        itemId: req.itemId,
        kind: req.kind,
        conversationId: req.conversationId,
        risk: req.risk,
        reviewStatus: "pending",
        context: JSON.stringify(req.context ?? {}),
        timeout: req.timeout,
      })
      .onConflictDoUpdate({
        target: hitlReviewItems.itemId,
        set: { risk: req.risk, context: JSON.stringify(req.context ?? {}) },
      })
      .run();
    emitReviewChanged();
    return { ok: true };
  } catch (e) {
    logEvent({
      level: "error",
      source: "agent",
      event: "hitl_create_failed",
      message: "HITL review item creation failed",
      detail: { error: String(e) },
    });
    return { ok: false, error: String(e) };
  }
}

export function listReviewItems(req: ListReviewItemsRequest = {}): HitlReviewItemRow[] {
  const limit = Math.min(req.limit ?? 50, 200);
  let rows = db
    .select()
    .from(hitlReviewItems)
    .all()
    .sort((a, b) => (b.createdAt ?? 0) - (a.createdAt ?? 0));

  if (req.conversationId != null) {
    rows = rows.filter((r) => r.conversationId === req.conversationId);
  }
  if (req.reviewStatus) {
    rows = rows.filter((r) => r.reviewStatus === req.reviewStatus);
  }

  return rows.slice(0, limit);
}

export function resolveReviewItem(req: ResolveReviewItemRequest): ResolveReviewItemResult {
  const item = db
    .select()
    .from(hitlReviewItems)
    .where(eq(hitlReviewItems.itemId, req.itemId))
    .get();
  if (!item) return { ok: false, error: "审核项不存在" };
  if (item.reviewStatus !== "pending")
    return { ok: false, error: `审核项已处理: ${item.reviewStatus}` };

  const newStatus =
    req.action === "approve" ? "approved" : req.action === "reject" ? "rejected" : "corrected";
  try {
    db.update(hitlReviewItems)
      .set({ reviewStatus: newStatus })
      .where(eq(hitlReviewItems.itemId, req.itemId))
      .run();
    emitReviewChanged();
    return { ok: true };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export function getOverdueItems(): HitlReviewItemRow[] {
  const now = Date.now();
  return db
    .select()
    .from(hitlReviewItems)
    .where(eq(hitlReviewItems.reviewStatus, "pending"))
    .all()
    .filter((r) => r.timeout != null && r.timeout < now);
}
