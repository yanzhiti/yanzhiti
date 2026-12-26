import { describe, it, expect, vi, afterEach } from "vitest";
import type { IAgentScopeRuntimeWebUIMessage } from "./types";
import {
  buildMarkdownDoc,
  collectExportEntries,
  downloadMarkdownFile,
  extractParts,
  fenceFor,
  formatTimeDefault,
  makeExportFilename,
  sanitizeFilename,
  type ExportLabels,
} from "./exportMarkdown";

const labels: ExportLabels = {
  user: "用户",
  assistant: "助手",
  thinking: "思考过程",
  toolCall: "工具调用",
  exportedAt: "导出时间",
  docTitle: "对话记录",
};

function msg(
  id: string,
  role: string,
  cards: Array<{ code: string; data: Record<string, any> }>,
): IAgentScopeRuntimeWebUIMessage {
  return { id, role, cards };
}

const conversation: IAgentScopeRuntimeWebUIMessage[] = [
  msg("u1", "user", [{ code: "UserCard", data: { input: "你好" } }]),
  msg("a1", "assistant", [
    {
      code: "ResponseCard",
      data: { output: "你好，有什么可以帮你？", thought: "用户在打招呼" },
    },
  ]),
  msg("a2", "assistant", [
    {
      code: "ToolCard",
      data: { name: "read_file", input: '{"path":"a.md"}', result: "file body" },
    },
  ]),
];

describe("extractParts", () => {
  it("returns strings as-is", () => {
    expect(extractParts("hi")).toBe("hi");
  });

  it("recurses nested message content", () => {
    expect(
      extractParts([
        { role: "user", type: "message", content: [{ type: "text", text: "你好" }] },
      ]),
    ).toBe("你好");
  });

  it("extracts tool_result output arrays", () => {
    expect(extractParts([{ type: "tool_result", output: [{ text: "ok" }] }])).toBe(
      "ok",
    );
  });

  it("returns empty string for unsupported shapes", () => {
    expect(extractParts(undefined)).toBe("");
    expect(extractParts(42 as any)).toBe("");
  });
});

describe("collectExportEntries", () => {
  it("normalizes user / assistant / tool cards", () => {
    const entries = collectExportEntries(conversation);
    expect(entries).toHaveLength(3);
    expect(entries[0]).toMatchObject({ role: "user", text: "你好" });
    expect(entries[1].role).toBe("assistant");
    expect(entries[1].text).toBe("你好，有什么可以帮你？");
    expect(entries[1].thinking).toBe("用户在打招呼");
    expect(entries[2].tools[0]).toMatchObject({ name: "read_file" });
    expect(entries[2].tools[0].body).toContain('"path": "a.md"');
    expect(entries[2].tools[0].body).toContain("file body");
  });

  it("detects user role from card code even when role field is odd", () => {
    const entries = collectExportEntries([
      msg("x", "unknown", [{ code: "UserCard", data: { input: "嗨" } }]),
    ]);
    expect(entries[0].role).toBe("user");
  });

  it("drops empty messages", () => {
    expect(
      collectExportEntries([msg("e", "assistant", [{ code: "ResponseCard", data: {} }])]),
    ).toHaveLength(0);
  });

  it("honors includeThinking / includeTools switches", () => {
    const [assistant] = collectExportEntries([conversation[1]], {
      includeThinking: false,
    });
    expect(assistant.thinking).toBeUndefined();
    const withoutTools = collectExportEntries([conversation[2]], {
      includeTools: false,
    });
    expect(withoutTools).toHaveLength(0);
  });
});

describe("fenceFor", () => {
  it("never collides with backticks inside the content", () => {
    expect(fenceFor("plain")).toBe("```");
    expect(fenceFor("a ``` b").length).toBe(4);
    expect(fenceFor("a ```` b").length).toBe(5);
  });
});

describe("buildMarkdownDoc", () => {
  it("renders title, export time, roles and content", () => {
    const doc = buildMarkdownDoc(conversation, {
      title: "我的会话",
      labels,
      exportedAt: new Date(2026, 8, 13, 7, 52),
    });
    expect(doc.startsWith("# 我的会话\n")).toBe(true);
    expect(doc).toContain("> 导出时间：2026-09-13 07:52");
    expect(doc).toContain("## 👤 用户");
    expect(doc).toContain("## 🤖 助手");
    expect(doc).toContain("你好，有什么可以帮你？");
    expect(doc).toContain("<summary>思考过程</summary>");
    expect(doc).toContain("**工具调用：read_file**");
    expect(doc.endsWith("\n")).toBe(true);
  });

  it("falls back to the default doc title", () => {
    const doc = buildMarkdownDoc([], { labels });
    expect(doc.trim()).toBe("# 对话记录");
  });

  it("omits the time line when exportedAt is absent", () => {
    const doc = buildMarkdownDoc(conversation, { labels });
    expect(doc).not.toContain("导出时间");
  });

  it("does not let content backticks break the fenced block", () => {
    const doc = buildMarkdownDoc(
      [
        msg("a", "assistant", [
          { code: "ResponseCard", data: { output: "```js\nx\n```" } },
        ]),
      ],
      { labels },
    );
    // 正文原样保留（未加围栏），因此不会出现三反引号包裹正文
    expect(doc).toContain("```js\nx\n```");
  });

  it("uses a longer fence for thinking blocks containing fences", () => {
    const doc = buildMarkdownDoc(
      [
        msg("a", "assistant", [
          { code: "ResponseCard", data: { output: "ok", thought: "```inner```" } },
        ]),
      ],
      { labels },
    );
    expect(doc).toContain("````\n```inner```\n````");
  });

  it("supports a custom time formatter", () => {
    const doc = buildMarkdownDoc([], {
      labels,
      exportedAt: 0,
      formatTime: () => "T0",
    });
    expect(doc).toContain("> 导出时间：T0");
  });

  it("ignores an invalid date", () => {
    const doc = buildMarkdownDoc([], { labels, exportedAt: new Date("nope") });
    expect(doc).not.toContain("导出时间");
  });
});

describe("sanitizeFilename / makeExportFilename", () => {
  it("strips path separators and reserved characters", () => {
    // 保留字符先替换为空格，再统一折叠为 `-`
    expect(sanitizeFilename('a/b\\c:d*e?f"g<h>i|j')).toBe("a-b-c-d-e-f-g-h-i-j");
  });

  it("collapses whitespace and trims dots/dashes", () => {
    expect(sanitizeFilename("  ..我的  会话.. ")).toBe("我的-会话");
  });

  it("drops control characters and caps length", () => {
    expect(sanitizeFilename("a\u0000b\u001fc")).toBe("abc");
    expect(sanitizeFilename("x".repeat(200)).length).toBe(80);
  });

  it("falls back when nothing remains", () => {
    expect(sanitizeFilename("///", "chat")).toBe("chat");
    expect(sanitizeFilename(undefined as any)).toBe("conversation");
  });

  it("builds a timestamped filename", () => {
    const name = makeExportFilename("我的会话", new Date(2026, 8, 13, 7, 5));
    expect(name).toBe("我的会话-20260913-0705.md");
  });

  it("builds a fallback filename when the session has no name", () => {
    expect(makeExportFilename(undefined, new Date(2026, 0, 2, 3, 4), "chat")).toBe(
      "chat-20260102-0304.md",
    );
  });
});

describe("formatTimeDefault", () => {
  it("formats as YYYY-MM-DD HH:mm with zero padding", () => {
    expect(formatTimeDefault(new Date(2026, 0, 2, 3, 4))).toBe("2026-01-02 03:04");
  });
});

describe("downloadMarkdownFile", () => {
  const original = (URL as any).createObjectURL;

  afterEach(() => {
    (URL as any).createObjectURL = original;
    vi.restoreAllMocks();
  });

  it("returns false when blob URLs are unavailable", () => {
    (URL as any).createObjectURL = undefined;
    expect(downloadMarkdownFile("a.md", "x")).toBe(false);
  });

  it("clicks a download link when supported", () => {
    (URL as any).createObjectURL = () => "blob:mock";
    (URL as any).revokeObjectURL = () => {};
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    expect(downloadMarkdownFile("a.md", "# hi")).toBe(true);
    expect(click).toHaveBeenCalledTimes(1);
  });
});
