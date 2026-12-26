import { describe, expect, test } from "bun:test";
import { extractNotesJson, renderNotesMarkdown } from "./agent-meeting-notes";
import { buildMeetingNotesTools } from "./agent-meeting-notes";
import { permissionRequestForTool } from "./permissions";
import type { ToolContext } from "./agent-tools";

const ctx = { workspace: process.cwd(), allowShell: true } as ToolContext;

describe("会议纪要工具链（真功能）", () => {
  test("工具已注册", () => {
    const tools = buildMeetingNotesTools(ctx);
    expect(tools.map((t) => t.name)).toContain("generate_meeting_notes");
  });

  test("JSON 抽取容忍代码块包裹与前后文字", () => {
    const raw =
      '以下是结果：\n```json\n{"summary":"测试摘要","todos":[{"title":"做件事"}]}\n```\n完毕';
    const notes = extractNotesJson(raw);
    expect(notes.summary).toBe("测试摘要");
    expect(notes.todos?.[0]?.title).toBe("做件事");
  });

  test("JSON 抽取失败时抛错", () => {
    expect(() => extractNotesJson("不是 JSON")).toThrow();
  });

  test("Markdown 含五段式与依据", () => {
    const md = renderNotesMarkdown(
      {
        summary: "摘要内容",
        decisions: [{ text: "决定了A", basis: "原话A" }],
        todos: [{ title: "做事", assignee: "李四", due: "周五", basis: "原话B" }],
        risks: ["风险1"],
        openQuestions: ["待确认1"],
      },
      { topic: "评审会", date: "2026-11-23", source: "a.m4a" },
    );
    for (const sect of ["## 摘要", "## 决议", "## 待办", "## 风险与阻塞", "## 待确认"]) {
      expect(md).toContain(sect);
    }
    expect(md).toContain("依据：原话A");
    expect(md).toContain("| 做事 | 李四 | 周五 | 原话B |");
  });

  test("缺少输入时给出明确指引", async () => {
    const tool = buildMeetingNotesTools(ctx)[0]!;
    const out = await tool.execute("t1", {}, undefined);
    const txt = out.content.map((c) => ("text" in c ? c.text : "")).join("\n");
    expect(txt).toContain("transcript");
    expect(txt).toContain("audio");
  });

  test("权限翻译为 media", () => {
    const req = permissionRequestForTool({
      toolCallId: "t1",
      toolName: "generate_meeting_notes",
      args: { topic: "周会" },
    } as never)!;
    expect(req.permission).toBe("media");
  });
});
