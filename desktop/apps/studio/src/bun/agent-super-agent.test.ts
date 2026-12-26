import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";
import { rmTree } from "./test-support/rm-tree";

// 测试隔离：设置临时数据目录
const TMP = join(tmpdir(), `agent-super-test-${process.pid}`);
fs.rmSync(TMP, { recursive: true, force: true });
fs.mkdirSync(TMP, { recursive: true });
process.env.YANZHITI_DATA_DIR = TMP;

const EB = await import("./agent-event-bus");

afterAll(async () => {
  try {
    await rmTree(TMP);
  } catch {}
});

// ---------------------------------------------------------------------------
// 事件总线测试
// ---------------------------------------------------------------------------

describe("Super-agent 事件总线", () => {
  beforeEach(() => {
    EB.clearSignals();
  });

  test("发布和读取信号", () => {
    EB.publishSignal({
      source: "webhook",
      priority: "medium",
      summary: "测试信号",
    });
    const pending = EB.pendingSignals();
    expect(pending.length).toBe(1);
    expect(pending[0]!.summary).toBe("测试信号");
    expect(pending[0]!.source).toBe("webhook");
  });

  test("高优先级信号排在前面", () => {
    EB.publishSignal({ source: "file_watch", priority: "low", summary: "low-1" });
    EB.publishSignal({ source: "webhook", priority: "medium", summary: "med-1" });
    EB.publishSignal({ source: "automation_failed", priority: "high", summary: "high-1" });
    const pending = EB.pendingSignals();
    expect(pending[0]!.priority).toBe("high");
    expect(pending[1]!.priority).toBe("medium");
    expect(pending[2]!.priority).toBe("low");
  });

  test("同源同摘要在 60s 内去重", () => {
    EB.publishSignal({ source: "webhook", priority: "medium", summary: "重复信号" });
    EB.publishSignal({ source: "webhook", priority: "medium", summary: "重复信号" });
    expect(EB.pendingSignals().length).toBe(1);
  });

  test("消费信号后不再出现在 pending 列表", () => {
    const sig = EB.publishSignal({ source: "webhook", priority: "high", summary: "待消费" });
    expect(EB.pendingSignals().length).toBe(1);
    EB.consumeSignal(sig.id);
    expect(EB.pendingSignals().length).toBe(0);
  });

  test("便捷发布函数生成正确的信号", () => {
    EB.signalAutomationFailed("代码审查", "模型超时");
    EB.signalPermissionPending(42, "bash");
    EB.signalWebhookReceived("deploy", "部署完成");
    EB.signalMailReceived("紧急bug", "user@example.com");
    EB.signalFileChanged("/app/log.txt", "log-monitor");
    EB.signalAppLogError("image-gen", "GPU OOM");

    const pending = EB.pendingSignals();
    expect(pending.length).toBe(6);
    expect(pending.some((s) => s.source === "automation_failed" && s.priority === "high")).toBe(
      true,
    );
    expect(pending.some((s) => s.source === "permission_pending" && s.priority === "high")).toBe(
      true,
    );
    expect(pending.some((s) => s.source === "webhook" && s.priority === "medium")).toBe(true);
    expect(pending.some((s) => s.source === "file_watch" && s.priority === "low")).toBe(true);
  });

  test("getBusStatus 返回正确的统计", () => {
    EB.publishSignal({ source: "webhook", priority: "high", summary: "s1" });
    EB.publishSignal({ source: "file_watch", priority: "low", summary: "s2" });
    const status = EB.getBusStatus();
    expect(status.pending).toBe(2);
    expect(status.pendingHigh).toBe(1);
    expect(status.pendingLow).toBe(1);
  });
});

