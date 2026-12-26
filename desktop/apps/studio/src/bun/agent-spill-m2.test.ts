import { describe, expect, test } from "bun:test";
import { DoomLoopTracker } from "./agent-doom-loop";
import { truncateForModel } from "./agent-spill";

// 第七批 M2：转存结果可追踪
describe("M2 转存结果可追踪", () => {
  test("转存头部含转存路径 + read_file 分页读取提示（生产契约锁定）", () => {
    const big = Array.from({ length: 500 }, (_, i) => `line-${i}-${"x".repeat(60)}`).join("\n");
    const spillPath = "/data/tool-output/31/abc-list_dir.txt";
    const { text } = truncateForModel(big, { maxChars: 400, spillPath });
    expect(text).toContain(spillPath);
    expect(text).toMatch(/read_file/);
    expect(text).toMatch(/分页/);
  });

  test("连续 3 次同一工具同一参数且结果被转存 → 判为打转（repeated_spilled）", () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 3,
      noProgressThreshold: 5,
      maxSteps: 100,
      silent: true,
    });
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < 3; i++) {
      tracker.recordCall("list_dir", { path: "apps/studio/src/bun" }, false, undefined, undefined, true);
      signal = tracker.check();
    }
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("repeated_spilled");
    expect(signal!.action).toBe("interrupt");
  });

  test("结果未被转存的重复调用不误判为 repeated_spilled", () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 3,
      noProgressThreshold: 5,
      maxSteps: 100,
      silent: true,
    });
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < 3; i++) {
      tracker.recordCall("list_dir", { path: "apps/studio/src/bun" }, false);
      signal = tracker.check();
    }
    expect(signal?.type ?? null).not.toBe("repeated_spilled");
  });
});
