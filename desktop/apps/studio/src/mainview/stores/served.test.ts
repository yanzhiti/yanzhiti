import { describe, it, expect, beforeEach } from "bun:test";
import { useServedStore } from "./served";
import type { ServedModelInfo } from "../../shared/served-models";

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

const MODEL_IDS = ["m1", "m2", "m3"];

function makeModel(id: string): ServedModelInfo {
  return {
    id,
    modelRef: "ref",
    label: id,
    engine: "llama.cpp",
    port: 8080,
    endpoint: "http://localhost:8080/v1",
    servedName: id,
    status: "running",
    usesDefaultPort: true,
    isActive: false,
    isDir: false,
  };
}

describe("served store 属性测试（1000条随机操作序列）", () => {
  beforeEach(() => {
    useServedStore.setState({ models: [], activeId: null, logs: {} });
  });

  it("setSnapshot/appendLog/commitLogs/clearLog/setLog 随机序列保持不变量", () => {
    for (let seed = 0; seed < 1000; seed++) {
      const rng = mulberry32(seed);
      useServedStore.setState({ models: [], activeId: null, logs: {} });

      const ops = 20 + Math.floor(rng() * 30);
      for (let j = 0; j < ops; j++) {
        const op = Math.floor(rng() * 5);
        const id = MODEL_IDS[Math.floor(rng() * MODEL_IDS.length)]!;
        const s = useServedStore.getState();

        if (op === 0) {
          const models = [makeModel(id)];
          s.setSnapshot({ models, activeId: id });
        } else if (op === 1) {
          s.appendLog(id, `log${Math.floor(rng() * 100)}\n`);
        } else if (op === 2) {
          const batch = new Map<string, string[]>();
          batch.set(id, [`batch${Math.floor(rng() * 100)}\n`]);
          s.commitLogs(batch);
        } else if (op === 3) {
          s.clearLog(id);
        } else {
          s.setLog(id, `direct${Math.floor(rng() * 100)}`);
        }

        const after = useServedStore.getState();
        for (const logId of Object.keys(after.logs)) {
          expect(after.logs[logId]!.length).toBeLessThanOrEqual(MAX_LOG_CHARS);
        }
      }
    }
  });

  it("setSnapshot 清理已移除模型的日志", () => {
    useServedStore.getState().setLog("m1", "logs for m1");
    useServedStore.getState().setLog("m2", "logs for m2");
    useServedStore.getState().setSnapshot({ models: [makeModel("m1")], activeId: "m1" });
    const s = useServedStore.getState();
    expect(s.logs["m1"]).toBe("logs for m1");
    expect(s.logs["m2"]).toBeUndefined();
  });

  it("commitLogs 追加并截断到 MAX_LOG_CHARS", () => {
    const big = "x".repeat(60_000);
    const batch = new Map<string, string[]>();
    batch.set("m1", [big, big]);
    useServedStore.getState().commitLogs(batch);
    expect(useServedStore.getState().logs["m1"]!.length).toBeLessThanOrEqual(MAX_LOG_CHARS);
  });

  it("clearLog 从 logs 和 pending 中删除", () => {
    useServedStore.getState().setLog("m1", "something");
    useServedStore.getState().appendLog("m1", "pending chunk");
    useServedStore.getState().clearLog("m1");
    expect(useServedStore.getState().logs["m1"]).toBeUndefined();
  });

  it("setLog 直接设置日志", () => {
    useServedStore.getState().setLog("m1", "direct value");
    expect(useServedStore.getState().logs["m1"]).toBe("direct value");
  });

  it("appendLog 后 commitLogs 合并写入", () => {
    useServedStore.getState().appendLog("m1", "chunk1");
    useServedStore.getState().appendLog("m1", "chunk2");
    const batch = new Map<string, string[]>();
    batch.set("m1", ["chunk3"]);
    useServedStore.getState().commitLogs(batch);
    expect(useServedStore.getState().logs["m1"]).toContain("chunk3");
  });
});
