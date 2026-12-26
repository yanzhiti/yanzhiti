/**
 * 工作台账单测：空则不注入、状态标记、折叠时先保住未完成、超长兜底截断。
 */
import { describe, expect, test } from "bun:test";

import {
  DEFAULT_MAX_WORKING_TODOS,
  MAX_WORKING_STATE_CHARS,
  renderWorkingState,
} from "./agent-working-state";

describe("renderWorkingState", () => {
  test("无目标也无清单 → null（不占一行窗口）", () => {
    expect(renderWorkingState({})).toBeNull();
    expect(renderWorkingState({ objective: "  ", todos: [] })).toBeNull();
    expect(renderWorkingState({ todos: [{ content: "  ", status: "pending" }] })).toBeNull();
  });

  test("只有目标时渲染目标段，不出现空的清单段", () => {
    const text = renderWorkingState({ objective: "把项目跑起来", acceptance: "测试全绿" });
    expect(text).toContain("## 目标");
    expect(text).toContain("把项目跑起来");
    expect(text).toContain("## 验收标准");
    expect(text).toContain("测试全绿");
    expect(text).not.toContain("## 任务清单");
    // 开头必须说明"压缩不会删掉" —— 这是台账存在的意义
    expect(text).toContain("压缩不会删掉它");
  });

  test("清单用 [x]/[~]/[ ] 表示状态，并给出完成进度", () => {
    const text = renderWorkingState({
      objective: "做 A",
      todos: [
        { content: "调研", status: "completed" },
        { content: "写代码", status: "in_progress" },
        { content: "测试", status: "pending" },
        { content: "废弃的", status: "cancelled" },
      ],
    })!;
    expect(text).toContain("1/3 已完成"); // 取消的不计入总数；进行中不算完成
    expect(text).toContain("- [x] 调研");
    expect(text).toContain("- [~] 写代码");
    expect(text).toContain("- [ ] 测试");
    expect(text).toContain("- [-] 废弃的");
  });

  test("超过上限时先保住未完成条目，并标明折叠了多少条", () => {
    const todos = [
      ...Array.from({ length: 5 }, (_, i) => ({ content: `已完成 ${i}`, status: "completed" })),
      { content: "还没做的关键一步", status: "pending" },
    ];
    const text = renderWorkingState({ objective: "X", todos, maxTodos: 3 })!;
    // 未完成的一步必须在（它才是模型接下来要做的）
    expect(text).toContain("还没做的关键一步");
    // 折叠提示存在
    expect(text).toContain("还有 3 条未列出");
    // 总行数不超过上限
    const itemLines = text.split("\n").filter((line) => line.startsWith("- ["));
    expect(itemLines.length).toBeLessThanOrEqual(3);
  });

  test("默认上限生效", () => {
    const todos = Array.from({ length: DEFAULT_MAX_WORKING_TODOS + 10 }, (_, i) => ({
      content: `步骤 ${i}`,
      status: "pending" as const,
    }));
    const text = renderWorkingState({ objective: "X", todos })!;
    expect(text).toContain("还有 10 条未列出");
  });

  test("超长内容整体截断（台账不能自己撑爆窗口）", () => {
    const text = renderWorkingState({
      objective: "目标".repeat(5_000),
      todos: [{ content: "步骤".repeat(5_000), status: "pending" }],
    })!;
    expect(text.length).toBeLessThanOrEqual(MAX_WORKING_STATE_CHARS + 1);
    expect(text.endsWith("…")).toBe(true);
  });

  test("未知状态按未完成处理（宁可多留，也不把待办折叠掉）", () => {
    const text = renderWorkingState({
      objective: "X",
      todos: [{ content: "怪状态的一步", status: "weird" }],
      maxTodos: 1,
    })!;
    expect(text).toContain("怪状态的一步");
    expect(text).toContain("- [ ] 怪状态的一步");
  });
});
