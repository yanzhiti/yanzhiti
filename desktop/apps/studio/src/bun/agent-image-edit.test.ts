import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildImageEditTools } from "./agent-image-edit";
import { permissionRequestForTool } from "./permissions";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-img-"));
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

describe("image_edit 工具", () => {
  test("buildImageEditTools 返回 image_edit 工具", () => {
    const tools = buildImageEditTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("image_edit");
  });

  test("缺少 action 参数时报错", async () => {
    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute("t1", { input: "a.png", output: "b.png" }, undefined);
    expect(textOf(result)).toContain("需要 action");
  });

  test("未知 action 报错并列出可用操作", async () => {
    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute(
      "t1",
      { action: "fly", input: "a.png", output: "b.png" },
      undefined,
    );
    expect(textOf(result)).toContain("未知 action");
    expect(textOf(result)).toContain("resize");
    expect(textOf(result)).toContain("crop");
    expect(textOf(result)).toContain("rotate");
    expect(textOf(result)).toContain("convert");
    expect(textOf(result)).toContain("blur");
    expect(textOf(result)).toContain("sharpen");
    expect(textOf(result)).toContain("grayscale");
    expect(textOf(result)).toContain("flatten");
  });

  test("输入文件不存在时报错", async () => {
    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute(
      "t1",
      {
        action: "resize",
        input: "nonexistent.png",
        output: "out.png",
        width: 100,
      },
      undefined,
    );
    expect(textOf(result)).toContain("不存在");
  });

  test("resize 缺少 width 和 height 时报错", async () => {
    // 创建一个最小的 PNG 文件（1x1 红色像素）
    const pngData = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
      "base64",
    );
    const imgPath = path.join(workspace, "test.png");
    writeFileSync(imgPath, pngData);

    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute(
      "t1",
      {
        action: "resize",
        input: "test.png",
        output: "out.png",
      },
      undefined,
    );
    expect(textOf(result)).toContain("需要 width 或 height");
  });

  test("crop 缺少 width 和 height 时报错", async () => {
    const pngData = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
      "base64",
    );
    const imgPath = path.join(workspace, "test.png");
    writeFileSync(imgPath, pngData);

    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute(
      "t1",
      {
        action: "crop",
        input: "test.png",
        output: "out.png",
        left: 0,
        top: 0,
      },
      undefined,
    );
    expect(textOf(result)).toContain("需要 width 和 height");
  });

  test("crop 参数无效时报错", async () => {
    const pngData = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
      "base64",
    );
    const imgPath = path.join(workspace, "test.png");
    writeFileSync(imgPath, pngData);

    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute(
      "t1",
      {
        action: "crop",
        input: "test.png",
        output: "out.png",
        left: -1,
        top: 0,
        width: 10,
        height: 10,
      },
      undefined,
    );
    expect(textOf(result)).toContain("参数无效");
  });

  test("rotate 角度不是 90/180/270 时报错", async () => {
    const pngData = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
      "base64",
    );
    const imgPath = path.join(workspace, "test.png");
    writeFileSync(imgPath, pngData);

    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute(
      "t1",
      {
        action: "rotate",
        input: "test.png",
        output: "out.png",
        angle: 45,
      },
      undefined,
    );
    expect(textOf(result)).toContain("只能");
    expect(textOf(result)).toContain("90");
    expect(textOf(result)).toContain("180");
    expect(textOf(result)).toContain("270");
  });

  test("blur sigma 超出范围报错", async () => {
    const pngData = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
      "base64",
    );
    const imgPath = path.join(workspace, "test.png");
    writeFileSync(imgPath, pngData);

    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute(
      "t1",
      {
        action: "blur",
        input: "test.png",
        output: "out.png",
        sigma: 200,
      },
      undefined,
    );
    expect(textOf(result)).toContain("范围");
  });

  test("sharpen sigma 超出范围报错", async () => {
    const pngData = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
      "base64",
    );
    const imgPath = path.join(workspace, "test.png");
    writeFileSync(imgPath, pngData);

    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute(
      "t1",
      {
        action: "sharpen",
        input: "test.png",
        output: "out.png",
        sigma: 5,
      },
      undefined,
    );
    expect(textOf(result)).toContain("范围");
  });

  test("不支持的输出格式报错", async () => {
    const pngData = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
      "base64",
    );
    const imgPath = path.join(workspace, "test.png");
    writeFileSync(imgPath, pngData);

    const tools = buildImageEditTools(ctx);
    const tool = findTool(tools, "image_edit");
    const result = await tool.execute(
      "t1",
      {
        action: "convert",
        input: "test.png",
        output: "out.xyz",
      },
      undefined,
    );
    expect(textOf(result)).toContain("不支持的输出格式");
    expect(textOf(result)).toContain("xyz");
  });
});

describe("image_edit 权限", () => {
  test("permissionRequestForTool 为 image_edit resize 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "image_edit",
      args: { action: "resize", input: "test.png", output: "out.png", width: 100 },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("image_edit");
    expect(req!.pattern).toBe("resize");
    expect(req!.title).toContain("图片编辑");
    expect(req!.detail).toHaveProperty("操作", "resize");
    expect(req!.detail).toHaveProperty("输入", "test.png");
    expect(req!.detail).toHaveProperty("输出", "out.png");
  });

  test("permissionRequestForTool 为 image_edit crop 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "image_edit",
      args: { action: "crop", input: "a.png", output: "b.png" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("image_edit");
    expect(req!.pattern).toBe("crop");
  });
});
