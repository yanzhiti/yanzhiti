import { createHash } from "node:crypto";
import { eq } from "drizzle-orm";
import { db } from "./db";
import { wechatMessages } from "./db/schema";
import { logEvent } from "./app-log";

export interface WechatWebhookRequest {
  messageId: string;
  sessionId: string;
  signature: string;
  content: string;
  atMention?: boolean;
  timestamp: number;
  secret: string;
}

export interface WechatWebhookResult {
  ok: boolean;
  error?: string;
  atMention?: boolean;
  command?: string;
}

export function verifySignature(payload: string, secret: string, signature: string): boolean {
  const expected = createHash("sha256")
    .update(payload + secret)
    .digest("hex");
  return expected === signature;
}

export function handleWechatWebhook(req: WechatWebhookRequest): WechatWebhookResult {
  const payload = `${req.messageId}:${req.sessionId}:${req.timestamp}`;
  if (!verifySignature(payload, req.secret, req.signature)) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "wechat_signature_invalid",
      message: "Wechat webhook signature invalid",
      detail: { messageId: req.messageId },
    });
    return { ok: false, error: "签名校验失败" };
  }

  const atMention = req.atMention ?? false;
  try {
    db.insert(wechatMessages)
      .values({
        messageId: req.messageId,
        sessionId: req.sessionId,
        signature: req.signature,
        atMention: atMention ? 1 : 0,
        persistStatus: "delivered",
        content: req.content,
      })
      .onConflictDoUpdate({
        target: wechatMessages.messageId,
        set: { persistStatus: "delivered", content: req.content },
      })
      .run();
  } catch (e) {
    logEvent({
      level: "error",
      source: "agent",
      event: "wechat_persist_failed",
      message: "Wechat message persist failed",
      detail: { error: String(e) },
    });
    return { ok: false, error: String(e) };
  }

  let command: string | undefined;
  if (atMention) {
    const match = req.content.match(/@数字员工\s+(.+)/);
    if (match?.[1]) command = match[1].trim();
  }

  return { ok: true, atMention, command };
}

export function getFailedMessages(): (typeof wechatMessages.$inferSelect)[] {
  return db.select().from(wechatMessages).where(eq(wechatMessages.persistStatus, "failed")).all();
}
