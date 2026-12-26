import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildBrowserTools } from "./agent-browser";
import { permissionRequestForTool } from "./permissions";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-browser-"));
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

describe("browser_control 工具", () => {
  test("buildBrowserTools 返回 browser_control 工具", () => {
    const tools = buildBrowserTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("browser_control");
  });

  test("缺少 action 参数时报错", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", {}, undefined);
    expect(textOf(result)).toContain("需要 action");
  });

  test("未知 action 报错并列出可用操作", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "fly" }, undefined);
    expect(textOf(result)).toContain("未知 action");
    expect(textOf(result)).toContain("navigate");
    expect(textOf(result)).toContain("click");
    expect(textOf(result)).toContain("screenshot");
    expect(textOf(result)).toContain("close");
  });

  test("close 操作不需要浏览器实例", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "close" }, undefined);
    expect(textOf(result)).toContain("浏览器已关闭");
  });

  test("navigate 缺少 url 参数时报错", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "navigate" }, undefined);
    expect(textOf(result)).toContain("需要 url");
  });

  test("click 缺少 selector 参数时报错", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "click" }, undefined);
    expect(textOf(result)).toContain("需要 selector");
  });

  test("type 缺少 selector 参数时报错", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "type", text: "hello" }, undefined);
    expect(textOf(result)).toContain("需要 selector");
  });

  test("upload 缺少 files 参数时报错", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "upload", selector: "input" }, undefined);
    expect(textOf(result)).toContain("需要 files");
  });

  test("upload 缺少 selector 参数时报错", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "upload", files: ["a.txt"] }, undefined);
    expect(textOf(result)).toContain("需要 selector");
  });

  test("evaluate 缺少 code 参数时报错", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "evaluate" }, undefined);
    expect(textOf(result)).toContain("需要 code");
  });

  test("press 缺少 key 参数时报错", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "press", selector: "#input" }, undefined);
    expect(textOf(result)).toContain("需要 key");
  });

  test("select 缺少 values 参数时报错", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const result = await tool.execute("t1", { action: "select", selector: "#dropdown" }, undefined);
    expect(textOf(result)).toContain("需要 values");
  });

  test("abort signal 时快速返回", async () => {
    const tools = buildBrowserTools(ctx);
    const tool = findTool(tools, "browser_control");
    const controller = new AbortController();
    controller.abort();
    const result = await tool.execute(
      "t1",
      { action: "navigate", url: "https://example.com" },
      controller.signal,
    );
    expect(textOf(result)).toContain("已中止");
  });

  test("面板未启用时直接报错，不启动独立浏览器", async () => {
    const tools = buildBrowserTools(ctx, {
      ensurePanelTab: async () => ({ ok: false, error: "面板浏览器已在设置中停用" }),
    });
    const result = await findTool(tools, "browser_control").execute(
      "t1",
      { action: "click", selector: "#submit" },
      undefined,
    );
    expect(textOf(result)).toContain("面板浏览器已在设置中停用");
    expect(textOf(result)).not.toContain("已在浏览器中打开");
  });

  test("面板附着失败时严格不回退到独立 Chromium", async () => {
    const tools = buildBrowserTools(ctx, {
      ensurePanelTab: async () => ({ ok: true, tab: {} as never }),
      acquirePage: async () => ({ ok: false, fallback: true, reason: "attach-failed" }),
    });
    const result = await findTool(tools, "browser_control").execute(
      "t1",
      { action: "click", selector: "#submit" },
      undefined,
    );
    expect(textOf(result)).toContain("无法附着右侧浏览器面板（attach-failed）");
    expect(textOf(result)).toContain("不会改用独立浏览器");
  });
});

describe("browser_control 权限", () => {
  test("permissionRequestForTool 为 browser_control 生成 browser 权限", () => {
    const req = permissionRequestForTool({
      toolName: "browser_control",
      args: { action: "navigate", url: "https://example.com" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("browser");
    expect(req!.pattern).toBe("navigate");
    expect(req!.detail).toHaveProperty("操作", "navigate");
    expect(req!.detail).toHaveProperty("URL", "https://example.com");
  });

  test("browser_control evaluate 权限包含代码预览", () => {
    const req = permissionRequestForTool({
      toolName: "browser_control",
      args: { action: "evaluate", code: "document.title" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("browser");
    expect(req!.detail).toHaveProperty("代码");
    expect(req!.detail["代码"]).toContain("document.title");
  });

  test("browser_control upload 权限包含文件列表", () => {
    const req = permissionRequestForTool({
      toolName: "browser_control",
      args: { action: "upload", selector: "#file", files: ["a.mp4", "b.mp4"] },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.detail).toHaveProperty("文件");
    expect(req!.detail["文件"]).toContain("a.mp4");
    expect(req!.detail["文件"]).toContain("b.mp4");
  });
});
