import { describe, expect, it } from "bun:test";
import { readFileSync } from "fs";

describe("PRO_GUIDE_EXECUTION_SPEC v1.1 门禁", () => {
  // 规范是模块级常量（不经 getSetting 无法直接取到），按项目惯例直接读源码断言，
  // 防止后续维护把它回退到 v1.0 或误删外部评审补上的关键步骤。
  const spec = readFileSync(new URL("./agent-pro-guide.ts", import.meta.url), "utf8");

  it("标记为 v1.1 并保留外部评审 changelog", () => {
    expect(spec).toContain("# IDE Agent Rules — v1.1 (2026-11-25)");
    expect(spec).toContain("self-narrowing in Step -1");
    expect(spec).toContain("engineering-task fallbacks for Step 1.4/Step 4");
  });

  it("包含 v1.0 缺失的增强步骤", () => {
    for (const marker of [
      "Safety gate (global, overrides everything below)",
      "Nine-Screen positioning (TRIZ system operator)",
      "Search channel degradation order",
      "Contradiction formulation:",
      "IFR check (quantified anti-bloat)",
      "Repair loop:",
      "Contradiction matrix before custom design",
      "Knowledge-base gate:",
      "Defaults: if I did not specify X or N, use X = 10%, N = 2 weeks",
      "Lessons flywheel",
      "Trimming clause",
    ]) {
      expect(spec, `缺 v1.1 关键步骤：${marker}`).toContain(marker);
    }
  });

  it("不残留 v1.0 的无 fallback 表述", () => {
    expect(spec).not.toContain("If the task cannot be stated that way, stop and ask me to narrow it\n  before doing anything else.");
    expect(spec).not.toContain("No published baseline -> no delta claim.");
  });
});

