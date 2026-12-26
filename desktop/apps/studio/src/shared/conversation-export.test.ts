import { expect, test } from "bun:test";
import type { ChatMessage, Conversation } from "../bun/chat";
import {
  allConversationsFilename,
  allConversationsFilenameJSON,
  conversationFilename,
  conversationFilenameJSON,
  conversationToJSON,
  conversationToMarkdown,
  conversationsToJSON,
  conversationsToMarkdown,
  parseConversationsJSON,
  toExportableAgentEvents,
} from "./conversation-export";

function makeConv(over: Partial<Conversation> = {}): Conversation {
  return {
    id: 1,
    title: "测试对话",
    app: "chat",
    modelId: "gpt-4",
    pinned: 0,
    createdAt: 1730100000000,
    updatedAt: 1730100600000,
    ...over,
  } as Conversation;
}

function makeMsg(over: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: 1,
    conversationId: 1,
    role: "user",
    content: "你好",
    createdAt: 1730100000000,
    ...over,
  } as ChatMessage;
}

test("空对话导出包含元数据头和无消息标记", () => {
  const conv = makeConv();
  const md = conversationToMarkdown(conv, []);
  expect(md).toContain("# 测试对话");
  expect(md).toContain("app: chat");
  expect(md).toContain("model: gpt-4");
  expect(md).toContain("messages: 0");
  expect(md).toContain("_(无消息)_");
});

test("单条 user 消息正确渲染", () => {
  const conv = makeConv();
  const msg = makeMsg({ role: "user", content: "你好世界" });
  const md = conversationToMarkdown(conv, [msg]);
  expect(md).toContain("## 👤 User");
  expect(md).toContain("你好世界");
  expect(md).not.toContain("## 🤖 Assistant");
});

test("user + assistant 对话按顺序渲染", () => {
  const conv = makeConv();
  const msgs = [
    makeMsg({ id: 1, role: "user", content: "问题" }),
    makeMsg({ id: 2, role: "assistant", content: "回答", tokens: 42 }),
  ];
  const md = conversationToMarkdown(conv, msgs);
  const userIdx = md.indexOf("## 👤 User");
  const assistantIdx = md.indexOf("## 🤖 Assistant");
  expect(userIdx).toBeGreaterThan(-1);
  expect(assistantIdx).toBeGreaterThan(userIdx);
  expect(md).toContain("问题");
  expect(md).toContain("回答");
  expect(md).toContain("42 tokens");
});

test("assistant reasoning 渲染为 blockquote", () => {
  const conv = makeConv();
  const msg = makeMsg({
    role: "assistant",
    content: "最终答案",
    reasoning: "让我想想...\n分两步",
  });
  const md = conversationToMarkdown(conv, [msg]);
  expect(md).toContain("> **思考过程**");
  expect(md).toContain("> 让我想想...");
  expect(md).toContain("> 分两步");
  expect(md).toContain("最终答案");
});

test("citations 渲染引用列表", () => {
  const conv = makeConv();
  const msg = makeMsg({
    role: "assistant",
    content: "根据文档[1]",
    citations: [
      { n: 1, kbId: 1, kbName: "知识库A", docId: 2, docName: "文档B", seq: 1, snippet: "引用片段" },
    ],
  });
  const md = conversationToMarkdown(conv, [msg]);
  expect(md).toContain("**引用:**");
  expect(md).toContain("[1]");
  expect(md).toContain("知识库A/文档B");
  expect(md).toContain("引用片段");
});

test("archived 对话包含归档时间", () => {
  const conv = makeConv({ archivedAt: 1730101200000 });
  const md = conversationToMarkdown(conv, []);
  expect(md).toContain("archived:");
});

test("null modelId 显示为 —", () => {
  const conv = makeConv({ modelId: null });
  const md = conversationToMarkdown(conv, []);
  expect(md).toContain("model: —");
});

test("标题中的换行被替换为空格", () => {
  const conv = makeConv({ title: "多行\n标题\r\n测试" });
  const md = conversationToMarkdown(conv, []);
  expect(md).toContain("# 多行 标题 测试");
  expect(md).not.toContain("多行\n标题");
});

test("全量导出包含导出头和对话数", () => {
  const items = [
    { conversation: makeConv({ id: 1, title: "对话一" }), messages: [makeMsg({ content: "a" })] },
    { conversation: makeConv({ id: 2, title: "对话二" }), messages: [makeMsg({ content: "b" })] },
  ];
  const md = conversationsToMarkdown(items);
  expect(md).toContain("衡智 EDA 对话导出");
  expect(md).toContain("Conversations: 2");
  expect(md).toContain("对话一");
  expect(md).toContain("对话二");
});

test("全量导出空列表", () => {
  const md = conversationsToMarkdown([]);
  expect(md).toContain("Conversations: 0");
  expect(md).toContain("_(无对话)_");
});

test("conversationFilename 从标题生成", () => {
  const conv = makeConv({ id: 42, title: "我的对话" });
  const name = conversationFilename(conv);
  expect(name).toBe("我的对话-42.md");
});

test("conversationFilename 处理特殊字符", () => {
  const conv = makeConv({ id: 1, title: "a/b:c?d" });
  const name = conversationFilename(conv);
  expect(name).not.toContain("/");
  expect(name).not.toContain(":");
  expect(name).not.toContain("?");
  expect(name).toMatch(/\.md$/);
});

test("conversationFilename 截断过长标题", () => {
  const longTitle = "很".repeat(100);
  const conv = makeConv({ id: 1, title: longTitle });
  const name = conversationFilename(conv);
  expect(name.length).toBeLessThan(80);
});

test("allConversationsFilename 包含日期", () => {
  const name = allConversationsFilename();
  expect(name).toMatch(/^yanzhiti-conversations-\d{4}-\d{2}-\d{2}\.md$/);
});

test("消息分隔符为 ---", () => {
  const conv = makeConv();
  const msgs = [
    makeMsg({ id: 1, role: "user", content: "a" }),
    makeMsg({ id: 2, role: "assistant", content: "b" }),
  ];
  const md = conversationToMarkdown(conv, msgs);
  expect(md).toContain("\n---\n");
});
test("图片消息在 Markdown 中标注引用路径", () => {
  const conv = makeConv();
  const msg = makeMsg({
    role: "user",
    content: "看这张图",
    images: ["chat/img1.png", "chat/img2.jpg"],
  });
  const md = conversationToMarkdown(conv, [msg]);
  expect(md).toContain("**附件图片:**");
  expect(md).toContain("chat/img1.png");
  expect(md).toContain("chat/img2.jpg");
});

test("无图片消息不显示附件标注", () => {
  const conv = makeConv();
  const msg = makeMsg({ role: "user", content: "纯文本" });
  const md = conversationToMarkdown(conv, [msg]);
  expect(md).not.toContain("**附件图片:**");
});

test("conversationToJSON 输出合法 JSON", () => {
  const conv = makeConv();
  const msgs = [
    makeMsg({ id: 1, role: "user", content: "问题" }),
    makeMsg({ id: 2, role: "assistant", content: "回答", tokens: 42, reasoning: "思考" }),
  ];
  const json = conversationToJSON(conv, msgs);
  const parsed = JSON.parse(json);
  expect(parsed.conversation.title).toBe("测试对话");
  expect(parsed.conversation.app).toBe("chat");
  expect(parsed.messages).toHaveLength(2);
  expect(parsed.messages[0].content).toBe("问题");
  expect(parsed.messages[1].reasoning).toBe("思考");
  expect(parsed.messages[1].tokens).toBe(42);
});

test("conversationToJSON 包含图片字段", () => {
  const conv = makeConv();
  const msg = makeMsg({ role: "user", content: "看图", images: ["chat/img.png"] });
  const json = conversationToJSON(conv, [msg]);
  const parsed = JSON.parse(json);
  expect(parsed.messages[0].images).toEqual(["chat/img.png"]);
});

test("conversationToJSON 包含 citations", () => {
  const conv = makeConv();
  const msg = makeMsg({
    role: "assistant",
    content: "根据[1]",
    citations: [{ n: 1, kbId: 1, kbName: "KB", docId: 2, docName: "DOC", seq: 1, snippet: "s" }],
  });
  const json = conversationToJSON(conv, [msg]);
  const parsed = JSON.parse(json);
  expect(parsed.messages[0].citations).toHaveLength(1);
  expect(parsed.messages[0].citations[0].kbName).toBe("KB");
});

test("conversationsToJSON 输出合法 JSON 含多个对话", () => {
  const items = [
    { conversation: makeConv({ id: 1, title: "A" }), messages: [makeMsg({ content: "a" })] },
    { conversation: makeConv({ id: 2, title: "B" }), messages: [makeMsg({ content: "b" })] },
  ];
  const json = conversationsToJSON(items);
  const parsed = JSON.parse(json);
  expect(parsed.count).toBe(2);
  expect(parsed.conversations).toHaveLength(2);
  expect(parsed.conversations[0].conversation.title).toBe("A");
  expect(parsed.conversations[1].conversation.title).toBe("B");
});

test("conversationsToJSON 空列表", () => {
  const json = conversationsToJSON([]);
  const parsed = JSON.parse(json);
  expect(parsed.count).toBe(0);
  expect(parsed.conversations).toEqual([]);
});

test("conversationFilenameJSON 生成 .json 后缀", () => {
  const conv = makeConv({ id: 42, title: "我的对话" });
  expect(conversationFilenameJSON(conv)).toBe("我的对话-42.json");
});

test("allConversationsFilenameJSON 包含日期和 .json", () => {
  const name = allConversationsFilenameJSON();
  expect(name).toMatch(/^yanzhiti-conversations-\d{4}-\d{2}-\d{2}\.json$/);
});
test("parseConversationsJSON 解析全量导出格式", () => {
  const items = [
    {
      conversation: makeConv({ id: 1, title: "A" }),
      messages: [makeMsg({ role: "user", content: "hi" })],
    },
  ];
  const json = conversationsToJSON(items);
  const result = parseConversationsJSON(json);
  expect(result.ok).toBe(true);
  if (result.ok) {
    expect(result.items).toHaveLength(1);
    expect(result.items[0]!.title).toBe("A");
    expect(result.items[0]!.messages).toHaveLength(1);
    expect(result.items[0]!.messages[0]!.content).toBe("hi");
  }
});

test("parseConversationsJSON 解析单对话格式", () => {
  const conv = makeConv();
  const msgs = [makeMsg({ role: "user", content: "test" })];
  const json = conversationToJSON(conv, msgs);
  const result = parseConversationsJSON(json);
  expect(result.ok).toBe(true);
  if (result.ok) {
    expect(result.items).toHaveLength(1);
    expect(result.items[0]!.messages[0]!.content).toBe("test");
  }
});

test("parseConversationsJSON 无效 JSON 返回错误", () => {
  const result = parseConversationsJSON("not json");
  expect(result.ok).toBe(false);
});

test("parseConversationsJSON 缺少 conversation 字段返回错误", () => {
  const result = parseConversationsJSON(JSON.stringify({ messages: [] }));
  expect(result.ok).toBe(false);
});

test("parseConversationsJSON 无效 role 返回错误", () => {
  const bad = JSON.stringify({
    conversation: { title: "t", app: "chat" },
    messages: [{ role: "system", content: "x" }],
  });
  const result = parseConversationsJSON(bad);
  expect(result.ok).toBe(false);
});

test("parseConversationsJSON 保留 images 和 reasoning", () => {
  const conv = makeConv();
  const msgs = [
    makeMsg({ role: "user", content: "看图", images: ["img1.png"] }),
    makeMsg({ role: "assistant", content: "ok", reasoning: "思考" }),
  ];
  const json = conversationToJSON(conv, msgs);
  const result = parseConversationsJSON(json);
  expect(result.ok).toBe(true);
  if (result.ok) {
    expect(result.items[0]!.messages[0]!.images).toEqual(["img1.png"]);
    expect(result.items[0]!.messages[1]!.reasoning).toBe("思考");
  }
});

test("导出→解析 round-trip 保持数据一致", () => {
  const items = [
    {
      conversation: makeConv({ id: 1, title: "Round Trip", app: "agent", modelId: "gpt-4" }),
      messages: [
        makeMsg({ id: 1, role: "user", content: "问题", images: ["a.png"], tokens: null }),
        makeMsg({ id: 2, role: "assistant", content: "回答", reasoning: "推理", tokens: 100 }),
      ],
    },
  ];
  const json = conversationsToJSON(items);
  const result = parseConversationsJSON(json);
  expect(result.ok).toBe(true);
  if (result.ok) {
    const r = result.items[0]!;
    expect(r.title).toBe("Round Trip");
    expect(r.app).toBe("agent");
    expect(r.modelId).toBe("gpt-4");
    expect(r.messages).toHaveLength(2);
    expect(r.messages[0]!.content).toBe("问题");
    expect(r.messages[0]!.images).toEqual(["a.png"]);
    expect(r.messages[1]!.reasoning).toBe("推理");
    expect(r.messages[1]!.tokens).toBe(100);
  }
});
test("conversationToJSON 包含 agentEvents", () => {
  const conv = makeConv();
  const msgs = [makeMsg({ role: "user", content: "q" })];
  const events = toExportableAgentEvents([
    {
      kind: "tool_start",
      messageId: 2,
      toolName: "bash",
      args: '{"cmd":"ls"}',
      output: null,
      isError: 0,
      subagentId: null,
      toolCallId: "c1",
      createdAt: 1730100000000,
    },
    {
      kind: "tool_end",
      messageId: 2,
      toolName: "bash",
      args: null,
      output: "file.txt",
      isError: 0,
      subagentId: null,
      toolCallId: "c1",
      createdAt: 1730100001000,
    },
  ]);
  const json = conversationToJSON(conv, msgs, events);
  const parsed = JSON.parse(json);
  expect(parsed.agentEvents).toHaveLength(2);
  expect(parsed.agentEvents[0].kind).toBe("tool_start");
  expect(parsed.agentEvents[0].toolName).toBe("bash");
  expect(parsed.agentEvents[1].kind).toBe("tool_end");
});

test("parseConversationsJSON 解析 agentEvents", () => {
  const conv = makeConv();
  const msgs = [makeMsg({ role: "user", content: "q" })];
  const events = toExportableAgentEvents([
    {
      kind: "status",
      messageId: null,
      toolName: null,
      args: null,
      output: "running",
      isError: 0,
      subagentId: null,
      toolCallId: null,
      createdAt: 1730100000000,
    },
  ]);
  const json = conversationToJSON(conv, msgs, events);
  const result = parseConversationsJSON(json);
  expect(result.ok).toBe(true);
  if (result.ok) {
    expect(result.items[0]!.agentEvents).toHaveLength(1);
    expect(result.items[0]!.agentEvents[0]!.kind).toBe("status");
    expect(result.items[0]!.agentEvents[0]!.output).toBe("running");
  }
});

test("agentEvents round-trip 一致", () => {
  const items = [
    {
      conversation: makeConv({ id: 1, title: "Agent", app: "agent" }),
      messages: [makeMsg({ id: 1, role: "user", content: "run" })],
      agentEvents: toExportableAgentEvents([
        {
          kind: "tool_start",
          messageId: 1,
          toolName: "bash",
          args: "{}",
          output: null,
          isError: 0,
          subagentId: null,
          toolCallId: "x1",
          createdAt: 1730100000000,
        },
        {
          kind: "tool_end",
          messageId: 1,
          toolName: "bash",
          args: null,
          output: "done",
          isError: 0,
          subagentId: null,
          toolCallId: "x1",
          createdAt: 1730100001000,
        },
        {
          kind: "error",
          messageId: 1,
          toolName: null,
          args: null,
          output: "failed",
          isError: 1,
          subagentId: "sub1",
          toolCallId: null,
          createdAt: 1730100002000,
        },
      ]),
    },
  ];
  const json = conversationsToJSON(items);
  const result = parseConversationsJSON(json);
  expect(result.ok).toBe(true);
  if (result.ok) {
    const events = result.items[0]!.agentEvents;
    expect(events).toHaveLength(3);
    expect(events[0]!.kind).toBe("tool_start");
    expect(events[0]!.toolCallId).toBe("x1");
    expect(events[1]!.output).toBe("done");
    expect(events[2]!.isError).toBe(1);
    expect(events[2]!.subagentId).toBe("sub1");
  }
});

test("无 agentEvents 的对话解析为空数组", () => {
  const conv = makeConv();
  const json = conversationToJSON(conv, [makeMsg({ content: "x" })]);
  const result = parseConversationsJSON(json);
  expect(result.ok).toBe(true);
  if (result.ok) {
    expect(result.items[0]!.agentEvents).toEqual([]);
  }
});
