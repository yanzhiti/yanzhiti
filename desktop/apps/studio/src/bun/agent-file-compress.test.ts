import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync, mkdirSync, existsSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildFileCompressTools } from "./agent-file-compress";
import { permissionRequestForTool } from "./permissions";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-comp-"));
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

describe("file_compress 工具", () => {
  test("buildFileCompressTools 返回 file_compress 工具", () => {
    const tools = buildFileCompressTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("file_compress");
  });

  test("缺少 action 参数时报错", async () => {
    const tools = buildFileCompressTools(ctx);
    const tool = findTool(tools, "file_compress");
    const result = await tool.execute("t1", { input: "a.txt", output: "a.zip" }, undefined);
    expect(textOf(result)).toContain("需要 action");
  });

  test("未知 action 报错", async () => {
    const tools = buildFileCompressTools(ctx);
    const tool = findTool(tools, "file_compress");
    const result = await tool.execute(
      "t1",
      { action: "fly", input: "a.txt", output: "a.zip" },
      undefined,
    );
    expect(textOf(result)).toContain("未知 action");
  });

  test("输入文件不存在时报错", async () => {
    const tools = buildFileCompressTools(ctx);
    const tool = findTool(tools, "file_compress");
    const result = await tool.execute(
      "t1",
      { action: "compress", input: "nonexistent.txt", output: "out.zip" },
      undefined,
    );
    expect(textOf(result)).toContain("不存在");
  });

  test("不支持的输出格式报错", async () => {
    writeFileSync(path.join(workspace, "a.txt"), "hello");
    const tools = buildFileCompressTools(ctx);
    const tool = findTool(tools, "file_compress");
    const result = await tool.execute(
      "t1",
      { action: "compress", input: "a.txt", output: "out.xyz" },
      undefined,
    );
    expect(textOf(result)).toContain("不支持的格式");
  });

  test("压缩 zip 成功", async () => {
    writeFileSync(path.join(workspace, "a.txt"), "hello world\n");
    const tools = buildFileCompressTools(ctx);
    const tool = findTool(tools, "file_compress");
    const result = await tool.execute(
      "t1",
      { action: "compress", input: "a.txt", output: "out.zip" },
      undefined,
    );
    expect(textOf(result)).toContain("压缩完成");
    expect(existsSync(path.join(workspace, "out.zip"))).toBe(true);
  });

  test("解压 zip 成功", async () => {
    // 先创建一个 zip
    writeFileSync(path.join(workspace, "a.txt"), "hello world\n");
    const tools = buildFileCompressTools(ctx);
    const compressTool = findTool(tools, "file_compress");
    await compressTool.execute(
      "t1",
      { action: "compress", input: "a.txt", output: "out.zip" },
      undefined,
    );

    // 解压
    mkdirSync(path.join(workspace, "extracted"), { recursive: true });
    const result = await compressTool.execute(
      "t2",
      { action: "extract", input: "out.zip", output: "extracted" },
      undefined,
    );
    expect(textOf(result)).toContain("解压完成");
  }, 15_000);
});

describe("file_compress 权限", () => {
  test("permissionRequestForTool 为 file_compress compress 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "file_compress",
      args: { action: "compress", input: "a.txt", output: "a.zip" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("file_compress");
    expect(req!.pattern).toBe("compress");
    expect(req!.title).toContain("文件压缩");
  });
});
