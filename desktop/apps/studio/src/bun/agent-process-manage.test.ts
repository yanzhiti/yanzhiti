import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildProcessManageTools } from "./agent-process-manage";
import { permissionRequestForTool } from "./permissions";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-proc-"));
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

describe("process_manage 工具", () => {
  test("buildProcessManageTools 返回 process_manage 工具", () => {
    const tools = buildProcessManageTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("process_manage");
  });

  test("缺少 action 参数时报错", async () => {
    const tools = buildProcessManageTools(ctx);
    const tool = findTool(tools, "process_manage");
    const result = await tool.execute("t1", {}, undefined);
    expect(textOf(result)).toContain("需要 action");
  });

  test("未知 action 报错", async () => {
    const tools = buildProcessManageTools(ctx);
    const tool = findTool(tools, "process_manage");
    const result = await tool.execute("t1", { action: "fly" }, undefined);
    expect(textOf(result)).toContain("未知 action");
  });

  test("list 返回进程列表", async () => {
    const tools = buildProcessManageTools(ctx);
    const tool = findTool(tools, "process_manage");
    const result = await tool.execute("t1", { action: "list", limit: 5 }, undefined);
    const text = textOf(result);
    expect(text).toContain("进程");
    expect(text).toContain("PID");
  });

  test("kill 缺少 pid 报错", async () => {
    const tools = buildProcessManageTools(ctx);
    const tool = findTool(tools, "process_manage");
    const result = await tool.execute("t1", { action: "kill" }, undefined);
    expect(textOf(result)).toContain("需要 pid");
  });

  test("kill 自身进程被拒绝", async () => {
    const tools = buildProcessManageTools(ctx);
    const tool = findTool(tools, "process_manage");
    const result = await tool.execute("t1", { action: "kill", pid: process.pid }, undefined);
    expect(textOf(result)).toContain("不允许");
  });

  test("limit 超出范围报错", async () => {
    const tools = buildProcessManageTools(ctx);
    const tool = findTool(tools, "process_manage");
    const result = await tool.execute("t1", { action: "list", limit: 500 }, undefined);
    expect(textOf(result)).toContain("范围");
  });
});

describe("process_manage 权限", () => {
  test("permissionRequestForTool 为 process_manage list 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "process_manage",
      args: { action: "list", limit: 10 },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("process_manage");
    expect(req!.pattern).toBe("list");
    expect(req!.title).toContain("进程管理");
  });

  test("permissionRequestForTool 为 process_manage kill 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "process_manage",
      args: { action: "kill", pid: 12345 },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.detail).toHaveProperty("PID", "12345");
  });
});
