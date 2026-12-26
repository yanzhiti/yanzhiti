/**
 * K2（第六批）：被裁工具调用恢复提示 + 下一轮恢复 + 连续3次引导。
 */
import { describe, expect, test } from "bun:test";
import {
  TrimmedToolTracker,
  TRIMMED_TOOL_PROMPT,
  TRIMMED_TOOL_NUDGE,
} from "./agent-trimmed-tool-recovery";
import { readFileSync } from "node:fs";

const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf8");

describe("K2 被裁工具恢复提示", () => {
  test("调用被裁工具返回中文恢复提示（非 not found、非英文），不立即 nudge", () => {
    const t = new TrimmedToolTracker();
    const r = t.onCall("bash");
    expect(r.text).toContain("上下文裁剪暂不可用");
    expect(r.text).toContain("下一轮恢复");
    expect(r.text).toBe(TRIMMED_TOOL_PROMPT);
    expect(r.nudge).toBe(false);
    expect(r.count).toBe(1);
  });

  test("连续 3 次调用同一被裁工具 → 第 3 次注入换路径引导", () => {
    const t = new TrimmedToolTracker();
    expect(t.onCall("bash").nudge).toBe(false);
    expect(t.onCall("bash").nudge).toBe(false);
    const third = t.onCall("bash");
    expect(third.nudge).toBe(true);
    expect(third.text).toContain("换一条路径");
    expect(third.text).toBe(TRIMMED_TOOL_NUDGE);
  });

  test("不同工具分别计数，互不干扰", () => {
    const t = new TrimmedToolTracker();
    t.onCall("bash");
    t.onCall("bash");
    const other = t.onCall("write_file");
    expect(other.count).toBe(1);
    expect(other.nudge).toBe(false);
  });

  test("下一轮 reset 后计数清零（对应工具从全量快照恢复）", () => {
    const t = new TrimmedToolTracker();
    t.onCall("bash");
    t.onCall("bash");
    expect(t.countOf("bash")).toBe(2);
    t.reset(); // 新一轮
    expect(t.countOf("bash")).toBe(0);
    expect(t.onCall("bash").nudge).toBe(false); // 重新从第 1 次算
  });

  test("agent.ts 接入：裁剪后为被裁工具建 stub，调用走恢复提示而非 not found", () => {
    expect(agentSrc).toContain("TrimmedToolTracker");
    expect(agentSrc).toContain("createTrimmedToolStub");
    expect(agentSrc).toContain("trimmedToolTracker.reset()");
  });

  test("文案为中文且不含英文 not found（项目约定：用户提示一律中文）", () => {
    const t = new TrimmedToolTracker();
    for (const text of [t.onCall("x").text, ...[1, 2].map(() => t.onCall("x").text)]) {
      expect(text).not.toContain("not found");
      expect(/[\u4e00-\u9fa5]/.test(text)).toBe(true);
    }
  });
});
