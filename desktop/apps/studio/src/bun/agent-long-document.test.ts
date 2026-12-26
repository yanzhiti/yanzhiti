import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import {
  buildLongDocumentTools,
  chapterDigest,
  extractOutlineJson,
  renderFullMarkdown,
  type LongDocState,
} from "./agent-long-document";
import { permissionRequestForTool } from "./permissions";
import { rmTree } from "./test-support/rm-tree";
import type { BuiltTool, ToolContext } from "./agent-tools";

let workspace: string;
let ctx: ToolContext;
let tool: BuiltTool;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

beforeAll(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-longdoc-"));
  ctx = { workspace, allowShell: true } as ToolContext;
  tool = buildLongDocumentTools(ctx)[0]!;
});

afterAll(async () => {
  await rmTree(workspace);
});

describe("long_document 工具（分章长文档）", () => {
  test("注册了 long_document 工具", () => {
    expect(tool.name).toBe("long_document");
  });

  test("大纲 JSON 抽取容忍代码块与前后文字", () => {
    const raw =
      '```json\n{"chapters":[{"title":"第一章","summary":"开篇"},{"title":"第二章"}]}\n```';
    const chapters = extractOutlineJson(raw);
    expect(chapters.length).toBe(2);
    expect(chapters[0]!.title).toBe("第一章");
    expect(chapters[1]!.summary).toBe("");
  });

  test("大纲 JSON 非法时抛错", () => {
    expect(() => extractOutlineJson("不是 JSON")).toThrow();
    expect(() => extractOutlineJson('{"chapters":[]}')).toThrow();
  });

  test("章节摘要去掉 Markdown 标记并截断", () => {
    expect(chapterDigest("## 标题\n\n**重点**内容")).toContain("重点内容");
    expect(chapterDigest("x".repeat(500)).length).toBe(200);
  });

  test("用现成大纲建项目 → status 追踪进度", async () => {
    const r1 = await tool.execute(
      "t1",
      {
        action: "outline",
        project: " handbook ",
        topic: "机器视觉入门",
        chapters: [
          { title: "成像基础", summary: "相机与镜头" },
          { title: "标定", summary: "畸变校正" },
        ],
      },
      undefined,
    );
    expect(textOf(r1)).toContain("大纲已保存");
    expect(textOf(r1)).toContain("成像基础");
    expect(existsSync(path.join(workspace, ".longdoc", "handbook", "state.json"))).toBe(true);

    const r2 = await tool.execute("t2", { action: "status", project: "handbook" }, undefined);
    expect(textOf(r2)).toContain("进度：0/2 章");
  });

  test("缺少大纲时给出指引", async () => {
    const r = await tool.execute("t3", { action: "status", project: "missing" }, undefined);
    expect(textOf(r)).toContain("先执行 action=outline");
  });

  test("章节 index 超范围被拒绝", async () => {
    const r = await tool.execute(
      "t4",
      { action: "chapter", project: "handbook", index: 9 },
      undefined,
    );
    expect(textOf(r)).toContain("index 超出范围");
  });

  test("导出 Markdown 汇总所有章节", async () => {
    const state: LongDocState = {
      topic: "测试书",
      chapters: [{ title: "第一章", summary: "开篇" }],
      written: ["摘要"],
      updatedAt: Date.now(),
    };
    const md = renderFullMarkdown(state, ["## 1. 第一章\n\n正文内容"]);
    expect(md).toContain("# 测试书");
    expect(md).toContain("## 1. 第一章");
    expect(md).toContain("正文内容");

    const r = await tool.execute(
      "t5",
      { action: "export", project: "handbook", format: "md" },
      undefined,
    );
    expect(textOf(r)).toContain("已导出");
    expect(existsSync(path.join(workspace, "handbook.md"))).toBe(true);
  });

  test("导出格式与扩展名不匹配时拒绝", async () => {
    const r = await tool.execute(
      "t6",
      {
        action: "export",
        project: "handbook",
        format: "docx",
        output: "book.md",
      },
      undefined,
    );
    expect(textOf(r)).toContain("需以 .docx 结尾");
  });

  test("权限：大纲/章节免授权，指定路径的导出走 edit", () => {
    expect(
      permissionRequestForTool({
        toolCallId: "t7",
        toolName: "long_document",
        args: { action: "chapter", project: "handbook", index: 1 },
        workspace,
      } as never),
    ).toBeNull();

    const req = permissionRequestForTool({
      toolCallId: "t8",
      toolName: "long_document",
      args: { action: "export", project: "handbook", output: "book.md" },
      workspace,
    } as never)!;
    expect(req.permission).toBe("edit");
  });
});
