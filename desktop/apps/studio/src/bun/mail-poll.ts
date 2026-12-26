/**
 * Agentic Mail 后台轮询：按间隔检查所有启用邮箱的 IMAP，增量拉取新邮件落库，
 * 并通过 onMailReceived 推送给前端。
 *
 * 仿 automations.ts 的 startAutomationScheduler 模式：setInterval 巡检，
 * 失败不致命（下一轮重试），所有失败走 logEvent。
 */
import { getSetting } from "./db/settings";
import {
  insertMailMessage,
  listEnabledMailAccounts,
  setAccountSyncPoint,
  type MailMessage,
} from "./db/mail";
import { fetchNewMails } from "./mail-imap";
import { logEvent } from "./app-log";

export type MailReceivedEvent = {
  accountId: number;
  accountName: string;
  message: MailMessage;
};

type MailListener = (event: MailReceivedEvent) => void;
const listeners: Set<MailListener> = new Set();

/** 注册新邮件回调（rpc 启动时调用，把邮件推给前端）。返回取消注册函数。 */
export function onMailReceived(cb: MailListener): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

function emit(event: MailReceivedEvent): void {
  for (const cb of listeners) {
    try {
      cb(event);
    } catch (e) {
      logEvent({
        level: "warn",
        source: "mail",
        event: "mail.listener_failed",
        message: `邮件监听回调异常：${e instanceof Error ? e.message : String(e)}`,
      });
    }
  }
}

/** 巡检一次：遍历启用账号，拉取新邮件落库并推送。返回本次新增邮件数。 */
export async function tickMail(): Promise<number> {
  if (getSetting("AGENT_MAIL_POLL_ENABLED") !== "1") return 0;

  const accounts = listEnabledMailAccounts();
  let total = 0;
  for (const account of accounts) {
    try {
      const { mails, maxUid } = await fetchNewMails(account, account.lastUid);
      for (const m of mails) {
        const inserted = insertMailMessage({
          accountId: account.id,
          uid: m.uid,
          messageId: m.messageId,
          subject: m.subject,
          from: m.from,
          to: m.to,
          cc: m.cc,
          bodyText: m.bodyText,
          bodyHtml: m.bodyHtml,
          date: m.date,
          attachments: m.attachments,
          folder: m.folder,
        });
        if (inserted) {
          total += 1;
          emit({ accountId: account.id, accountName: account.name, message: inserted });
        }
      }
      // 即使没有新邮件，也更新 maxUid 和时间戳，避免下次重复扫描已知范围。
      if (maxUid > account.lastUid) {
        setAccountSyncPoint(account.id, maxUid);
      }
    } catch (e) {
      // 单账号失败不影响其他账号：下一轮重试。
      logEvent({
        level: "warn",
        source: "mail",
        event: "mail.receive.failed",
        message: `账号 ${account.name}（${account.email}）收件失败：${e instanceof Error ? e.message : String(e)}`,
      });
    }
  }
  if (total > 0) {
    logEvent({
      level: "info",
      source: "mail",
      event: "mail.receive",
      message: `轮询收到 ${total} 封新邮件`,
    });
  }
  return total;
}

let ticker: ReturnType<typeof setInterval> | null = null;

/** 启动邮件轮询（应用启动时调用一次；重复调用无副作用）。 */
export function startMailPoller(intervalMs?: number): void {
  if (ticker) return;
  const interval =
    intervalMs ?? Math.max(30, Number(getSetting("AGENT_MAIL_POLL_INTERVAL")) || 120) * 1000;
  ticker = setInterval(() => {
    void tickMail().catch((e) => {
      logEvent({
        level: "warn",
        source: "mail",
        event: "mail.tick_failed",
        message: e instanceof Error ? e.message : String(e),
      });
    });
  }, interval);
}

export function stopMailPoller(): void {
  if (ticker) clearInterval(ticker);
  ticker = null;
}
