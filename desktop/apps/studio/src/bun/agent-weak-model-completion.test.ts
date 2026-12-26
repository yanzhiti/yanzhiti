import { describe, expect, test } from "bun:test";

import {
  WEAK_MODEL_AGENTS_MAX_CHARS,
  limitProjectInstructions,
  restoreHallucinatedToolStubs,
  collectHallucinatedToolNames,
} from "./agent";
import { TrimmedToolTracker } from "./agent-trimmed-tool-recovery";
import { extractKeyInstructions } from "./agent-compaction-guard";

describe("压缩守卫不把系统注入的提醒当用户原始约束", () => {
  test("只提取真实用户消息，忽略压缩占位与交接指南", () => {
    const instructions = extractKeyInstructions([
      { role: "user", content: "学习你自己的源代码" },
      { role: "user", content: "（上下文自动压缩：已省略中间 10 条历史消息，不要重复执行已完成的检索。只保留任务陈述。）" },
      { role: "user", content: "## 上下文交接\n- 用 search_history 按关键词搜索工具输出，不要放弃或重新执行。" },
    ]);
    expect(instructions.length).toBe(1);
    expect(instructions[0]!.kind).toBe("task");
    expect(instructions[0]!.text).toBe("学习你自己的源代码");
  });

  test("真实用户的硬性约束仍然保留", () => {
    const instructions = extractKeyInstructions([
      { role: "user", content: "学习你自己的源代码，不要修改任何文件" },
    ]);
    expect(instructions.some((i) => i.kind === "task")).toBe(true);
    expect(instructions.some((i) => i.text.includes("不要修改任何文件"))).toBe(true);
  });
});

describe("弱模型小窗口 AGENTS.md 限额", () => {
  const long = "项目约定\n".repeat(3000);

  test("弱模型超限时截断并提示按需 read_file", () => {
    const out = limitProjectInstructions(long, true);
    expect(out.length).toBeLessThan(long.length);
    expect(out).toContain("read_file 读取 AGENTS.md");
    expect(out.length).toBeLessThan(WEAK_MODEL_AGENTS_MAX_CHARS + 120);
  });

  test("非弱模型原样返回，不损失项目指令", () => {
    expect(limitProjectInstructions(long, false)).toBe(long);
  });

  test("短指令原样返回", () => {
    expect(limitProjectInstructions("# 项目约定\n简短内容", true)).toBe("# 项目约定\n简短内容");
  });
});

describe("幻觉调用被裁工具时按需补 stub（消除 Tool X not found 空转）", () => {
  const base = [{ name: "read_file" }, { name: "list_dir" }];

  test("为幻觉过的工具名补 stub，已有工具不重复", () => {
    const tracker = new TrimmedToolTracker();
    const out = restoreHallucinatedToolStubs(
      base as never,
      new Set(["read_file", "search_history", "checkpoint"]),
      tracker,
    );
    expect(out.map((t) => t.name)).toEqual(["read_file", "list_dir", "search_history", "checkpoint"]);
  });

  test("stub 返回中文恢复提示，连续 3 次后给换路径引导", async () => {
    const tracker = new TrimmedToolTracker();
    const out = restoreHallucinatedToolStubs(base as never, new Set(["task"]), tracker);
    const stub = out.find((t) => t.name === "task")!;
    const first = await (stub.execute as (...args: unknown[]) => Promise<{ content?: unknown }>)();
    const firstText = JSON.stringify(first.content ?? first);
    expect(firstText).toContain("暂不可用");
    expect(firstText).not.toContain("not found");
    for (let i = 0; i < 2; i++) {
      await (stub.execute as (...args: unknown[]) => Promise<{ content?: unknown }>)();
    }
    const third = await (stub.execute as (...args: unknown[]) => Promise<{ content?: unknown }>)();
    expect(JSON.stringify(third.content ?? third)).toContain("换一条路径");
  });

  test("无幻觉记录时不改变工具集", () => {
    const out = restoreHallucinatedToolStubs(base as never, new Set(), new TrimmedToolTracker());
    expect(out as unknown).toBe(base);
  });

  test("从 toolResult 扫描内核 Tool X not found（不依赖 afterToolCall）", () => {
    const found = new Set<string>();
    collectHallucinatedToolNames(
      [
        { role: "user", content: "学习源码" },
        { role: "toolResult", content: [{ type: "text", text: "Tool checkpoint not found" }] },
        { role: "toolResult", content: "Tool search_history not found" },
        { role: "toolResult", content: "正常结果" },
      ],
      found,
    );
    expect([...found].sort()).toEqual(["checkpoint", "search_history"]);
  });
});
