/**
 * CommandCenter: 安全三道闸。
 *
 * 闸1: 显式授权 — 被控端必须主动点击"接受控制"
 * 闸2: 常驻状态栏 — 控制期间被控端顶栏常驻红色"正在被控制"
 * 闸3: 审计日志 — 每次控制会话记录到 SQLite
 */
import { db } from "../../db";
import { controlAudit, controlleeInfo } from "../../db/schema";
import { eq, and, desc, lt, sql } from "drizzle-orm";
import { logEvent } from "../../app-log";
import type { AuditLogEntry } from "../../../shared/command-types";

// ── 闸1: 显式授权 ──

/** 授权请求：被控端收到后弹对话框，倒计时自动拒绝。 */
const pendingAuthRequests = new Map<
  string,
  { commanderAccountId: string; controlleeId: string; expiresAt: number }
>();

const AUTH_TIMEOUT_MS = 30_000; // 30 秒自动拒绝

/**
 * 请求控制。
 *
 * `commanderAccountId` 必须是服务端认定的调用方账号（不是界面传的 peerId）：
 * peerId 每次重连都会变，拿它当身份，授权就跟着一条连接走，断了就再也对不上。
 * 每个会话同时只保留一个待批准请求，后到的覆盖先到的（避免被旧请求一直占位）。
 */
export function requestControl(
  sessionId: string,
  commanderAccountId: string,
  controlleeId: string,
): void {
  const now = Date.now();
  for (const [key, req] of pendingAuthRequests) {
    if (now > req.expiresAt) pendingAuthRequests.delete(key);
  }
  pendingAuthRequests.set(sessionId, {
    commanderAccountId,
    controlleeId,
    expiresAt: Date.now() + AUTH_TIMEOUT_MS,
  });
  logEvent({
    source: "command-center",
    event: "control.requested",
    message: `指挥端 ${commanderAccountId || "(本机界面)"} 请求控制被控端 ${controlleeId}`,
  });
}

/** 当前待批准的控制请求（被控端界面据此弹提示；过期自动清掉）。 */
export function getPendingControlRequest(
  sessionId: string,
): { controllerAccountId: string; controlleeId: string; expiresAt: number } | null {
  const pending = pendingAuthRequests.get(sessionId);
  if (!pending) return null;
  if (Date.now() > pending.expiresAt) {
    pendingAuthRequests.delete(sessionId);
    return null;
  }
  return {
    controllerAccountId: pending.commanderAccountId,
    controlleeId: pending.controlleeId,
    expiresAt: pending.expiresAt,
  };
}

export function grantControl(
  sessionId: string,
  controlleeId?: string,
): { ok: boolean; error?: string; commanderAccountId?: string; controlleeId?: string } {
  const pending = pendingAuthRequests.get(sessionId);
  if (!pending) return { ok: false, error: "没有待处理的授权请求" };
  if (Date.now() > pending.expiresAt) {
    pendingAuthRequests.delete(sessionId);
    return { ok: false, error: "授权请求已过期" };
  }
  const target = controlleeId || pending.controlleeId;
  if (!target) return { ok: false, error: "授权请求缺少被控端标识" };
  // 被控端点的是"批准刚才那个请求"，不能借批准的动作把权限转给另一个被控端。
  if (controlleeId && controlleeId !== pending.controlleeId) {
    return { ok: false, error: "授权请求与被控端不匹配" };
  }

  // 更新 DB
  db.update(controlleeInfo)
    .set({ controlAuthorized: 1 })
    .where(and(eq(controlleeInfo.sessionId, sessionId), eq(controlleeInfo.id, target)))
    .run();

  pendingAuthRequests.delete(sessionId);

  // 写审计日志（闸3）
  writeAuditLog(sessionId, pending.commanderAccountId, target, "control.granted", "被控端授权控制");

  logEvent({
    source: "command-center",
    event: "control.granted",
    message: `被控端 ${target} 授权指挥端 ${pending.commanderAccountId || "(本机界面)"} 控制`,
  });

  return { ok: true, commanderAccountId: pending.commanderAccountId, controlleeId: target };
}

export function revokeControl(sessionId: string, controlleeId?: string): { ok: boolean } {
  pendingAuthRequests.delete(sessionId);

  // 不带 controlleeId 时撤销整个会话下的所有被控端授权（界面的"撤销"按钮就属于这种）。
  if (controlleeId) {
    db.update(controlleeInfo)
      .set({ controlAuthorized: 0 })
      .where(and(eq(controlleeInfo.sessionId, sessionId), eq(controlleeInfo.id, controlleeId)))
      .run();
  } else {
    db.update(controlleeInfo)
      .set({ controlAuthorized: 0 })
      .where(eq(controlleeInfo.sessionId, sessionId))
      .run();
  }

  writeAuditLog(sessionId, undefined, controlleeId, "control.revoked", "控制权限已撤销");

  logEvent({
    source: "command-center",
    event: "control.revoked",
    message: `被控端 ${controlleeId ?? "全部"} 撤销控制权限`,
  });

  return { ok: true };
}

export function isControlAuthorized(sessionId: string, controlleeId: string): boolean {
  const row = db
    .select()
    .from(controlleeInfo)
    .where(and(eq(controlleeInfo.sessionId, sessionId), eq(controlleeInfo.id, controlleeId)))
    .get();
  return row?.controlAuthorized === 1;
}

// ── 闸2: 常驻状态栏 ──

/** 当前活跃的控制会话（用于状态栏显示）。 */
const activeControls = new Map<
  string,
  { commanderId: string; controlleeId: string; startedAt: number }
>();

export function startControlSession(
  sessionId: string,
  commanderId: string,
  controlleeId: string,
): void {
  activeControls.set(sessionId, { commanderId, controlleeId, startedAt: Date.now() });
  writeAuditLog(sessionId, commanderId, controlleeId, "control.session.start", "控制会话开始");
}

export function endControlSession(sessionId: string): void {
  const control = activeControls.get(sessionId);
  if (control) {
    const duration = Date.now() - control.startedAt;
    writeAuditLog(
      sessionId,
      control.commanderId,
      control.controlleeId,
      "control.session.end",
      `控制会话结束，时长 ${Math.round(duration / 1000)}s`,
    );
    activeControls.delete(sessionId);
  }
}

export function getActiveControl(
  sessionId: string,
): { commanderId: string; controlleeId: string; startedAt: number } | null {
  return activeControls.get(sessionId) ?? null;
}

// ── 闸3: 审计日志 ──

export function writeAuditLog(
  sessionId: string,
  commanderId: string | undefined,
  controlleeId: string | undefined,
  action: string,
  detail: string,
): void {
  try {
    db.insert(controlAudit)
      .values({
        sessionId,
        commanderId: commanderId ?? null,
        controlleeId: controlleeId ?? null,
        action,
        detail,
      })
      .run();
  } catch (e) {
    logEvent({
      level: "error",
      source: "command-center",
      event: "audit.write.failed",
      message: `审计日志写入失败: ${e}`,
    });
  }
}

export function getAuditLog(sessionId: string, limit = 50): AuditLogEntry[] {
  const n = Number(limit);
  const take = Math.max(1, Math.min(Number.isFinite(n) ? Math.trunc(n) : 50, 500));
  // 排序交给 SQL：以前是全表读进内存再 sort/slice，会话一长就白读几千行。
  const rows = db
    .select()
    .from(controlAudit)
    .where(eq(controlAudit.sessionId, sessionId))
    .orderBy(desc(controlAudit.id))
    .limit(take)
    .all();

  return rows.map((r) => ({
    id: r.id,
    ts: r.ts ?? Date.now(),
    action: r.action,
    detail: r.detail,
  }));
}

/** 控制审计保留期：鼠标移动一条条记，不设上限迟早撑爆库。 */
export const CONTROL_AUDIT_RETENTION_DAYS = 90;

/** 按保留期裁剪控制审计，返回删掉的条数。 */
export function pruneControlAuditLog(
  input: { retentionDays?: number; now?: number } = {},
): number {
  const days = Math.max(1, Math.floor(input.retentionDays ?? CONTROL_AUDIT_RETENTION_DAYS));
  const cutoff = (input.now ?? Date.now()) - days * 24 * 60 * 60 * 1000;
  const countAll = (): number =>
    Number(db.select({ n: sql<number>`count(*)` }).from(controlAudit).get()?.n ?? 0);
  const before = countAll();
  try {
    db.delete(controlAudit).where(lt(controlAudit.ts, cutoff)).run();
  } catch (e) {
    logEvent({
      level: "warn",
      source: "command-center",
      event: "audit.prune.failed",
      message: `控制审计清理失败: ${e}`,
    });
    return 0;
  }
  return Math.max(0, before - countAll());
}

/** 记算输入事件操作的审计摘要。 */
export function auditInputEvent(event: { type: string; [key: string]: unknown }): string {
  switch (event.type) {
    case "mouse-click":
      return `点击 (${event.x}, ${event.y}) ${event.button}`;
    case "key-type":
      // 只记长度，不记内容：审计表不该成为第二个键盘记录器（可能含密码、客户资料）。
      return `键入 ${String(event.text ?? "").length} 字`;
    case "key-press":
      return `按键: ${event.key}`;
    case "mouse-move":
      return `移动到 (${event.x}, ${event.y})`;
    case "mouse-scroll":
      return `滚动 (${event.deltaX}, ${event.deltaY})`;
    default:
      return event.type;
  }
}
