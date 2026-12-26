import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync, mkdirSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildDesktopTools } from "./agent-desktop";
import { permissionRequestForTool } from "./permissions";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-dt-"));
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

describe("desktop 工具", () => {
  test("buildDesktopTools 返回 desktop 工具", () => {
    const tools = buildDesktopTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("desktop");
  });

  test("缺少 action 参数时报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", {}, undefined);
    expect(textOf(result)).toContain("需要 action");
  });

  test("未知 action 报错并列出可用操作", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", { action: "fly" }, undefined);
    expect(textOf(result)).toContain("未知 action");
    expect(textOf(result)).toContain("open_path");
    expect(textOf(result)).toContain("reveal_file");
    expect(textOf(result)).toContain("notify");
    expect(textOf(result)).toContain("open_url");
  });

  test("open_path 缺少 path 参数时报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", { action: "open_path" }, undefined);
    expect(textOf(result)).toContain("需要 path");
  });

  test("open_path 路径不存在时报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute(
      "t1",
      { action: "open_path", path: "nonexistent_dir" },
      undefined,
    );
    expect(textOf(result)).toContain("不存在");
  });

  test("open_path 成功打开存在的目录（假 exec：不真的拉起资源管理器）", async () => {
    // 回归：这个用例曾经真的 spawn explorer.exe 打开临时工作区，而 afterEach
    // 紧接着就 rmSync 删掉它 —— explorer 把打开请求转交已在运行的 shell 后，
    // shell 慢一步看到已删除的路径，每次全量 bun test 都弹一次「位置不可用」。
    // 现在命令走注入的假 exec：零 OS 副作用，同时钉住命令形状。
    const calls: string[][] = [];
    const tools = buildDesktopTools(ctx, {
      exec: async (cmd) => {
        calls.push(cmd);
        return { stdout: "", stderr: "", exitCode: 0 };
      },
    });
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", { action: "open_path", path: "." }, undefined);
    expect(textOf(result)).toContain("已打开");
    expect(calls).toHaveLength(1);
    const opener =
      process.platform === "win32"
        ? "explorer.exe"
        : process.platform === "darwin"
          ? "open"
          : "xdg-open";
    expect(calls[0]![0]).toBe(opener);
    // "." 解析后就是工作区本身（绝对路径）
    expect(calls[0]![1]).toBe(workspace);
  });

  test("reveal_file 成功定位文件（假 exec：命令形状钉死）", async () => {
    writeFileSync(path.join(workspace, "note.txt"), "hi");
    const calls: string[][] = [];
    const tools = buildDesktopTools(ctx, {
      exec: async (cmd) => {
        calls.push(cmd);
        return { stdout: "", stderr: "", exitCode: 0 };
      },
    });
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", { action: "reveal_file", path: "note.txt" }, undefined);
    expect(textOf(result)).toContain("已在文件管理器中定位");
    expect(calls).toHaveLength(1);
    expect(calls[0]![0]).toBe(
      process.platform === "win32"
        ? "explorer.exe"
        : process.platform === "darwin"
          ? "open"
          : "xdg-open",
    );
    if (process.platform === "win32") {
      expect(calls[0]![1]).toBe(`/select,"${path.join(workspace, "note.txt")}"`);
    }
  });

  test("reveal_file 缺少 path 参数时报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", { action: "reveal_file" }, undefined);
    expect(textOf(result)).toContain("需要 path");
  });

  test("reveal_file 路径不存在时报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", { action: "reveal_file", path: "nope.txt" }, undefined);
    expect(textOf(result)).toContain("不存在");
  });

  test("reveal_file 对目录报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    mkdirSync(path.join(workspace, "subdir"), { recursive: true });
    const result = await tool.execute("t1", { action: "reveal_file", path: "subdir" }, undefined);
    expect(textOf(result)).toContain("文件");
  });

  test("notify 缺少 body 参数时报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", { action: "notify", title: "test" }, undefined);
    expect(textOf(result)).toContain("需要 body");
  });

  test("open_url 缺少 url 参数时报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", { action: "open_url" }, undefined);
    expect(textOf(result)).toContain("需要 url");
  });

  test("open_url 非 http/https URL 报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute(
      "t1",
      { action: "open_url", url: "ftp://example.com" },
      undefined,
    );
    expect(textOf(result)).toContain("只支持 http/https");
  });

  test("open_url 无效 URL 报错", async () => {
    const tools = buildDesktopTools(ctx);
    const tool = findTool(tools, "desktop");
    const result = await tool.execute("t1", { action: "open_url", url: "not a url" }, undefined);
    expect(textOf(result)).toContain("无效");
  });

  test("open_url 走右侧面板入口，不再调用系统浏览器", async () => {
    const opened: string[] = [];
    const execCalls: string[][] = [];
    const tools = buildDesktopTools(ctx, {
      exec: async (cmd) => {
        execCalls.push(cmd);
        return { stdout: "", stderr: "", exitCode: 0 };
      },
      openUrlInPanel: async (url) => {
        opened.push(url);
        return { ok: true };
      },
    });
    const tool = findTool(tools, "desktop");
    const url = "https://example.com/path?a=1&b=2";
    const result = await tool.execute("t1", { action: "open_url", url }, undefined);
    expect(textOf(result)).toContain("右侧浏览器面板");
    expect(opened).toEqual([url]);
    // 任何情况下都不能再拉起 explorer / cmd / start / 默认浏览器
    expect(execCalls).toHaveLength(0);
  });

  test("open_url 面板不可用时返回错误，不回退系统浏览器", async () => {
    const execCalls: string[][] = [];
    const tools = buildDesktopTools(ctx, {
      exec: async (cmd) => {
        execCalls.push(cmd);
        return { stdout: "", stderr: "", exitCode: 0 };
      },
      openUrlInPanel: async () => ({ ok: false, error: "面板浏览器已停用" }),
    });
    const tool = findTool(tools, "desktop");
    const result = await tool.execute(
      "t1",
      { action: "open_url", url: "https://example.com" },
      undefined,
    );
    expect(textOf(result)).toContain("面板浏览器已停用");
    expect(textOf(result)).not.toContain("已在右侧浏览器面板打开");
    expect(execCalls).toHaveLength(0);
  });

  test("open_url 把 URL 原样交给面板策略层（% 编码等由面板统一判定）", async () => {
    const opened: string[] = [];
    const tools = buildDesktopTools(ctx, {
      openUrlInPanel: async (url) => {
        opened.push(url);
        return { ok: true };
      },
    });
    const tool = findTool(tools, "desktop");
    const url = "https://example.com/%PATH%";
    await tool.execute("t1", { action: "open_url", url }, undefined);
    expect(opened).toEqual([url]);
  });
});

describe("desktop 权限", () => {
  test("permissionRequestForTool 为 desktop open_path 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "desktop",
      args: { action: "open_path", path: "/tmp" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("desktop");
    expect(req!.pattern).toBe("open_path");
    expect(req!.title).toContain("桌面操作");
  });

  test("permissionRequestForTool 为 desktop notify 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "desktop",
      args: { action: "notify", title: "test", body: "hello" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("desktop");
    expect(req!.detail).toHaveProperty("标题", "test");
  });

  test("permissionRequestForTool 为 desktop open_url 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "desktop",
      args: { action: "open_url", url: "https://example.com" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("desktop");
    expect(req!.detail).toHaveProperty("URL", "https://example.com");
  });
});
