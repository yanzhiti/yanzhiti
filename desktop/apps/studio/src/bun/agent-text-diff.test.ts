import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildTextDiffTools } from "./agent-text-diff";
import { permissionRequestForTool } from "./permissions";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-diff-"));
});

afterEach(async () => {
  await rmTree(workspace);
});

const ctx: ToolContext = {
  get workspace() {
    return workspace;
  },
  allowShell: true,
} as ToolContext;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

function findTool(tools: BuiltTool[], name: string): BuiltTool {
  const found = tools.find((t) => t.name === name);
  if (!found) throw new Error(`tool not found: ${name}`);
  return found;
}

describe("text_diff 工具", () => {
  test("buildTextDiffTools 返回 text_diff 工具", () => {
    const tools = buildTextDiffTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("text_diff");
  });

  test("缺少 file_a 参数时报错", async () => {
    const tools = buildTextDiffTools(ctx);
    const tool = findTool(tools, "text_diff");
    const result = await tool.execute("t1", { file_b: "b.txt" }, undefined);
    expect(textOf(result)).toContain("需要 file_a");
  });

  test("缺少 file_b 参数时报错", async () => {
    const tools = buildTextDiffTools(ctx);
    const tool = findTool(tools, "text_diff");
    const result = await tool.execute("t1", { file_a: "a.txt" }, undefined);
    expect(textOf(result)).toContain("需要 file_b");
  });

  test("文件 A 不存在时报错", async () => {
    const tools = buildTextDiffTools(ctx);
    const tool = findTool(tools, "text_diff");
    const result = await tool.execute(
      "t1",
      { file_a: "nonexistent.txt", file_b: "b.txt" },
      undefined,
    );
    expect(textOf(result)).toContain("不存在");
  });

  test("文件 B 不存在时报错", async () => {
    writeFileSync(path.join(workspace, "a.txt"), "hello\n");
    const tools = buildTextDiffTools(ctx);
    const tool = findTool(tools, "text_diff");
    const result = await tool.execute(
      "t1",
      { file_a: "a.txt", file_b: "nonexistent.txt" },
      undefined,
    );
    expect(textOf(result)).toContain("不存在");
  });

  test("两个相同文件报告无差异", async () => {
    writeFileSync(path.join(workspace, "a.txt"), "line1\nline2\nline3\n");
    writeFileSync(path.join(workspace, "b.txt"), "line1\nline2\nline3\n");
    const tools = buildTextDiffTools(ctx);
    const tool = findTool(tools, "text_diff");
    const result = await tool.execute("t1", { file_a: "a.txt", file_b: "b.txt" }, undefined);
    expect(textOf(result)).toContain("完全相同");
  });

  test("有差异的文件输出 diff", async () => {
    writeFileSync(path.join(workspace, "a.txt"), "line1\nline2\nline3\n");
    writeFileSync(path.join(workspace, "b.txt"), "line1\nmodified\nline3\n");
    const tools = buildTextDiffTools(ctx);
    const tool = findTool(tools, "text_diff");
    const result = await tool.execute("t1", { file_a: "a.txt", file_b: "b.txt" }, undefined);
    expect(textOf(result)).toContain("差异");
    expect(textOf(result)).toContain("-line2");
    expect(textOf(result)).toContain("+modified");
  });

  test("新增行", async () => {
    writeFileSync(path.join(workspace, "a.txt"), "line1\nline3\n");
    writeFileSync(path.join(workspace, "b.txt"), "line1\nline2\nline3\n");
    const tools = buildTextDiffTools(ctx);
    const tool = findTool(tools, "text_diff");
    const result = await tool.execute("t1", { file_a: "a.txt", file_b: "b.txt" }, undefined);
    expect(textOf(result)).toContain("+line2");
  });

  test("删除行", async () => {
    writeFileSync(path.join(workspace, "a.txt"), "line1\nline2\nline3\n");
    writeFileSync(path.join(workspace, "b.txt"), "line1\nline3\n");
    const tools = buildTextDiffTools(ctx);
    const tool = findTool(tools, "text_diff");
    const result = await tool.execute("t1", { file_a: "a.txt", file_b: "b.txt" }, undefined);
    expect(textOf(result)).toContain("-line2");
  });
});

describe("text_diff 权限", () => {
  test("permissionRequestForTool 为 text_diff 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "text_diff",
      args: { file_a: "a.txt", file_b: "b.txt" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("text_diff");
    expect(req!.title).toContain("文本差异");
  });
});
