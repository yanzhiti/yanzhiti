/**
 * 行为规范：messageConverters 纯函数单元测试
 *
 * 这些测试锁定 src/pages/Chat/sessionApi/messageConverters.ts 中
 * 后端扁平消息 → 卡片式 UI 格式 的转换行为。任何拆分/重构都不得
 * 改变这些纯函数的输入/输出契约。
 */
import { describe, it, expect, vi } from "vitest";

// Mock toDisplayUrl 为透传，便于断言 URL 字段被正确传递。
vi.mock("@/pages/Chat/utils", () => ({
  toDisplayUrl: (s: string | undefined): string => s ?? "",
}));

import {
  generateId,
  parseTimestamp,
  extractTextFromContent,
  resolveContentItemUrl,
  contentToRequestParts,
  normalizeOutputMessageContent,
  toOutputMessage,
  buildUserCard,
  buildResponseCard,
  buildSummaryCard,
  convertMessages,
  chatSpecToSession,
} from "../messageConverters";
import type { Message, ChatSpec } from "@/api";

// ---------------------------------------------------------------------------
// generateId
// ---------------------------------------------------------------------------
describe("generateId", () => {
  it("returns a non-empty string", () => {
    const id = generateId();
    expect(typeof id).toBe("string");
    expect(id.length).toBeGreaterThan(0);
  });

  it("returns unique values on successive calls", () => {
    const ids = new Set([generateId(), generateId(), generateId()]);
    expect(ids.size).toBe(3);
  });
});

// ---------------------------------------------------------------------------
// parseTimestamp
// ---------------------------------------------------------------------------
describe("parseTimestamp", () => {
  it("parses valid timestamp string to unix seconds", () => {
    const ts = "2026-05-27 10:44:53.362";
    const expected = Math.floor(
      new Date("2026-05-27T10:44:53.362").getTime() / 1000,
    );
    expect(parseTimestamp({ metadata: { timestamp: ts } })).toBe(expected);
  });

  it("returns 0 when timestamp is not a string", () => {
    expect(parseTimestamp({ metadata: { timestamp: 123 } })).toBe(0);
    expect(parseTimestamp({ metadata: { timestamp: null } })).toBe(0);
  });

  it("returns 0 when metadata is missing or null", () => {
    expect(parseTimestamp({})).toBe(0);
    expect(parseTimestamp({ metadata: null })).toBe(0);
  });

  it("returns 0 for invalid date string", () => {
    expect(parseTimestamp({ metadata: { timestamp: "not-a-date" } })).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// extractTextFromContent
// ---------------------------------------------------------------------------
describe("extractTextFromContent", () => {
  it("returns string content as-is", () => {
    expect(extractTextFromContent("hello")).toBe("hello");
  });

  it("extracts and joins text items from array with newline", () => {
    expect(
      extractTextFromContent([
        { type: "text", text: "a" },
        { type: "image", image_url: "x" },
        { type: "text", text: "b" },
      ]),
    ).toBe("a\nb");
  });

  it("returns empty string for array with no text items", () => {
    expect(extractTextFromContent([{ type: "image", image_url: "x" }])).toBe(
      "",
    );
  });

  it("converts non-array non-string to string (falsy → empty)", () => {
    expect(extractTextFromContent(42)).toBe("42");
    expect(extractTextFromContent(null)).toBe("");
    expect(extractTextFromContent(undefined)).toBe("");
  });
});

// ---------------------------------------------------------------------------
// resolveContentItemUrl
// ---------------------------------------------------------------------------
describe("resolveContentItemUrl", () => {
  it("processes image image_url via toDisplayUrl", () => {
    const r = resolveContentItemUrl({ type: "image", image_url: "/foo.png" });
    expect(r.type).toBe("image");
    expect(r.image_url).toBe("/foo.png");
  });

  it("processes audio data via toDisplayUrl", () => {
    const r = resolveContentItemUrl({ type: "audio", data: "/foo.wav" });
    expect(r.data).toBe("/foo.wav");
  });

  it("processes video video_url via toDisplayUrl", () => {
    const r = resolveContentItemUrl({ type: "video", video_url: "/foo.mp4" });
    expect(r.video_url).toBe("/foo.mp4");
  });

  it("processes file file_url and sets file_name from filename", () => {
    const r = resolveContentItemUrl({
      type: "file",
      file_url: "/foo.pdf",
      filename: "doc.pdf",
    });
    expect(r.file_url).toBe("/foo.pdf");
    expect(r.file_name).toBe("doc.pdf");
  });

  it("falls back to file_id when file_url missing and defaults file_name", () => {
    const r = resolveContentItemUrl({ type: "file", file_id: "/bar.txt" });
    expect(r.file_url).toBe("/bar.txt");
    expect(r.file_name).toBe("file");
  });

  it("passes through unknown types unchanged", () => {
    const r = resolveContentItemUrl({ type: "text", text: "hi" });
    expect(r).toEqual({ type: "text", text: "hi" });
  });
});

// ---------------------------------------------------------------------------
// contentToRequestParts
// ---------------------------------------------------------------------------
describe("contentToRequestParts", () => {
  it("wraps string into single text part with status created", () => {
    expect(contentToRequestParts("hi")).toEqual([
      { type: "text", text: "hi", status: "created" },
    ]);
  });

  it("maps array items adding status created", () => {
    const parts = contentToRequestParts([
      { type: "text", text: "a" },
      { type: "image", image_url: "/x" },
    ]);
    expect(parts).toHaveLength(2);
    expect(parts[0]).toMatchObject({ type: "text", text: "a", status: "created" });
    expect(parts[1]).toMatchObject({ type: "image", status: "created" });
  });

  it("returns single empty text part for empty array", () => {
    expect(contentToRequestParts([])).toEqual([
      { type: "text", text: "", status: "created" },
    ]);
  });

  it("stringifies non-array non-string content", () => {
    expect(contentToRequestParts(42)).toEqual([
      { type: "text", text: "42", status: "created" },
    ]);
  });
});

// ---------------------------------------------------------------------------
// normalizeOutputMessageContent
// ---------------------------------------------------------------------------
describe("normalizeOutputMessageContent", () => {
  it("strips channel-thought tags from string and trims", () => {
    expect(
      normalizeOutputMessageContent(
        "hello <channel-thought>secret</channel-thought> world",
      ),
    ).toBe("hello  world");
  });

  it("strips channel-thought from text items in array", () => {
    const r = normalizeOutputMessageContent([
      { type: "text", text: "a<channel-thought>x</channel-thought>b" },
    ]) as Array<{ type: string; text?: string }>;
    expect(r[0].text).toBe("ab");
  });

  it("adds file_name to file items from filename", () => {
    const r = normalizeOutputMessageContent([
      { type: "file", file_url: "/x", filename: "x.pdf" },
    ]) as Array<{ type: string; file_name?: string }>;
    expect(r[0].file_name).toBe("x.pdf");
  });

  it("defaults file_name to 'file' when missing", () => {
    const r = normalizeOutputMessageContent([
      { type: "file", file_url: "/y" },
    ]) as Array<{ type: string; file_name?: string }>;
    expect(r[0].file_name).toBe("file");
  });

  it("passes through other item types unchanged", () => {
    const r = normalizeOutputMessageContent([
      { type: "image", image_url: "/x" },
    ]) as Array<{ type: string; image_url?: string }>;
    expect(r[0]).toEqual({ type: "image", image_url: "/x" });
  });

  it("passes through non-array non-string unchanged", () => {
    expect(normalizeOutputMessageContent(42)).toBe(42);
  });

  it("strips <system-hint> tags from string content", () => {
    expect(
      normalizeOutputMessageContent(
        "hello <system-hint>do something</system-hint> world",
      ),
    ).toBe("hello  world");
  });

  it("strips <previous-assistant-tail> tags from string content", () => {
    expect(
      normalizeOutputMessageContent(
        "text <previous-assistant-tail>1, 2, 3</previous-assistant-tail> end",
      ),
    ).toBe("text  end");
  });

  it("strips all internal tags together", () => {
    const input =
      "<system-hint>hint</system-hint> visible " +
      "<channel-thought>thought</channel-thought> " +
      "<previous-assistant-tail>tail</previous-assistant-tail>";
    expect(normalizeOutputMessageContent(input)).toBe("visible");
  });

  it("strips internal tags from text items in array", () => {
    const r = normalizeOutputMessageContent([
      {
        type: "text",
        text: "a<system-hint>x</system-hint>b<previous-assistant-tail>y</previous-assistant-tail>c",
      },
    ]) as Array<{ type: string; text?: string }>;
    expect(r[0].text).toBe("abc");
  });
});

// ---------------------------------------------------------------------------
// toOutputMessage
// ---------------------------------------------------------------------------
describe("toOutputMessage", () => {
  it("maps plugin_call_output + system role to tool", () => {
    const msg = {
      id: "1",
      type: "plugin_call_output",
      role: "system",
      content: "x",
    } as Message;
    expect(toOutputMessage(msg).role).toBe("tool");
  });

  it("preserves role for non-plugin-call-output messages", () => {
    const msg = {
      id: "1",
      type: "text",
      role: "assistant",
      content: "x",
    } as Message;
    expect(toOutputMessage(msg).role).toBe("assistant");
  });

  it("preserves system role when type is not plugin_call_output", () => {
    const msg = {
      id: "1",
      type: "text",
      role: "system",
      content: "x",
    } as Message;
    expect(toOutputMessage(msg).role).toBe("system");
  });

  it("defaults to assistant when role is null", () => {
    const msg = { id: "1", type: "text", role: null, content: "x" } as Message;
    expect(toOutputMessage(msg).role).toBe("assistant");
  });

  it("sets metadata to null when missing", () => {
    const msg = { id: "1", role: "assistant", content: "x" } as Message;
    expect(toOutputMessage(msg).metadata).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// buildUserCard
// ---------------------------------------------------------------------------
describe("buildUserCard", () => {
  it("builds a user card with AgentScopeRuntimeRequestCard", () => {
    const msg = { id: "u1", role: "user", content: "hello" } as Message;
    const card = buildUserCard(msg);
    expect(card.role).toBe("user");
    expect(card.id).toBe("u1");
    expect(card.cards).toHaveLength(1);
    expect(card.cards?.[0].code).toBe("AgentScopeRuntimeRequestCard");
    const input = card.cards?.[0].data?.input;
    expect(input).toHaveLength(1);
    expect(input?.[0].role).toBe("user");
    expect(input?.[0].content).toEqual([
      { type: "text", text: "hello", status: "created" },
    ]);
  });

  it("generates an id when msg.id is missing", () => {
    const card = buildUserCard({ role: "user", content: "hi" } as Message);
    expect(typeof card.id).toBe("string");
    expect(card.id.length).toBeGreaterThan(0);
  });
});

// ---------------------------------------------------------------------------
// buildResponseCard
// ---------------------------------------------------------------------------
describe("buildResponseCard", () => {
  it("builds an assistant response card with CARD_RESPONSE and finished status", () => {
    const msg: Message = {
      id: "a1",
      role: "assistant",
      content: "hi",
      metadata: { timestamp: "2026-05-27 10:44:53.362" },
    } as Message;
    const card = buildResponseCard([toOutputMessage(msg)]);
    expect(card.role).toBe("assistant");
    expect(card.msgStatus).toBe("finished");
    expect(card.cards).toHaveLength(1);
    expect(card.cards?.[0].code).toBe("AgentScopeRuntimeResponseCard");
    const data = card.cards![0].data;
    expect(data.object).toBe("response");
    expect(data.status).toBe("completed");
    expect(data.error).toBeNull();
    expect(data.usage).toBeNull();
    expect(Array.isArray(data.output)).toBe(true);
    expect(data.output).toHaveLength(1);
  });

  it("normalizes output message content (strips channel-thought)", () => {
    const msg: Message = {
      id: "a1",
      role: "assistant",
      content: "a<channel-thought>x</channel-thought>b",
    } as Message;
    const card = buildResponseCard([toOutputMessage(msg)]);
    expect(card.cards?.[0].data?.output?.[0].content).toBe("ab");
  });
});

// ---------------------------------------------------------------------------
// buildSummaryCard
// ---------------------------------------------------------------------------
describe("buildSummaryCard", () => {
  it("builds a response card wrapping the summary text", () => {
    const card = buildSummaryCard("earlier context summary");
    expect(card.role).toBe("assistant");
    expect(card.msgStatus).toBe("finished");
    expect(card.cards?.[0].code).toBe("AgentScopeRuntimeResponseCard");
    expect(card.cards?.[0].data?.output?.[0].content).toBe(
      "earlier context summary",
    );
  });
});

// ---------------------------------------------------------------------------
// convertMessages
// ---------------------------------------------------------------------------
describe("convertMessages", () => {
  it("prepends summary card when compressedSummary provided", () => {
    const result = convertMessages([], "summary text");
    expect(result).toHaveLength(1);
    expect(result[0].role).toBe("assistant");
    expect(result[0].cards?.[0].code).toBe("AgentScopeRuntimeResponseCard");
  });

  it("does not prepend summary card when compressedSummary is empty/whitespace", () => {
    expect(convertMessages([], "")).toHaveLength(0);
    expect(convertMessages([], "   ")).toHaveLength(0);
  });

  it("emits one user card per user message", () => {
    const msgs: Message[] = [
      { id: "u1", role: "user", content: "q1" } as Message,
      { id: "u2", role: "user", content: "q2" } as Message,
    ];
    const result = convertMessages(msgs);
    expect(result).toHaveLength(2);
    expect(result[0].role).toBe("user");
    expect(result[0].id).toBe("u1");
    expect(result[1].role).toBe("user");
    expect(result[1].id).toBe("u2");
  });

  it("groups consecutive non-user messages into one response card", () => {
    const msgs: Message[] = [
      { id: "u1", role: "user", content: "q" } as Message,
      { id: "a1", role: "assistant", content: "r1" } as Message,
      { id: "a2", role: "assistant", content: "r2" } as Message,
    ];
    const result = convertMessages(msgs);
    expect(result).toHaveLength(2);
    expect(result[0].role).toBe("user");
    expect(result[1].role).toBe("assistant");
    expect(result[1].cards?.[0].data?.output).toHaveLength(2);
  });

  it("handles mixed user and assistant sequences", () => {
    const msgs: Message[] = [
      { id: "u1", role: "user", content: "q1" } as Message,
      { id: "a1", role: "assistant", content: "r1" } as Message,
      { id: "u2", role: "user", content: "q2" } as Message,
      { id: "a2", role: "assistant", content: "r2" } as Message,
    ];
    const result = convertMessages(msgs);
    expect(result).toHaveLength(4);
    expect(result.map((m) => m.role)).toEqual([
      "user",
      "assistant",
      "user",
      "assistant",
    ]);
  });

  it("groups leading non-user messages (no user before them)", () => {
    const msgs: Message[] = [
      { id: "a1", role: "assistant", content: "r1" } as Message,
    ];
    const result = convertMessages(msgs);
    expect(result).toHaveLength(1);
    expect(result[0].role).toBe("assistant");
  });
});

// ---------------------------------------------------------------------------
// chatSpecToSession
// ---------------------------------------------------------------------------
describe("chatSpecToSession", () => {
  it("maps ChatSpec fields to ExtendedSession shape", () => {
    const chat: ChatSpec = {
      id: "uuid-1",
      name: "My Chat",
      session_id: "console:default",
      user_id: "default",
      channel: "console",
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-02T00:00:00Z",
      meta: { foo: "bar" },
      status: "idle",
      pinned: true,
    };
    const session = chatSpecToSession(chat);
    expect(session.id).toBe("uuid-1");
    expect(session.name).toBe("My Chat");
    expect(session.sessionId).toBe("console:default");
    expect(session.userId).toBe("default");
    expect(session.channel).toBe("console");
    expect(session.messages).toEqual([]);
    expect(session.meta).toEqual({ foo: "bar" });
    expect(session.status).toBe("idle");
    expect(session.pinned).toBe(true);
  });

  it("defaults name to DEFAULT_SESSION_NAME when empty", () => {
    const session = chatSpecToSession({
      id: "x",
      name: "",
      session_id: "s",
      user_id: "u",
      channel: "c",
      created_at: "",
      updated_at: "",
      meta: {},
      status: "running",
      pinned: false,
    });
    expect(session.name).toBe("New Chat");
  });

  it("defaults status to idle and pinned to false when undefined", () => {
    const session = chatSpecToSession({
      id: "x",
      name: "n",
      session_id: "s",
      user_id: "u",
      channel: "c",
      created_at: "",
      updated_at: "",
      meta: {},
      status: undefined as unknown as string,
      pinned: undefined as unknown as boolean,
    });
    expect(session.status).toBe("idle");
    expect(session.pinned).toBe(false);
  });

  it("defaults meta to {} when null", () => {
    const session = chatSpecToSession({
      id: "x",
      name: "n",
      session_id: "s",
      user_id: "u",
      channel: "c",
      created_at: "",
      updated_at: "",
      meta: null as unknown as Record<string, unknown>,
      status: "idle",
      pinned: false,
    });
    expect(session.meta).toEqual({});
  });

  it("defaults createdAt to null when missing", () => {
    const session = chatSpecToSession({
      id: "x",
      name: "n",
      session_id: "s",
      user_id: "u",
      channel: "c",
      created_at: null as unknown as string,
      updated_at: "",
      meta: {},
      status: "idle",
      pinned: false,
    });
    expect(session.createdAt).toBeNull();
  });
});
