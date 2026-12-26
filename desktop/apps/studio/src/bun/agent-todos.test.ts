import { describe, expect, test } from "bun:test";
import { writeTodos, listTodos, type TodoInput } from "./agent-todos";

const CONV = 999_999_001;

function makeTodos(items: string[]): TodoInput[] {
  return items.map((content) => ({
    content,
    status: "pending" as const,
    priority: "medium" as const,
  }));
}

describe("writeTodos", () => {
  test("全量覆盖：旧项清空，新项写入，顺序正确", () => {
    writeTodos(CONV, makeTodos(["任务A", "任务B"]));
    let items = listTodos(CONV);
    expect(items.map((t) => t.content)).toEqual(["任务A", "任务B"]);

    writeTodos(CONV, makeTodos(["任务C", "任务D", "任务E"]));
    items = listTodos(CONV);
    expect(items.map((t) => t.content)).toEqual(["任务C", "任务D", "任务E"]);
  });

  test("空列表清空所有项", () => {
    writeTodos(CONV, makeTodos(["残留1", "残留2"]));
    expect(listTodos(CONV).length).toBe(2);
    writeTodos(CONV, []);
    expect(listTodos(CONV)).toEqual([]);
  });

  test("空白 content 被过滤", () => {
    writeTodos(CONV, [
      { content: "有效", status: "pending", priority: "high" },
      { content: "   ", status: "pending", priority: "low" },
      { content: "", status: "pending", priority: "low" },
    ]);
    const items = listTodos(CONV);
    expect(items.length).toBe(1);
    expect(items[0]!.content).toBe("有效");
    expect(items[0]!.priority).toBe("high");
  });

  test("status/priority 非法值归一化", () => {
    writeTodos(CONV, [{ content: "测试", status: "bogus" as never, priority: "bogus" as never }]);
    const items = listTodos(CONV);
    expect(items[0]!.status).toBe("pending");
    expect(items[0]!.priority).toBe("medium");
  });

  test("content 超长截断到 500", () => {
    const long = "x".repeat(600);
    writeTodos(CONV, [{ content: long, status: "pending", priority: "medium" }]);
    const items = listTodos(CONV);
    expect(items[0]!.content.length).toBe(500);
  });

  test("事务原子性：覆盖后列表完整，无部分写入残留", () => {
    // 事务保护：delete + insert 全部在一个 tx 内，要么全成功要么全回滚。
    // 这里验证正常路径的原子语义：先写 3 项，覆盖成 2 项，结果精确是 2 项（无旧残留）。
    writeTodos(CONV, makeTodos(["旧1", "旧2", "旧3"]));
    writeTodos(CONV, makeTodos(["新1", "新2"]));
    const items = listTodos(CONV);
    expect(items.map((t) => t.content)).toEqual(["新1", "新2"]);
    expect(items.length).toBe(2);
  });
});
