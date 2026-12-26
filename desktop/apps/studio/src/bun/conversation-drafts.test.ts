import { expect, test } from "bun:test";
import {
  saveConversationDraft,
  getConversationDraft,
  deleteConversationDraft,
} from "./conversation-drafts";
import { db } from "./db";
import { conversations } from "./db/schema";

function makeConversation(): number {
  return db.insert(conversations).values({ title: "draft-test", app: "agent" }).returning().get()
    .id;
}

test("草稿：初始为空", () => {
  const id = makeConversation();
  expect(getConversationDraft(id)).toBeNull();
});

test("草稿：保存后可读取", () => {
  const id = makeConversation();
  saveConversationDraft(id, "你好");
  expect(getConversationDraft(id)).toEqual({ content: "你好", attachments: null });
});

test("草稿：upsert 覆盖旧值", () => {
  const id = makeConversation();
  saveConversationDraft(id, "a");
  saveConversationDraft(id, "b", "[]");
  const got = getConversationDraft(id);
  expect(got?.content).toBe("b");
  expect(got?.attachments).toBe("[]");
});

test("草稿：删除后为空", () => {
  const id = makeConversation();
  saveConversationDraft(id, "x");
  deleteConversationDraft(id);
  expect(getConversationDraft(id)).toBeNull();
});

test("草稿：不同会话独立", () => {
  const a = makeConversation();
  const b = makeConversation();
  saveConversationDraft(a, "会话A");
  saveConversationDraft(b, "会话B");
  expect(getConversationDraft(a)?.content).toBe("会话A");
  expect(getConversationDraft(b)?.content).toBe("会话B");
});
