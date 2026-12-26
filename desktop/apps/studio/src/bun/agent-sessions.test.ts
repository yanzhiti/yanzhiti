import { describe, expect, test } from "bun:test";

import * as Agent from "./agent";
import * as Chat from "./chat";
import { db } from "./db";
import { messages } from "./db/schema";

/**
 * 会话列表与搜索对「空会话」的处理。
 *
 * 新建会话的那一刻就落库（点「新任务」= 一行 conversations），用户没发过消息的话，
 * 这行没有任何可看的内容 —— 侧栏把它藏掉（过滤在前端做，当前会话要显示），搜索这里
 * 在后端就剔除：标题命中一条空会话，点进去什么都没有，纯属打扰。
 */
describe("searchAgentSessions", () => {
  test("标题命中的空会话不进结果，有消息的照常命中", () => {
    const empty = Chat.createConversation("新任务-搜索回归", "agent");
    const used = Chat.createConversation("新任务-搜索回归", "agent");
    db.insert(messages)
      .values({ conversationId: used.id, role: "user", content: "发过一条才算用过" })
      .run();

    const hits = Agent.searchAgentSessions("新任务-搜索回归");
    expect(hits.map((hit) => hit.id)).toEqual([used.id]);
    expect(hits.map((hit) => hit.id)).not.toContain(empty.id);
  });

  test("正文命中的会话不受影响", () => {
    const conv = Chat.createConversation("随便起的名", "agent");
    db.insert(messages)
      .values({ conversationId: conv.id, role: "user", content: "正文里藏着关键词灵芝草" })
      .run();

    const hits = Agent.searchAgentSessions("灵芝草");
    expect(hits.map((hit) => hit.id)).toContain(conv.id);
  });
});
