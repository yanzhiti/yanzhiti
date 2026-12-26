/**
 * 外部事件触发源（agent-triggers.ts）单测。
 *
 * 测 CRUD 操作和触发源管理逻辑。不测 fireTrigger（依赖 runAgentTurn）
 * 和 file-watch（依赖真实文件系统）。
 */
import { afterAll, describe, expect, test } from "bun:test";

import {
  listTriggers,
  getTrigger,
  createTrigger,
  updateTrigger,
  deleteTrigger,
  startWebhookServer,
  stopWebhookServer,
  getWebhookPort,
} from "./agent-triggers";

let cleanupIds: number[] = [];

afterAll(() => {
  for (const id of cleanupIds) {
    try {
      deleteTrigger(id);
    } catch {}
  }
  stopWebhookServer();
});

describe("触发源 CRUD", () => {
  test("创建 webhook 触发源", () => {
    const result = createTrigger({
      name: "test-webhook",
      type: "webhook",
      config: { secret: "abc123" },
      instructions: "处理 webhook 事件",
      workspace: "/tmp",
      enabled: false,
    });
    expect(result.ok).toBe(true);
    expect(result.id).toBeDefined();
    if (result.id) cleanupIds.push(result.id);

    const trigger = getTrigger(result.id!);
    expect(trigger).not.toBeNull();
    expect(trigger!.name).toBe("test-webhook");
    expect(trigger!.type).toBe("webhook");
    expect(trigger!.enabled).toBe(false);
    expect(trigger!.fireCount).toBe(0);
  });

  test("创建 file_watch 触发源（禁用，不实际监听）", () => {
    const result = createTrigger({
      name: "test-filewatch",
      type: "file_watch",
      config: { path: "/tmp", glob: "*.log" },
      instructions: "监控日志变更",
      enabled: false,
    });
    expect(result.ok).toBe(true);
    if (result.id) cleanupIds.push(result.id);

    const trigger = getTrigger(result.id!);
    expect(trigger).not.toBeNull();
    expect(trigger!.type).toBe("file_watch");
    const cfg = trigger!.config as { path: string; glob: string };
    expect(cfg.path).toBe("/tmp");
    expect(cfg.glob).toBe("*.log");
  });

  test("更新触发源", () => {
    const created = createTrigger({
      name: "test-update",
      type: "webhook",
      config: {},
      instructions: "原始指令",
      enabled: false,
    });
    expect(created.ok).toBe(true);
    if (created.id) cleanupIds.push(created.id);

    const updated = updateTrigger(created.id!, {
      name: "test-updated",
      instructions: "更新后的指令",
      enabled: true,
    });
    expect(updated.ok).toBe(true);

    const trigger = getTrigger(created.id!);
    expect(trigger!.name).toBe("test-updated");
    expect(trigger!.instructions).toBe("更新后的指令");
    expect(trigger!.enabled).toBe(true);
  });

  test("删除触发源", () => {
    const created = createTrigger({
      name: "test-delete",
      type: "webhook",
      config: {},
      enabled: false,
    });
    expect(created.ok).toBe(true);

    const deleted = deleteTrigger(created.id!);
    expect(deleted.ok).toBe(true);

    const trigger = getTrigger(created.id!);
    expect(trigger).toBeNull();
  });

  test("列出触发源", () => {
    const created = createTrigger({
      name: "test-list",
      type: "mail_idle",
      config: { folder: "INBOX" },
      enabled: false,
    });
    expect(created.ok).toBe(true);
    if (created.id) cleanupIds.push(created.id);

    const triggers = listTriggers();
    const found = triggers.find((t) => t.id === created.id);
    expect(found).toBeDefined();
    expect(found!.type).toBe("mail_idle");
  });
});

describe("webhook server", () => {
  test("端口常量", () => {
    expect(getWebhookPort()).toBe(19785);
  });

  test("启动和停止", () => {
    const result = startWebhookServer();
    expect(result.ok).toBe(true);
    // 再次启动是幂等的
    const result2 = startWebhookServer();
    expect(result2.ok).toBe(true);
    stopWebhookServer();
  });
});
