import { eq } from "drizzle-orm";
import { db } from "./db";
import { conversationDrafts } from "./db/schema";

/**
 * 会话输入草稿持久化（对齐 TRAE IDE：每个会话独立草稿，切换会话 / 重启软件都不丢）。
 *
 * 前端 AgentComposer 挂载时读取、onChange 防抖写入、卸载时 flush 一次，
 * 配合 useChatStore.drafts 内存缓存做到切换即时恢复、零感知落库。
 */
export function saveConversationDraft(
  conversationId: number,
  content: string,
  attachments?: string,
): void {
  db.insert(conversationDrafts)
    .values({ conversationId, content, attachments: attachments ?? null, updatedAt: Date.now() })
    .onConflictDoUpdate({
      target: conversationDrafts.conversationId,
      set: { content, attachments: attachments ?? null, updatedAt: Date.now() },
    })
    .run();
}

export function getConversationDraft(
  conversationId: number,
): { content: string; attachments: string | null } | null {
  const row = db
    .select()
    .from(conversationDrafts)
    .where(eq(conversationDrafts.conversationId, conversationId))
    .get();
  return row ? { content: row.content, attachments: row.attachments } : null;
}

export function deleteConversationDraft(conversationId: number): void {
  db.delete(conversationDrafts).where(eq(conversationDrafts.conversationId, conversationId)).run();
}
