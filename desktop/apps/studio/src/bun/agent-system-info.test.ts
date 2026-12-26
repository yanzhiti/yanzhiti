import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildSystemInfoTools } from "./agent-system-info";
import { permissionRequestForTool } from "./permissions";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-sys-"));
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

describe("system_info 工具", () => {
  test("buildSystemInfoTools 返回 system_info 工具", () => {
    const tools = buildSystemInfoTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("system_info");
  });

  test("未知 action 报错", async () => {
    const tools = buildSystemInfoTools(ctx);
    const tool = findTool(tools, "system_info");
    const result = await tool.execute("t1", { action: "fly" }, undefined);
    expect(textOf(result)).toContain("未知 action");
  });

  test("action=all 返回完整系统信息", async () => {
    const tools = buildSystemInfoTools(ctx);
    const tool = findTool(tools, "system_info");
    const result = await tool.execute("t1", { action: "all" }, undefined);
    const text = textOf(result);
    expect(text).toContain("操作系统");
    expect(text).toContain("CPU");
    expect(text).toContain("内存");
    expect(text).toContain("磁盘");
  });

  test("action=cpu 返回 CPU 信息", async () => {
    const tools = buildSystemInfoTools(ctx);
    const tool = findTool(tools, "system_info");
    const result = await tool.execute("t1", { action: "cpu" }, undefined);
    const text = textOf(result);
    expect(text).toContain("型号");
    expect(text).toContain("核心数");
  });

  test("action=memory 返回内存信息", async () => {
    const tools = buildSystemInfoTools(ctx);
    const tool = findTool(tools, "system_info");
    const result = await tool.execute("t1", { action: "memory" }, undefined);
    const text = textOf(result);
    expect(text).toContain("总量");
    expect(text).toContain("已用");
    expect(text).toContain("GB");
  });

  test("action=os 返回操作系统信息", async () => {
    const tools = buildSystemInfoTools(ctx);
    const tool = findTool(tools, "system_info");
    const result = await tool.execute("t1", { action: "os" }, undefined);
    const text = textOf(result);
    expect(text).toContain("平台");
    expect(text).toContain("架构");
    expect(text).toContain("主机名");
  });

  test("action=disk 返回磁盘信息", async () => {
    const tools = buildSystemInfoTools(ctx);
    const tool = findTool(tools, "system_info");
    const result = await tool.execute("t1", { action: "disk" }, undefined);
    const text = textOf(result);
    expect(text).toContain("路径");
    expect(text).toContain("GB");
  });

  test("action=processes 返回进程列表", async () => {
    const tools = buildSystemInfoTools(ctx);
    const tool = findTool(tools, "system_info");
    const result = await tool.execute("t1", { action: "processes", process_limit: 5 }, undefined);
    const text = textOf(result);
    expect(text).toContain("进程");
  });

  test("默认 action 为 all", async () => {
    const tools = buildSystemInfoTools(ctx);
    const tool = findTool(tools, "system_info");
    const result = await tool.execute("t1", {}, undefined);
    const text = textOf(result);
    expect(text).toContain("操作系统");
  });
});

describe("system_info 权限", () => {
  test("permissionRequestForTool 为 system_info 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "system_info",
      args: { action: "cpu" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("system_info");
    expect(req!.pattern).toBe("cpu");
    expect(req!.title).toContain("系统信息");
  });
});
