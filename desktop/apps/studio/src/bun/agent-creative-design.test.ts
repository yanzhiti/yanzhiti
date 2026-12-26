import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import sharp from "sharp";

import { buildCreativeDesignTools, designSpec, textOverlaySvg } from "./agent-creative-design";
import { permissionRequestForTool } from "./permissions";
import { rmTree } from "./test-support/rm-tree";
import type { BuiltTool, ToolContext } from "./agent-tools";

let workspace: string;
let ctx: ToolContext;
let tool: BuiltTool;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

beforeAll(async () => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-creative-"));
  ctx = { workspace, allowShell: true } as ToolContext;
  tool = buildCreativeDesignTools(ctx)[0]!;
  const png = await sharp({
    create: {
      width: 400,
      height: 400,
      channels: 3,
      background: { r: 40, g: 80, b: 160 },
    },
  })
    .png()
    .toBuffer();
  writeFileSync(path.join(workspace, "base.png"), png);
});

afterAll(async () => {
  await rmTree(workspace);
});

describe("creative_design 工具（海报/套图）", () => {
  test("注册了 creative_design 工具", () => {
    expect(tool.name).toBe("creative_design");
  });

  test("designSpec 产出尺寸、配色与生图 prompt", () => {
    const spec = designSpec({
      template: "story",
      palette: "bold",
      title: "新品",
      subject: "手机",
    });
    expect(spec.size).toEqual({ width: 1080, height: 1920 });
    expect(spec.imagePrompt).toContain("手机");
    expect(spec.palette.accent).toBe("#FBBF24");
  });

  test("文字层 SVG 转义且含标题/CTA", () => {
    const spec = designSpec({
      template: "social_post",
      palette: "warm",
      title: "<img src=x>",
      cta: "立即购买",
      subject: "x",
    });
    const svg = textOverlaySvg(
      spec.size,
      spec.palette,
      { title: "<img src=x>", cta: "立即购买" },
      "bottom",
    );
    expect(svg).toContain("&lt;img");
    expect(svg).not.toContain("<img");
    expect(svg).toContain("立即购买");
  });

  test("spec 缺 subject 时拒绝", async () => {
    const r = await tool.execute("t1", { action: "spec" }, undefined);
    expect(textOf(r)).toContain("subject");
  });

  test("compose 真合成 PNG 且尺寸符合模板", async () => {
    const r = await tool.execute(
      "t2",
      {
        action: "compose",
        template: "social_post",
        palette: "cool",
        image: "base.png",
        title: "新品上市",
        subtitle: "限时优惠",
        cta: "立即购买",
        output: "post.png",
      },
      undefined,
    );
    expect(textOf(r)).toContain("已生成设计图");
    const meta = await sharp(path.join(workspace, "post.png")).metadata();
    expect(meta.width).toBe(1080);
    expect(meta.height).toBe(1080);
    expect(meta.format).toBe("png");
  });

  test("variants 按多比例输出套图", async () => {
    const r = await tool.execute(
      "t3",
      {
        action: "variants",
        image: "base.png",
        title: "新品上市",
        ratios: ["1:1", "9:16"],
        output: "campaign",
      },
      undefined,
    );
    expect(textOf(r)).toContain("已生成套图 2 张");
    const m1 = await sharp(path.join(workspace, "campaign", "1x1.png")).metadata();
    const m2 = await sharp(path.join(workspace, "campaign", "9x16.png")).metadata();
    expect(m1.width).toBe(1080);
    expect(m2.height).toBe(1920);
  });

  test("底图不存在 / 输出格式错误时拒绝", async () => {
    expect(
      textOf(
        await tool.execute(
          "t4",
          {
            action: "compose",
            image: "none.png",
            title: "x",
            output: "a.png",
          },
          undefined,
        ),
      ),
    ).toContain("底图不存在");
    expect(
      textOf(
        await tool.execute(
          "t5",
          {
            action: "compose",
            image: "base.png",
            title: "x",
            output: "a.jpg",
          },
          undefined,
        ),
      ),
    ).toContain(".png");
  });

  test("权限：spec 免授权，compose 走 edit", () => {
    expect(
      permissionRequestForTool({
        toolCallId: "t6",
        toolName: "creative_design",
        args: { action: "spec", subject: "手机" },
        workspace,
      } as never),
    ).toBeNull();

    const req = permissionRequestForTool({
      toolCallId: "t7",
      toolName: "creative_design",
      args: { action: "compose", output: "post.png" },
      workspace,
    } as never)!;
    expect(req.permission).toBe("edit");
  });
});
