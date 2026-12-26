/**
 * computer_control / image_metadata 工具测试。
 *
 * 刻意不执行真实键鼠动作（会移动用户的鼠标）：只测 action 校验、
 * 参数缺失路径、权限映射、工具注册——这些都在 simulateInput 之前返回。
 * 真实点击/键入链路由 CommandCenter 端到端使用验证。
 */
import { describe, expect, test } from "bun:test";

import { buildComputerControlTools } from "./agent-computer-control";
import { buildImageMetadataTools } from "./agent-image-metadata";
import { permissionRequestForTool, UNGATED_TOOLS } from "./permissions";

function textOf(res: { content: Array<{ type: string; text?: string }> }): string {
  return res.content.map((c) => (c.type === "text" ? (c.text ?? "") : "")).join("\n");
}

describe("computer_control", () => {
  const tool = buildComputerControlTools({
    workspace: process.cwd(),
    allowShell: true,
  } as never)[0]!;

  test("已注册进工具集", () => {
    expect(tool.name).toBe("computer_control");
  });

  test("未知 action 被拒绝", async () => {
    const out = await tool.execute("t1", { action: "dance" }, undefined);
    expect(textOf(out)).toContain("未知 action");
  });

  test("缺 action 被拒绝", async () => {
    const out = await tool.execute("t1", {}, undefined);
    expect(textOf(out)).toContain("action");
  });

  test("click 缺坐标被拒绝", async () => {
    const out = await tool.execute("t1", { action: "click" }, undefined);
    expect(textOf(out)).toContain("x/y");
  });

  test("type 缺文本被拒绝", async () => {
    const out = await tool.execute("t1", { action: "type" }, undefined);
    expect(textOf(out)).toContain("text");
  });

  test("type 超长文本被拒绝", async () => {
    const out = await tool.execute("t1", { action: "type", text: "a".repeat(2001) }, undefined);
    expect(textOf(out)).toContain("2000");
  });

  test("key 缺键名被拒绝", async () => {
    const out = await tool.execute("t1", { action: "key" }, undefined);
    expect(textOf(out)).toContain("key");
  });

  test("scroll 缺 deltaY 被拒绝", async () => {
    const out = await tool.execute("t1", { action: "scroll" }, undefined);
    expect(textOf(out)).toContain("deltaY");
  });

  test("权限映射到 desktop 类别", () => {
    expect(UNGATED_TOOLS.has("computer_control")).toBe(false);
    const req = permissionRequestForTool({
      toolName: "computer_control",
      args: { action: "click", x: 100, y: 200 },
      workspace: process.cwd(),
    } as never);
    expect(req?.permission).toBe("desktop");
    expect(req?.pattern).toBe("click");
    expect(req?.title).toContain("键鼠");
  });
});

describe("image_metadata", () => {
  const tool = buildImageMetadataTools({ workspace: process.cwd(), allowShell: true } as never)[0]!;

  test("已注册进工具集", () => {
    expect(tool.name).toBe("image_metadata");
  });

  test("缺 path 被拒绝", async () => {
    const out = await tool.execute("t1", {}, undefined);
    expect(textOf(out)).toContain("path");
  });

  test("文件不存在被拒绝", async () => {
    const out = await tool.execute("t1", { path: "no/such/image.png" }, undefined);
    expect(textOf(out)).toContain("不存在");
  });

  test("真实读取一张生成图的元信息", async () => {
    // 用Sharp 在临时目录生成 3x2 PNG 再读回，证明链路真实可用
    const path = await import("node:path");
    const os = await import("node:os");
    const fs = await import("node:fs");
    const sharp = (await import("sharp")).default;
    const file = path.join(os.tmpdir(), `yz-meta-test-${Date.now()}.png`);
    await sharp({ create: { width: 3, height: 2, channels: 3, background: "#102030" } })
      .png()
      .toFile(file);
    // 工具限定工作区内路径，临时文件放 cwd 下再删
    const rel = `yz-meta-test-${Date.now()}.png`;
    fs.copyFileSync(file, path.join(process.cwd(), rel));
    try {
      const out = await tool.execute("t1", { path: rel }, undefined);
      const txt = textOf(out);
      expect(txt).toContain("3×2");
      expect(txt).toContain("png");
    } finally {
      fs.rmSync(path.join(process.cwd(), rel), { force: true });
      fs.rmSync(file, { force: true });
    }
  });

  test("权限按 read 类工具处理（工作区内免弹窗）", () => {
    const req = permissionRequestForTool({
      toolName: "image_metadata",
      args: { path: "a.png" },
      workspace: process.cwd(),
    } as never);
    expect(req).toBeNull();
  });
});
