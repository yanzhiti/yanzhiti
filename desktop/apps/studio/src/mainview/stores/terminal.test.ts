import { describe, it, expect, beforeEach } from "bun:test";
import { useTerminalStore } from "./terminal";

const MAX_BUFFER = 200_000;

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

const SESSION_IDS = ["s1", "s2", "s3"];

describe("terminal store 属性测试（1000条随机操作序列）", () => {
  beforeEach(() => {
    useTerminalStore.setState({ sessions: {} });
  });

  it("upsert/appendOutput/takeOutput/markExited/remove 保持不变量", () => {
    for (let seed = 0; seed < 1000; seed++) {
      const rng = mulberry32(seed);
      useTerminalStore.setState({ sessions: {} });

      const ops = 20 + Math.floor(rng() * 30);
      for (let j = 0; j < ops; j++) {
        const op = Math.floor(rng() * 5);
        const id = SESSION_IDS[Math.floor(rng() * SESSION_IDS.length)]!;
        const s = useTerminalStore.getState();

        if (op === 0) {
          s.upsert({ id, cwd: `/cwd/${Math.floor(rng() * 5)}`, shell: "bash" });
        } else if (op === 1) {
          s.appendOutput(id, `out${Math.floor(rng() * 100)}`);
        } else if (op === 2) {
          s.takeOutput(id);
        } else if (op === 3) {
          s.markExited(id, Math.floor(rng() * 2));
        } else {
          s.remove(id);
        }

        const after = useTerminalStore.getState();
        for (const sid of Object.keys(after.sessions)) {
          const sess = after.sessions[sid]!;
          expect(sess.pending.length).toBeLessThanOrEqual(MAX_BUFFER);
          expect(sess.buffer.length).toBeLessThanOrEqual(MAX_BUFFER);
          expect(typeof sess.running).toBe("boolean");
          expect(sess.exitCode === null || typeof sess.exitCode === "number").toBe(true);
        }
      }
    }
  });

  it("takeOutput 返回累积的 pending 并清空", () => {
    useTerminalStore.getState().upsert({ id: "t1", cwd: "/", shell: "bash" });
    useTerminalStore.getState().appendOutput("t1", "hello ");
    useTerminalStore.getState().appendOutput("t1", "world");
    const taken = useTerminalStore.getState().takeOutput("t1");
    expect(taken).toBe("hello world");
    expect(useTerminalStore.getState().takeOutput("t1")).toBe("");
  });

  it("重复 upsert 保留 buffer 和 pending（不丢屏幕内容）", () => {
    useTerminalStore.getState().upsert({ id: "t1", cwd: "/", shell: "bash" });
    useTerminalStore.getState().appendOutput("t1", "output");
    const before = useTerminalStore.getState().sessions["t1"]!;
    useTerminalStore.getState().upsert({ id: "t1", cwd: "/new", shell: "zsh" });
    const after = useTerminalStore.getState().sessions["t1"]!;
    expect(after.buffer).toBe(before.buffer);
    expect(after.pending).toBe(before.pending);
  });

  it("markExited 设 running=false 和 exitCode", () => {
    useTerminalStore.getState().upsert({ id: "t1", cwd: "/", shell: "bash" });
    useTerminalStore.getState().markExited("t1", 0);
    const s = useTerminalStore.getState().sessions["t1"]!;
    expect(s.running).toBe(false);
    expect(s.exitCode).toBe(0);
  });

  it("remove 删除会话", () => {
    useTerminalStore.getState().upsert({ id: "t1", cwd: "/", shell: "bash" });
    useTerminalStore.getState().remove("t1");
    expect(useTerminalStore.getState().sessions["t1"]).toBeUndefined();
  });

  it("appendOutput 到不存在的会话不崩溃", () => {
    useTerminalStore.getState().appendOutput("nonexistent", "data");
    expect(useTerminalStore.getState().sessions["nonexistent"]).toBeUndefined();
  });

  it("subscribeOutput 直通 listener 且 takeOutput 不重复", () => {
    useTerminalStore.getState().upsert({ id: "t1", cwd: "/", shell: "bash" });
    let received = "";
    const unsub = useTerminalStore.getState().subscribeOutput("t1", (data) => {
      received += data;
    });
    useTerminalStore.getState().appendOutput("t1", "via-listener");
    expect(received).toBe("via-listener");
    const taken = useTerminalStore.getState().takeOutput("t1");
    expect(taken).toBe("");
    unsub();
  });

  it("buffer 截断到 MAX_BUFFER", () => {
    useTerminalStore.getState().upsert({ id: "t1", cwd: "/", shell: "bash" });
    const chunk = "x".repeat(50_000);
    for (let i = 0; i < 10; i++) {
      useTerminalStore.getState().appendOutput("t1", chunk);
    }
    const s = useTerminalStore.getState().sessions["t1"]!;
    expect(s.buffer.length).toBeLessThanOrEqual(MAX_BUFFER);
  });
});
