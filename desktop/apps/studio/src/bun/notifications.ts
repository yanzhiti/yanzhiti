/**
 * 通知中心（对齐 OpenWork 的 notification center）：
 * 后台发生的事要有地方看到 —— 会话跑完、Agent 需要授权、自动化跑成功 / 失败。
 *
 * 只存内存（一次运行期间有效）：这些事件本身都落库（会话、运行记录、轨迹），
 * 通知只是"提醒你回来看一眼"，重启后没有保留价值。
 */
import { randomUUID } from "crypto";
import { logEvent } from "./app-log";
import { notifyExternal } from "./agent-notify";

export type NotificationKind = "run_finished" | "permission" | "automation" | "error" | "info" | "update";

/**
 * 点击通知时的额外动作。原来点一条通知只能「跳回某个会话」，
 * 而「更新了哪些内容」没有会话可跳 —— 它需要一个能打开弹窗的动作。
 * 用数据描述而不是给 kind 硬编码：以后加「打开设置页」这类动作不用改通知中心的分支逻辑。
 */
export type NotificationAction = {
  type: "changelog";
  /** 升级前的版本：弹窗据此决定展示哪些版本段（跳版本升级时把中间版本一起列出）。 */
  since?: string;
  /** 本次更新到的版本（弹窗据此高亮「当前版本」）。 */
  version?: string;
};

export type AppNotification = {
  id: string;
  kind: NotificationKind;
  title: string;
  body?: string;
  /** 点开通知要跳去的会话（有的话）。 */
  conversationId?: number | null;
  /** 点开通知要执行的动作（如打开更新内容弹窗）；与 conversationId 互斥使用。 */
  action?: NotificationAction;
  /** 未读数 = readAt 为空。 */
  readAt: number | null;
  createdAt: number;
};

const MAX_NOTIFICATIONS = 100;

const items: AppNotification[] = [];

type Listener = (payload: { notification: AppNotification }) => void;
const listeners = new Set<Listener>();

export function onNotification(cb: Listener): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

export function notify(input: {
  kind: NotificationKind;
  title: string;
  body?: string;
  conversationId?: number | null;
  action?: NotificationAction;
}): AppNotification {
  /**
   * 未读同内容去重：Agent 等授权期间模型重试同一操作、或并行工具调用命中同一
   * 权限点时，旧实现每次都新增一条 —— 客户现场同一会话刷出 423 条
   * 「Agent 需要授权」，通知中心、外部命令（AGENT_NOTIFY_COMMAND）、
   * 统一日志三路一起被淹没，真问题反而看不见。
   * 规则：已有**未读**的 (kind, title, body) 完全相同的通知时，只刷新它的时间戳
   * 并重推监听器（UI 上的顺序更新），不再新增、不再外发、不再记日志。
   * 用户一旦读过，后续同类事件仍会正常提醒 —— 不吞事件。
   */
  const existing = items.find(
    (item) =>
      item.readAt === null &&
      item.kind === input.kind &&
      item.title === input.title &&
      (item.body ?? "") === (input.body ?? "") &&
      // 会话维度分开：不同会话的同名通知合并会把跳转目标指错。
      (item.conversationId ?? null) === (input.conversationId ?? null),
  );
  if (existing) {
    existing.createdAt = Date.now();
    // unshift 语义：把合并后的通知顶到列表最前，用户看到的是"刚发生"。
    items.splice(items.indexOf(existing), 1);
    items.unshift(existing);
    for (const cb of listeners) cb({ notification: existing });
    return existing;
  }
  const notification: AppNotification = {
    id: randomUUID(),
    kind: input.kind,
    title: input.title,
    body: input.body,
    conversationId: input.conversationId ?? null,
    ...(input.action ? { action: input.action } : {}),
    readAt: null,
    createdAt: Date.now(),
  };
  items.unshift(notification);
  if (items.length > MAX_NOTIFICATIONS) items.length = MAX_NOTIFICATIONS;
  /**
   * 外部通知回调（对齐 Codex 的 notify）：配了 `AGENT_NOTIFY_COMMAND` 就把这件事
   * 作为 JSON 载荷交给用户自己的命令。这里是**唯一的触发点** ——
   * 每种事件各埋一次点迟早会漏掉一种。
   */
  notifyExternal(input);
  // 通知只活一次运行，但它记的是"后台出过事"—— 顺手进统一日志，
  // 事后排查时才能在 app.log 里看到自动化失败 / 权限请求这些线索。
  logEvent({
    level: input.kind === "error" ? "error" : input.kind === "permission" ? "warn" : "info",
    source: "notice",
    event: `notification.${input.kind}`,
    message: input.title,
    detail: { body: input.body, conversationId: notification.conversationId, action: notification.action },
  });
  for (const cb of listeners) cb({ notification });
  return notification;
}

export function listNotifications(limit = 50): AppNotification[] {
  return items.slice(0, limit);
}

export function unreadNotificationCount(): number {
  return items.filter((item) => item.readAt == null).length;
}

export function markNotificationsRead(ids?: string[]): void {
  const now = Date.now();
  for (const item of items) {
    if (item.readAt != null) continue;
    if (ids && !ids.includes(item.id)) continue;
    item.readAt = now;
  }
}

export function clearNotifications(): void {
  items.length = 0;
}

/** 测试用：重置内存态。 */
export function resetNotifications(): void {
  items.length = 0;
}
