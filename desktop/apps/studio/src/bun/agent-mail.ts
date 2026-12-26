/**
 * Agent 邮件发送工具：让 Agent 能通过 SMTP 发送邮件。
 *
 * 为什么需要这个模块：
 * Agent 经常需要"把这份报告发给我"、"把生成的文件发给某人"。
 * 没有邮件工具时，Agent 只能输出文件路径让用户自己打开邮件客户端发送
 * ——这又是典型的"让用户手工操作"。
 *
 * 设计：
 * - SMTP 配置存储在设置里（AGENT_SMTP_HOST / AGENT_SMTP_PORT / AGENT_SMTP_USER /
 *   AGENT_SMTP_PASS / AGENT_SMTP_FROM），Agent 工具本身不碰密码；
 * - 发送纯文本邮件（to / subject / body）；
 * - 支持附件路径（工作区内或已授权目录内的文件）；
 * - 使用系统自带的 curl 命令发送（所有平台都有 curl，原生支持 SMTP 协议）；
 * - 不引入 nodemailer 等重依赖。
 *
 * 安全：
 * - mail 是 gated tool（权限层要弹窗）：发送邮件是对外操作；
 * - 附件路径要过校验（不能发送凭据目录里的文件）；
 * - SMTP 密码只从设置里取，不作为工具参数传入（模型不应看到密码）。
 */
import { existsSync, readFileSync, statSync } from "fs";
import path from "path";
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import {
  getMailAccount,
  getMailMessage,
  listMailMessages,
  searchMailMessages,
  type MailAccount,
} from "./db/mail";
import {
  assertReadable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";
import { spawn } from "./proc";

// ---------------------------------------------------------------------------
// SMTP 配置
// ---------------------------------------------------------------------------

type SmtpConfig = {
  host: string;
  port: number;
  user: string;
  pass: string;
  from: string;
  secure: boolean;
};

/** 从设置项读取 SMTP 配置。 */
function getSmtpConfig(): SmtpConfig | null {
  const host = getSetting("AGENT_SMTP_HOST")?.trim();
  const user = getSetting("AGENT_SMTP_USER")?.trim();
  const pass = getSetting("AGENT_SMTP_PASS")?.trim();
  const from = getSetting("AGENT_SMTP_FROM")?.trim() || user;
  const portRaw = Number(getSetting("AGENT_SMTP_PORT"));
  const port = Number.isFinite(portRaw) && portRaw > 0 ? portRaw : 587;
  const secure = getSetting("AGENT_SMTP_SECURE") === "1" || port === 465;

  if (!host || !user || !pass) {
    return null;
  }
  return { host, port, user, pass, from, secure };
}

// ---------------------------------------------------------------------------
// 邮件发送实现（使用 curl）
// ---------------------------------------------------------------------------

/** RFC 2047 编码邮件头（处理非 ASCII 字符）。 */
function encodeHeader(text: string): string {
  if (/^[\x20-\x7E]*$/.test(text)) return text;
  const b64 = Buffer.from(text, "utf8").toString("base64");
  return `=?UTF-8?B?${b64}?=`;
}

/**
 * 构建 MIME 邮件内容。
 *
 * 如果有附件，用 multipart/mixed；否则纯文本。
 */
function buildMailContent(
  from: string,
  to: string,
  subject: string,
  body: string,
  attachments: { filename: string; content: Buffer }[],
): string {
  const boundary = "----=_Part_" + Math.random().toString(36).slice(2);
  const headers = [
    `From: ${from}`,
    `To: ${to}`,
    `Subject: ${encodeHeader(subject)}`,
    `MIME-Version: 1.0`,
  ];

  if (attachments.length > 0) {
    headers.push(`Content-Type: multipart/mixed; boundary="${boundary}"`);
    const bodyPart = [
      `--${boundary}`,
      `Content-Type: text/plain; charset=utf-8`,
      `Content-Transfer-Encoding: 8bit`,
      ``,
      body,
      ``,
    ].join("\r\n");
    const attachmentParts = attachments
      .map((att) => {
        const b64 = att.content.toString("base64");
        const lines = b64.match(/.{1,76}/g) || [b64];
        return [
          `--${boundary}`,
          `Content-Type: application/octet-stream`,
          `Content-Transfer-Encoding: base64`,
          `Content-Disposition: attachment; filename="${encodeHeader(att.filename)}"`,
          ``,
          lines.join("\r\n"),
        ].join("\r\n");
      })
      .join("\r\n");
    const closing = `\r\n--${boundary}--\r\n`;
    return headers.join("\r\n") + "\r\n\r\n" + bodyPart + attachmentParts + closing;
  }

  headers.push(`Content-Type: text/plain; charset=utf-8`);
  headers.push(`Content-Transfer-Encoding: 8bit`);
  return headers.join("\r\n") + "\r\n\r\n" + body + "\r\n";
}

/**
 * 用 curl 发送 SMTP 邮件。
 *
 * curl 原生支持 SMTP/SMTPS 协议（--mail-from / --mail-rcpt / --user），
 * 所有平台都有 curl，不需要自己实现 TCP socket 逐行握手。
 */
async function smtpSend(
  config: SmtpConfig,
  to: string,
  subject: string,
  body: string,
  attachments: { filename: string; content: Buffer }[],
): Promise<string> {
  const { host, port, user, pass, from, secure } = config;
  const protocol = secure ? "smtps" : "smtp";
  const url = `${protocol}://${host}:${port}`;

  const mailContent = buildMailContent(from, to, subject, body, attachments);

  const args = [
    "--silent",
    "--show-error",
    "--url",
    url,
    "--mail-from",
    from,
    "--mail-rcpt",
    to,
    "--user",
    `${user}:${pass}`,
    "-T",
    "-",
  ];

  type ProcWithPipes = {
    stdin: { write(data: Uint8Array): number | Promise<number>; end(): number | Promise<number> };
    stdout: ReadableStream<Uint8Array>;
    stderr: ReadableStream<Uint8Array>;
    kill(): void;
    exited: Promise<number>;
  };
  let proc: ProcWithPipes;
  try {
    proc = spawn(["curl", ...args], {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "pipe",
    }) as unknown as ProcWithPipes;
  } catch (e) {
    throw new Error(
      `无法启动 curl：${e instanceof Error ? e.message : String(e)}。` +
        "请确保系统已安装 curl（Windows 10 1803+ 自带，macOS/Linux 通常预装）。",
      { cause: e },
    );
  }

  // 添加超时控制：网络不通时 curl 可能挂住
  const timeoutMs = 30_000;
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    try {
      proc.kill();
    } catch {
      /* already exited */
    }
  }, timeoutMs);

  try {
    // 写入邮件内容到 curl 的 stdin
    const encoded = new TextEncoder().encode(mailContent);
    await proc.stdin.write(encoded);
    await proc.stdin.end();

    const [stdout, stderr] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
    ]);
    const exitCode = await proc.exited;

    if (timedOut) {
      throw new Error(`SMTP 发送超时（${timeoutMs / 1000}s）：${stderr || stdout}`);
    }
    if (exitCode !== 0) {
      throw new Error(`SMTP 发送失败（curl exit ${exitCode}）：${stderr || stdout}`);
    }

    return `邮件已发送至 ${to}（主题：${subject}）`;
  } finally {
    clearTimeout(timer);
    // 确保 curl 进程被清理（防止 stdin/stdout/stderr 资源泄漏）
    try {
      proc.kill();
    } catch {
      /* already exited */
    }
  }
}

// ---------------------------------------------------------------------------
// 工具定义
// ---------------------------------------------------------------------------

/**
 * mail 工具：让 Agent 能通过 SMTP 发送邮件。
 *
 * 这是一个 gated tool（需要权限放行）：发送邮件是对外操作。
 *
 * 参数：
 * - to: 收件人邮箱地址
 * - subject: 邮件主题
 * - body: 邮件正文（纯文本）
 * - attachments: 可选，附件文件路径数组（工作区内或已授权目录内的文件）
 *
 * SMTP 配置存储在设置项里（AGENT_SMTP_HOST / PORT / USER / PASS / FROM），
 * Agent 工具本身不碰密码。
 */
export function createMailTool(ctx: ToolContext): BuiltTool {
  return {
    name: "send_mail",
    label: "Send email",
    description:
      "Send an email via SMTP. The SMTP server credentials are configured in settings (not passed as parameters).\n" +
      "Use it to send reports, generated files, or notifications to the user or others.\n" +
      "Parameters:\n" +
      "- to: Recipient email address.\n" +
      "- subject: Email subject line.\n" +
      "- body: Plain text email body.\n" +
      "- attachments: Optional array of file paths to attach (relative to workspace or absolute).\n\n" +
      "If SMTP is not configured, the error will tell the user to set it up in Settings.",
    parameters: Type.Object({
      to: Type.String({ description: "Recipient email address." }),
      subject: Type.String({ description: "Email subject." }),
      body: Type.String({ description: "Plain text email body." }),
      attachments: Type.Optional(
        Type.Array(Type.String(), {
          description: "Optional file paths to attach. Relative to workspace or absolute.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { to: string; subject: string; body: string; attachments?: string[] },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      try {
        const to = params.to?.trim();
        if (!to) return errorResult("send_mail 需要 to 参数（收件人邮箱）。");
        // 简单邮箱校验
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(to)) {
          return errorResult(`无效的邮箱地址：${to}`);
        }
        const subject = params.subject?.trim() ?? "(no subject)";
        const body = params.body ?? "";
        if (!body.trim()) return errorResult("send_mail 需要 body 参数（邮件正文）。");

        // 检查 SMTP 配置
        const config = getSmtpConfig();
        if (!config) {
          return errorResult(
            "SMTP 未配置。请在设置 → 偏好 → 邮件中填写 SMTP 服务器信息" +
              "（AGENT_SMTP_HOST / AGENT_SMTP_PORT / AGENT_SMTP_USER / AGENT_SMTP_PASS / AGENT_SMTP_FROM）。",
          );
        }

        // 处理附件
        const attachments: { filename: string; content: Buffer }[] = [];
        const rawAttachments = params.attachments ?? [];
        const MAX_ATTACHMENT_SIZE = 25 * 1024 * 1024; // 单个附件 25MB
        const MAX_TOTAL_SIZE = 50 * 1024 * 1024; // 附件总大小 50MB
        let totalSize = 0;
        for (const rawPath of rawAttachments) {
          const target = resolvePath(ctx.workspace, rawPath);
          assertReadable(ctx, target, _toolCallId);
          if (!existsSync(target)) return errorResult(`附件不存在：${target}`);
          const stat = statSync(target);
          if (!stat.isFile()) return errorResult(`附件不是文件：${target}`);
          if (stat.size > MAX_ATTACHMENT_SIZE) {
            return errorResult(
              `附件过大（${Math.round(stat.size / 1024 / 1024)}MB）：${target}。单个附件最大 25MB。`,
            );
          }
          totalSize += stat.size;
          if (totalSize > MAX_TOTAL_SIZE) {
            return errorResult(
              `附件总大小过大（${Math.round(totalSize / 1024 / 1024)}MB）。最大支持 50MB 总附件。`,
            );
          }
          const content = readFileSync(target);
          attachments.push({ filename: path.basename(target), content });
        }

        logEvent({
          level: "info",
          source: "agent",
          event: "mail.send",
          message: `发送邮件到 ${to}：${subject}（${attachments.length} 个附件）`,
        });

        const resultMsg = await smtpSend(config, to, subject, body, attachments);
        return textResult(resultMsg);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "mail.send.failed",
          message: `send_mail 失败：${msg}`,
        });
        return errorResult(`send_mail 失败：${msg}`);
      }
    },
  };
}

/** 从邮箱账号行构造 SMTP 配置（smtpPass 为空时复用 imapPass）。 */
function accountToSmtpConfig(account: MailAccount): SmtpConfig | null {
  const host = account.smtpHost?.trim();
  if (!host) return null;
  const user = account.smtpUser?.trim() || account.imapUser;
  const pass = (account.smtpPass?.trim() || account.imapPass).trim();
  if (!user || !pass) return null;
  return {
    host,
    port: account.smtpPort || 587,
    user,
    pass,
    from: account.email,
    secure: account.smtpSecure || account.smtpPort === 465,
  };
}

/** 把一封缓存邮件格式化成 Agent 可读的摘要文本。 */
function formatMailSummary(m: ReturnType<typeof listMailMessages>[number]): string {
  const fromStr = (() => {
    try {
      const f = JSON.parse(m.from);
      return f.name ? `${f.name} <${f.address}>` : f.address;
    } catch {
      return m.from;
    }
  })();
  const bodyPreview = m.bodyText.slice(0, 800);
  return `【#${m.id}】主题：${m.subject}\n发件人：${fromStr}\n时间：${new Date(m.date).toLocaleString()}\n正文：\n${bodyPreview}${m.bodyText.length > 800 ? "\n…（已截断）" : ""}`;
}

/**
 * read_mail 工具：读取最近收到的邮件。
 *
 * 让 Agent 能"看看邮箱里有什么"——配合后台 IMAP 轮询，Agent 可主动检查新邮件、
 * 汇总未读、提取任务。这是 Agentic Mail 的核心：Agent 不只是发邮件，还能读邮件并据此行动。
 */
export function createReadMailTool(ctx: ToolContext): BuiltTool {
  void ctx;
  return {
    name: "read_mail",
    label: "Read emails",
    description:
      "Read recent emails from the Agentic Mail inbox (fetched by background IMAP polling).\n" +
      "Use it to check for new mail, summarize unread messages, or pick up tasks sent to the agent's own mailbox.\n" +
      "Parameters:\n" +
      "- limit: Max number of emails to return (default 10, max 50).\n" +
      "- accountId: Optional, read from a specific mailbox.\n" +
      "- unreadOnly: Optional, only return unread emails.",
    parameters: Type.Object({
      limit: Type.Optional(Type.Number({ description: "Max emails to return (default 10)." })),
      accountId: Type.Optional(Type.Number({ description: "Specific mailbox account id." })),
      unreadOnly: Type.Optional(Type.Boolean({ description: "Only unread emails." })),
    }),
    execute: async (
      _toolCallId,
      params: { limit?: number; accountId?: number; unreadOnly?: boolean },
    ): Promise<AgentToolResult<any>> => {
      try {
        const limit = Math.min(Math.max(params.limit ?? 10, 1), 50);
        let mails = listMailMessages(params.accountId, limit * 3);
        if (params.unreadOnly) mails = mails.filter((m) => !m.read);
        mails = mails.slice(0, limit);
        if (mails.length === 0) return textResult("邮箱里没有邮件。");
        const out = mails.map(formatMailSummary).join("\n\n---\n\n");
        return textResult(`共 ${mails.length} 封邮件：\n\n${out}`);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "mail.read.failed",
          message: `read_mail 失败：${msg}`,
        });
        return errorResult(`read_mail 失败：${msg}`);
      }
    },
  };
}

/**
 * search_mail 工具：按关键字搜索邮件（主题 / 发件人 / 正文）。
 */
export function createSearchMailTool(ctx: ToolContext): BuiltTool {
  void ctx;
  return {
    name: "search_mail",
    label: "Search emails",
    description:
      "Search the Agentic Mail inbox by keyword (matches subject, sender, or body).\n" +
      "Use it to find a specific email, look up a past conversation, or locate an attachment.\n" +
      "Parameters:\n" +
      "- query: Search keyword.\n" +
      "- limit: Max results (default 20).",
    parameters: Type.Object({
      query: Type.String({ description: "Search keyword." }),
      limit: Type.Optional(Type.Number({ description: "Max results (default 20)." })),
    }),
    execute: async (
      _toolCallId,
      params: { query: string; limit?: number },
    ): Promise<AgentToolResult<any>> => {
      try {
        const query = params.query?.trim();
        if (!query) return errorResult("search_mail 需要 query 参数。");
        const limit = Math.min(Math.max(params.limit ?? 20, 1), 100);
        const mails = searchMailMessages(query, limit);
        if (mails.length === 0) return textResult(`没有匹配「${query}」的邮件。`);
        const out = mails.map(formatMailSummary).join("\n\n---\n\n");
        return textResult(`匹配 ${mails.length} 封邮件：\n\n${out}`);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "mail.search.failed",
          message: `search_mail 失败：${msg}`,
        });
        return errorResult(`search_mail 失败：${msg}`);
      }
    },
  };
}

/**
 * reply_mail 工具：回复某封邮件。
 *
 * 用原邮件所属账号的 SMTP 配置发送（Agent 的邮箱身份回信），主题自动加 Re:。
 */
export function createReplyMailTool(ctx: ToolContext): BuiltTool {
  void ctx;
  return {
    name: "reply_mail",
    label: "Reply to email",
    description:
      "Reply to a specific email by its id. Uses the mailbox account's own SMTP to send, so the reply comes from the agent's mailbox.\n" +
      "Parameters:\n" +
      "- messageId: The email id (shown as #N by read_mail / search_mail).\n" +
      "- body: Reply body.\n" +
      "- subject: Optional, defaults to 'Re: <original subject>'.",
    parameters: Type.Object({
      messageId: Type.Number({ description: "Email id to reply to (the #N from read_mail)." }),
      body: Type.String({ description: "Reply body." }),
      subject: Type.Optional(
        Type.String({ description: "Override subject (default Re: original)." }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { messageId: number; body: string; subject?: string },
    ): Promise<AgentToolResult<any>> => {
      try {
        const original = getMailMessage(params.messageId);
        if (!original) return errorResult(`找不到邮件 #${params.messageId}。`);
        const account = getMailAccount(original.accountId);
        if (!account) return errorResult(`邮件所属邮箱账号已删除。`);

        // 解析原发件人地址作为回复收件人
        let toAddr: string;
        try {
          const f = JSON.parse(original.from);
          toAddr = f.address;
        } catch {
          toAddr = original.from;
        }
        if (!toAddr || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(toAddr)) {
          return errorResult(`原邮件发件人地址无效，无法回复：${toAddr}`);
        }

        const config = accountToSmtpConfig(account);
        if (!config) {
          return errorResult(
            `邮箱账号「${account.name}」未配置 SMTP（smtp_host 为空）。请在设置 → 邮件里补上 SMTP 服务器信息。`,
          );
        }

        const subject =
          params.subject?.trim() ||
          (original.subject.startsWith("Re:") ? original.subject : `Re: ${original.subject}`);
        const body = params.body?.trim();
        if (!body) return errorResult("reply_mail 需要 body 参数。");

        logEvent({
          level: "info",
          source: "agent",
          event: "mail.send",
          message: `回复邮件 #${params.messageId} 到 ${toAddr}：${subject}`,
        });

        const resultMsg = await smtpSend(config, toAddr, subject, body, []);
        return textResult(resultMsg);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "mail.send.failed",
          message: `reply_mail 失败：${msg}`,
        });
        return errorResult(`reply_mail 失败：${msg}`);
      }
    },
  };
}

/** 邮件工具集。 */
export function buildMailTools(ctx: ToolContext): BuiltTool[] {
  // 设置项 AGENT_MAIL_ENABLED 控制是否注册邮件工具。
  // 默认 "0"（关闭）：需要用户在设置里配置 SMTP 后手动开启。
  if (getSetting("AGENT_MAIL_ENABLED") !== "1") return [];
  return [
    createMailTool(ctx),
    createReadMailTool(ctx),
    createSearchMailTool(ctx),
    createReplyMailTool(ctx),
  ];
}
