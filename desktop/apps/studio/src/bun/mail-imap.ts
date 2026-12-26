/**
 * Agentic Mail IMAP 收件核心：用 imapflow 连接邮箱，增量拉取新邮件并解析。
 *
 * 为什么用 imapflow + mailparser：
 * - curl 不支持 IMAP 协议，收件必须有真正的 IMAP 客户端；
 * - imapflow（nodemailer 作者出品）是最现代、维护最好的 IMAP 库，纯 JS + TLS，Bun 兼容；
 * - mailparser 同作者，解析 MIME 正文 / 附件最稳。
 *
 * 安全：
 * - IMAP 是 TCP 长连接，不经过 HTTP 代理（AGENTS.md proxy 段说明 socks 不支持）；
 * - 密码只从 mail_accounts 行取，不进日志（logEvent 已做密钥脱敏，这里也不打印）。
 */
import { ImapFlow } from "imapflow";
import { simpleParser } from "mailparser";

import type { MailAccount } from "./db/mail";
import { logEvent } from "./app-log";

export type ParsedMail = {
  uid: number;
  messageId: string | null;
  subject: string;
  from: string;
  to: string;
  cc: string;
  bodyText: string;
  bodyHtml: string;
  date: number;
  attachments: string;
  folder: string;
};

type AddressLike = { address?: string; name?: string } | null;

function addressToJson(a: AddressLike | AddressLike[]): string {
  if (!a) return "";
  const arr = Array.isArray(a) ? a : [a];
  const norm = arr
    .filter((x): x is { address?: string; name?: string } => !!x && !!x.address)
    .map((x) => ({ address: x.address!, name: x.name ?? "" }));
  if (norm.length === 0) return "";
  if (norm.length === 1) return JSON.stringify(norm[0]);
  return JSON.stringify(norm);
}

function addressesToJson(a: AddressLike | AddressLike[]): string {
  if (!a) return "[]";
  const arr = Array.isArray(a) ? a : [a];
  const norm = arr
    .filter((x): x is { address?: string; name?: string } => !!x && !!x.address)
    .map((x) => ({ address: x.address!, name: x.name ?? "" }));
  return JSON.stringify(norm);
}

/**
 * 连接邮箱并拉取 uid > sinceUid 的新邮件。
 *
 * @param account 邮箱账号（含 IMAP 配置）
 * @param sinceUid 已同步到的最大 UID，拉取此之后的新邮件
 * @param folder IMAP 文件夹，默认 INBOX
 * @returns 新邮件数组（按 UID 升序），以及本文件夹的最大 UID
 */
export async function fetchNewMails(
  account: MailAccount,
  sinceUid: number,
  folder = "INBOX",
): Promise<{ mails: ParsedMail[]; maxUid: number }> {
  const client = new ImapFlow({
    host: account.imapHost,
    port: account.imapPort,
    secure: account.imapSecure,
    auth: { user: account.imapUser, pass: account.imapPass },
    logger: false,
    // 建立连接超时：网络不通时不要无限挂住轮询线程。
    socketTimeout: 30_000,
  });

  const mails: ParsedMail[] = [];
  let maxUid = sinceUid;

  try {
    await client.connect();
    const lock = await client.getMailboxLock(folder);
    try {
      // 增量范围：sinceUid+1 到 *（最新）。sinceUid=0 时拉全部。
      const range = sinceUid > 0 ? `${sinceUid + 1}:*` : "1:*";
      for await (const msg of client.fetch(range, { source: true, uid: true })) {
        const uid = (msg as { uid?: number }).uid ?? 0;
        if (uid <= sinceUid) continue; // * 可能返回 <= sinceUid 的那条
        if (uid > maxUid) maxUid = uid;

        try {
          const source = (msg as { source?: Buffer }).source;
          if (!source) continue;
          const parsed = await simpleParser(source);

          const attachmentsMeta = (parsed.attachments || []).map((a) => ({
            filename: a.filename || "unnamed",
            contentType: a.contentType || "application/octet-stream",
            size: a.content?.length ?? 0,
          }));

          mails.push({
            uid,
            messageId: parsed.messageId ?? null,
            subject: parsed.subject ?? "",
            from: addressToJson(parsed.from as AddressLike),
            to: addressesToJson(parsed.to as AddressLike),
            cc: addressesToJson(parsed.cc as AddressLike),
            bodyText: parsed.text ?? "",
            bodyHtml: typeof parsed.html === "string" ? parsed.html : "",
            date: parsed.date ? parsed.date.getTime() : Date.now(),
            attachments: JSON.stringify(attachmentsMeta),
            folder,
          });
        } catch (e) {
          // 单封解析失败不致命：跳过这封，继续拉后面的。
          logEvent({
            level: "warn",
            source: "mail",
            event: "mail.parse_failed",
            message: `账号 ${account.id} UID ${uid} 解析失败：${e instanceof Error ? e.message : String(e)}`,
          });
        }
      }
    } finally {
      lock.release();
    }
  } finally {
    try {
      await client.logout();
    } catch {
      try {
        await client.close();
      } catch {
        /* ignore */
      }
    }
  }

  return { mails, maxUid };
}

/** 测试账号连通性（设置页「测试连接」按钮用）。 */
export async function testMailConnection(
  account: Omit<
    MailAccount,
    | "id"
    | "name"
    | "email"
    | "smtpHost"
    | "smtpPort"
    | "smtpSecure"
    | "smtpUser"
    | "smtpPass"
    | "enabled"
    | "lastUid"
    | "lastFetchAt"
    | "createdAt"
    | "updatedAt"
  >,
): Promise<{ ok: boolean; error?: string; mailboxCount?: number }> {
  const client = new ImapFlow({
    host: account.imapHost,
    port: account.imapPort,
    secure: account.imapSecure,
    auth: { user: account.imapUser, pass: account.imapPass },
    logger: false,
    socketTimeout: 15_000,
  });
  try {
    await client.connect();
    const info = await client.mailboxOpen("INBOX");
    return { ok: true, mailboxCount: info.exists };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  } finally {
    try {
      await client.logout();
    } catch {
      try {
        await client.close();
      } catch {
        /* ignore */
      }
    }
  }
}
