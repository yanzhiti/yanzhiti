/**
 * 通知中心去重回归。
 *
 * 背景：notify 原本无任何去重 —— Agent 等授权期间模型重试同一操作、或并行
 * 工具命中同一权限点时，通知中心 / 外部命令 / 统一日志三路一起刷屏
 * （客户现场同一会话 423 条「Agent 需要授权」）。现在：未读同内容
 * (kind + title + body + conversationId) 合并为一条；读过之后新事件照常提醒。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import {
  listNotifications,
  markNotificationsRead,
  notify,
  resetNotifications,
} from "./notifications";

beforeEach(() => {
  resetNotifications();
});

describe("notify 未读同内容去重", () => {
  test("完全相同的未读通知：合并为一条，时间戳刷新", () => {
    const first = notify({
      kind: "permission",
      title: "Agent 需要授权：读取工作区之外的文件",
      body: "external_directory · D:\\git\\sdk",
      conversationId: 42,
    });
    const second = notify({
      kind: "permission",
      title: "Agent 需要授权：读取工作区之外的文件",
      body: "external_directory · D:\\git\\sdk",
      conversationId: 42,
    });
    expect(second.id).toBe(first.id);
    expect(listNotifications()).toHaveLength(1);
    // 合并后顶到最前：createdAt 被刷新（≥ 原值）。
    expect(second.createdAt).toBeGreaterThanOrEqual(first.createdAt);
  });

  test("已读之后同类事件再来：正常新增，不吞事件", () => {
    const first = notify({ kind: "permission", title: "需要授权 A", body: "x", conversationId: 1 });
    markNotificationsRead([first.id]);
    const second = notify({
      kind: "permission",
      title: "需要授权 A",
      body: "x",
      conversationId: 1,
    });
    expect(second.id).not.toBe(first.id);
    expect(listNotifications()).toHaveLength(2);
  });

  test("不同会话的同名通知不合并（跳转目标会错）", () => {
    notify({ kind: "permission", title: "需要授权 A", body: "x", conversationId: 1 });
    notify({ kind: "permission", title: "需要授权 A", body: "x", conversationId: 2 });
    expect(listNotifications()).toHaveLength(2);
  });

  test("正文或标题不同：不合并", () => {
    notify({ kind: "permission", title: "需要授权 A", body: "path1", conversationId: 1 });
    notify({ kind: "permission", title: "需要授权 A", body: "path2", conversationId: 1 });
    notify({ kind: "error", title: "需要授权 A", body: "path1", conversationId: 1 });
    expect(listNotifications()).toHaveLength(3);
  });

  test("body 缺省与空串视为相同", () => {
    const a = notify({ kind: "info", title: "T", conversationId: 1 });
    const b = notify({ kind: "info", title: "T", body: "", conversationId: 1 });
    expect(b.id).toBe(a.id);
    expect(listNotifications()).toHaveLength(1);
  });
});
