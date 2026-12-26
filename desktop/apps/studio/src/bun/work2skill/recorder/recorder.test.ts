/**
 * 测试：终端历史提取器 + 证据索引。
 */
import { describe, test, expect } from "bun:test";
import { extractStepsFromScrollback, createStep } from "./terminal-history";
import { buildEvidenceIndex, formatEvidenceForPrompt } from "./evidence-index";

describe("terminal-history", () => {
  test("extractStepsFromScrollback: 从 scrollback 提取命令步骤", () => {
    const scrollback = `
$ git pull origin main
Updating 123abc..456def
Fast-forward
 src/index.ts | 4 ++--
 1 file changed, 2 insertions(+), 2 deletions(-)
$ bun install
Resolving dependencies...
Downloading packages...
Saved lockfile
$ bun test
✓ test 1 passed
✓ test 2 passed
2 tests passed
$ 
`;
    const steps = extractStepsFromScrollback(scrollback, Date.now());
    expect(steps.length).toBeGreaterThanOrEqual(3);
    expect(steps[0]!.command).toContain("git pull");
    expect(steps[1]!.command).toContain("bun install");
    expect(steps[2]!.command).toContain("bun test");
  });

  test("extractStepsFromScrollback: 空输入返回空数组", () => {
    const steps = extractStepsFromScrollback("", Date.now());
    expect(steps.length).toBe(0);
  });

  test("createStep: 创建单步录制", () => {
    const step = createStep("echo hello", "hello\n", Date.now(), 100, 0);
    expect(step.command).toBe("echo hello");
    expect(step.output).toBe("hello\n");
    expect(step.exitCode).toBe(0);
  });

  test("输出截断到 MAX_STEP_OUTPUT", () => {
    const longOutput = "x".repeat(10000);
    const step = createStep("cmd", longOutput, Date.now());
    expect(step.output.length).toBeLessThanOrEqual(4000);
  });
});

describe("evidence-index", () => {
  test("buildEvidenceIndex: 提取信号", () => {
    const steps = [
      createStep("npm install", "added 100 packages", Date.now(), 1000, 0),
      createStep("npm run build", "Error: Cannot find module", Date.now(), 1000, 1),
      createStep("npm test", "all tests passed", Date.now(), 1000, 0),
    ];
    const index = buildEvidenceIndex(steps);
    expect(index.totalSteps).toBe(3);
    expect(index.allSignals).toContain("success");
    expect(index.allSignals).toContain("error");
    expect(index.failedSteps).toContain(1);
  });

  test("formatEvidenceForPrompt: 输出可读文本", () => {
    const steps = [createStep("echo hi", "hi", Date.now(), 10, 0)];
    const index = buildEvidenceIndex(steps);
    const text = formatEvidenceForPrompt(index);
    expect(text).toContain("第 1 步");
    expect(text).toContain("echo hi");
    expect(text).toContain("hi");
  });
});
