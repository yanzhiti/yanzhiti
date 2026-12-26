import { describe, expect, test } from "bun:test";
import { armTurnSnapshotGate, waitTurnSnapshotGate } from "./agent";

describe("回合快照闸门", () => {
  test("工具执行会等待快照落定，落定后自动放行", async () => {
    const conversationId = 9_710_001;
    let released = false;
    let resolveReady!: () => void;
    const ready = new Promise<void>((resolve) => {
      resolveReady = () => {
        released = true;
        resolve();
      };
    });

    armTurnSnapshotGate(conversationId, ready);
    let waited = false;
    const pending = waitTurnSnapshotGate(conversationId).then(() => {
      waited = true;
    });

    await Promise.resolve();
    expect(released).toBe(false);
    expect(waited).toBe(false);

    resolveReady();
    await pending;
    expect(released).toBe(true);
    expect(waited).toBe(true);

    // 闸门消费后自动摘除：下一轮没设快照时不能挂在旧 promise 上。
    await waitTurnSnapshotGate(conversationId);
  });

  test("没有快照的会话（plan 模式）立即放行", async () => {
    await waitTurnSnapshotGate(9_710_002);
  });
});
