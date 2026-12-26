/**
 * Agentic Mail 数据访问层：邮箱账号 CRUD + 收件箱消息查询。
 *
 * 一个 mail_accounts 行 = Agent 的一个邮箱身份（IMAP 收 + SMTP 发）。
 * 收到的邮件缓存到 mail_messages，按 (accountId, uid) 去重。
 */
import { and, desc, eq } from "drizzle-orm";

import { db } from "./index";
import { mailAccounts, mailMessages } from "./schema";

export type MailAccount = {
  id: number;
  name: string;
  email: string;
  imapHost: string;
  imapPort: number;
  imapSecure: boolean;
  imapUser: string;
  imapPass: string;
  smtpHost: string;
  smtpPort: number;
  smtpSecure: boolean;
  smtpUser: string;
  smtpPass: string;
  enabled: boolean;
  lastUid: number;
  lastFetchAt: number | null;
  createdAt: number;
  updatedAt: number;
};

export type MailMessage = {
  id: number;
  accountId: number;
  uid: number;
  messageId: string | null;
  subject: string;
  from: string;
  to: string;
  cc: string;
  bodyText: string;
  bodyHtml: string;
  date: number;
  read: boolean;
  flagged: boolean;
  attachments: string;
  folder: string;
  createdAt: number;
};

function rowToAccount(row: typeof mailAccounts.$inferSelect): MailAccount {
  return {
    id: row.id,
    name: row.name,
    email: row.email,
    imapHost: row.imapHost,
    imapPort: row.imapPort,
    imapSecure: row.imapSecure === 1,
    imapUser: row.imapUser,
    imapPass: row.imapPass,
    smtpHost: row.smtpHost,
    smtpPort: row.smtpPort,
    smtpSecure: row.smtpSecure === 1,
    smtpUser: row.smtpUser,
    smtpPass: row.smtpPass,
    enabled: row.enabled === 1,
    lastUid: row.lastUid,
    lastFetchAt: row.lastFetchAt,
    createdAt: row.createdAt ?? 0,
    updatedAt: row.updatedAt ?? 0,
  };
}

function rowToMessage(row: typeof mailMessages.$inferSelect): MailMessage {
  return {
    id: row.id,
    accountId: row.accountId,
    uid: row.uid,
    messageId: row.messageId,
    subject: row.subject,
    from: row.from,
    to: row.to,
    cc: row.cc,
    bodyText: row.bodyText,
    bodyHtml: row.bodyHtml,
    date: row.date,
    read: row.read === 1,
    flagged: row.flagged === 1,
    attachments: row.attachments,
    folder: row.folder,
    createdAt: row.createdAt ?? 0,
  };
}

// ---------------------------------------------------------------------------
// 账号 CRUD
// ---------------------------------------------------------------------------

export function listMailAccounts(): MailAccount[] {
  return db
    .select()
    .from(mailAccounts)
    .orderBy(desc(mailAccounts.createdAt))
    .all()
    .map(rowToAccount);
}

export function getMailAccount(id: number): MailAccount | null {
  const row = db.select().from(mailAccounts).where(eq(mailAccounts.id, id)).get();
  return row ? rowToAccount(row) : null;
}

export function listEnabledMailAccounts(): MailAccount[] {
  return db.select().from(mailAccounts).where(eq(mailAccounts.enabled, 1)).all().map(rowToAccount);
}

export type CreateMailAccountInput = {
  name: string;
  email: string;
  imapHost: string;
  imapPort?: number;
  imapSecure?: boolean;
  imapUser: string;
  imapPass: string;
  smtpHost?: string;
  smtpPort?: number;
  smtpSecure?: boolean;
  smtpUser?: string;
  smtpPass?: string;
  enabled?: boolean;
};

export function createMailAccount(input: CreateMailAccountInput): MailAccount {
  const row = db
    .insert(mailAccounts)
    .values({
      name: input.name,
      email: input.email,
      imapHost: input.imapHost,
      imapPort: input.imapPort ?? 993,
      imapSecure: input.imapSecure === false ? 0 : 1,
      imapUser: input.imapUser,
      imapPass: input.imapPass,
      smtpHost: input.smtpHost ?? "",
      smtpPort: input.smtpPort ?? 587,
      smtpSecure: input.smtpSecure ? 1 : 0,
      smtpUser: input.smtpUser ?? "",
      smtpPass: input.smtpPass ?? "",
      enabled: input.enabled === false ? 0 : 1,
    })
    .returning()
    .get();
  return rowToAccount(row);
}

export type UpdateMailAccountPatch = Partial<CreateMailAccountInput> & { enabled?: boolean };

export function updateMailAccount(id: number, patch: UpdateMailAccountPatch): MailAccount | null {
  const existing = db.select().from(mailAccounts).where(eq(mailAccounts.id, id)).get();
  if (!existing) return null;
  const values: Record<string, unknown> = {};
  if (patch.name !== undefined) values.name = patch.name;
  if (patch.email !== undefined) values.email = patch.email;
  if (patch.imapHost !== undefined) values.imapHost = patch.imapHost;
  if (patch.imapPort !== undefined) values.imapPort = patch.imapPort;
  if (patch.imapSecure !== undefined) values.imapSecure = patch.imapSecure ? 1 : 0;
  if (patch.imapUser !== undefined) values.imapUser = patch.imapUser;
  if (patch.imapPass !== undefined) values.imapPass = patch.imapPass;
  if (patch.smtpHost !== undefined) values.smtpHost = patch.smtpHost;
  if (patch.smtpPort !== undefined) values.smtpPort = patch.smtpPort;
  if (patch.smtpSecure !== undefined) values.smtpSecure = patch.smtpSecure ? 1 : 0;
  if (patch.smtpUser !== undefined) values.smtpUser = patch.smtpUser;
  if (patch.smtpPass !== undefined) values.smtpPass = patch.smtpPass;
  if (patch.enabled !== undefined) values.enabled = patch.enabled ? 1 : 0;
  if (Object.keys(values).length === 0) return rowToAccount(existing);
  const row = db.update(mailAccounts).set(values).where(eq(mailAccounts.id, id)).returning().get();
  return rowToAccount(row);
}

export function deleteMailAccount(id: number): void {
  db.delete(mailAccounts).where(eq(mailAccounts.id, id)).run();
  db.delete(mailMessages).where(eq(mailMessages.accountId, id)).run();
}

/** 更新账号已同步到的 UID 与时间戳（轮询拉取后调用）。 */
export function setAccountSyncPoint(id: number, lastUid: number): void {
  db.update(mailAccounts)
    .set({ lastUid, lastFetchAt: Date.now() })
    .where(eq(mailAccounts.id, id))
    .run();
}

// ---------------------------------------------------------------------------
// 消息查询 / 写入
// ---------------------------------------------------------------------------

export function listMailMessages(accountId?: number, limit = 100): MailMessage[] {
  if (accountId !== undefined) {
    return db
      .select()
      .from(mailMessages)
      .where(eq(mailMessages.accountId, accountId))
      .orderBy(desc(mailMessages.date))
      .limit(limit)
      .all()
      .map(rowToMessage);
  }
  return db
    .select()
    .from(mailMessages)
    .orderBy(desc(mailMessages.date))
    .limit(limit)
    .all()
    .map(rowToMessage);
}

export function getMailMessage(id: number): MailMessage | null {
  const row = db.select().from(mailMessages).where(eq(mailMessages.id, id)).get();
  return row ? rowToMessage(row) : null;
}

export type InsertMailMessageInput = {
  accountId: number;
  uid: number;
  messageId?: string | null;
  subject: string;
  from: string;
  to: string;
  cc?: string;
  bodyText: string;
  bodyHtml?: string;
  date: number;
  attachments?: string;
  folder?: string;
};

/**
 * 插入一封收到的邮件；若 (accountId, uid) 已存在则跳过（返回 null）。
 * IMAP UID 在同一文件夹内单调递增且唯一，用作去重键。
 */
export function insertMailMessage(input: InsertMailMessageInput): MailMessage | null {
  const dup = db
    .select({ id: mailMessages.id })
    .from(mailMessages)
    .where(and(eq(mailMessages.accountId, input.accountId), eq(mailMessages.uid, input.uid)))
    .get();
  if (dup) return null;
  const row = db
    .insert(mailMessages)
    .values({
      accountId: input.accountId,
      uid: input.uid,
      messageId: input.messageId ?? null,
      subject: input.subject,
      from: input.from,
      to: input.to,
      cc: input.cc ?? "[]",
      bodyText: input.bodyText,
      bodyHtml: input.bodyHtml ?? "",
      date: input.date,
      attachments: input.attachments ?? "[]",
      folder: input.folder ?? "INBOX",
    })
    .returning()
    .get();
  return rowToMessage(row);
}

export function markMailRead(id: number, read: boolean): void {
  db.update(mailMessages)
    .set({ read: read ? 1 : 0 })
    .where(eq(mailMessages.id, id))
    .run();
}

export function markMailFlagged(id: number, flagged: boolean): void {
  db.update(mailMessages)
    .set({ flagged: flagged ? 1 : 0 })
    .where(eq(mailMessages.id, id))
    .run();
}

export function deleteMailMessage(id: number): void {
  db.delete(mailMessages).where(eq(mailMessages.id, id)).run();
}

/** 统计未读数（前端顶栏小红点用）。 */
export function countUnreadMail(accountId?: number): number {
  const cond =
    accountId !== undefined
      ? and(eq(mailMessages.accountId, accountId), eq(mailMessages.read, 0))
      : eq(mailMessages.read, 0);
  const row = db.select({ n: mailMessages.id }).from(mailMessages).where(cond).all();
  return row.length;
}

/** 按关键字搜索邮件（主题 / 发件人 / 正文模糊匹配），供 Agent search_mail 工具用。 */
export function searchMailMessages(query: string, limit = 20): MailMessage[] {
  const all = db.select().from(mailMessages).all();
  const matched = all.filter(
    (r) => r.subject.includes(query) || r.from.includes(query) || r.bodyText.includes(query),
  );
  matched.sort((a, b) => b.date - a.date);
  return matched.slice(0, limit).map(rowToMessage);
}
