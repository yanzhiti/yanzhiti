import { describe, it, expect, beforeEach } from "bun:test";
import { useServerStore } from "./server";

const MAX_LOG_CHARS = 100_000;

function mulberry32(seed: number): () => number {
  let s = seed;
  return () => {
    s |= 0;
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

describe("server store 属性测试（1000条随机操作序列）", () => {
  beforeEach(() => {
    useServerStore.setState({ status: "stopped", logs: "", mediaStatus: { state: "serving" } });
    useServerStore.getState().clearLogs();
  });

  it("appendLog/commitLog/clearLogs/setLogs/setStatus 保持不变量", () => {
    for (let seed = 0; seed < 1000; seed++) {
      const rng = mulberry32(seed);
      useServerStore.setState({ status: "stopped", logs: "" });
      useServerStore.getState().clearLogs();

      const ops = 20 + Math.floor(rng() * 30);
      for (let j = 0; j < ops; j++) {
        const op = Math.floor(rng() * 5);
        const s = useServerStore.getState();

        if (op === 0) {
          s.appendLog(`log${Math.floor(rng() * 100)}\n`);
        } else if (op === 1) {
          s.commitLog(`commit${Math.floor(rng() * 100)}\n`);
        } else if (op === 2) {
          s.clearLogs();
        } else if (op === 3) {
          s.setLogs(`direct${Math.floor(rng() * 100)}`);
        } else {
          s.setStatus(rng() > 0.5 ? "running" : "stopped");
        }

        const after = useServerStore.getState();
        expect(after.logs.length).toBeLessThanOrEqual(MAX_LOG_CHARS);
      }
    }
  });

  it("commitLog 追加到 logs", () => {
    useServerStore.getState().setLogs("init");
    useServerStore.getState().commitLog("-more");
    expect(useServerStore.getState().logs).toBe("init-more");
  });

  it("clearLogs 清空 logs 和 pending", () => {
    useServerStore.getState().setLogs("something");
    useServerStore.getState().appendLog("pending-chunk");
    useServerStore.getState().clearLogs();
    expect(useServerStore.getState().logs).toBe("");
  });

  it("logs 截断到 MAX_LOG_CHARS", () => {
    const big = "x".repeat(60_000);
    useServerStore.getState().setLogs("");
    useServerStore.getState().commitLog(big);
    useServerStore.getState().commitLog(big);
    expect(useServerStore.getState().logs.length).toBeLessThanOrEqual(MAX_LOG_CHARS);
  });

  it("setStatus / setMediaStatus 正确设置", () => {
    useServerStore.getState().setStatus("running");
    expect(useServerStore.getState().status).toBe("running");
    useServerStore.getState().setMediaStatus({ state: "blocked", otherInstance: true });
    expect(useServerStore.getState().mediaStatus.state).toBe("blocked");
  });
});
