/**
 * 外部事件触发源（对齐文档 P2 第 6 条）。
 *
 * 三种触发类型：
 * - webhook：HTTP 端点接收外部事件（POST /trigger/<id>），外部系统（GitHub/Slack/自定义）可推送事件触发 Agent。
 * - file_watch：文件系统变更监听（fs.watch），文件变化时触发 Agent（如日志监控、代码变更触发审查）。
 * - mail_idle：IMAP IDLE 推送（接口预留，需要 IMAP 库支持 IDLE 命令）。
 *
 * 触发时：
 * - 如果配了 automationId，调用 runAutomation（复用定时任务的执行管线）。
 * - 否则用 instructions + workspace 创建会话并 runAgentTurn（与自动化同姿势，但指令来自触发源配置）。
 *
 * webhook 安全：可选 secret，请求在 X-Trigger-Secret 头里带 secret 才放行。
 * file_watch 防抖：连续变更 500ms 内只触发一次（编辑器保存会触发多次 fs 事件）。
 */
import { and, desc, eq, sql } from "drizzle-orm";
import { watch, type FSWatcher } from "fs";
import { resolve } from "path";

import { db } from "./db";
import { agentTriggers } from "./db/schema";
import { logEvent } from "./app-log";
import { runAutomation } from "./automations";
import { createConversation } from "./chat";
import { runAgentTurn } from "./agent";
import { conversations } from "./db/schema";

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

export type TriggerType = "webhook" | "file_watch" | "mail_idle";

const VALID_TRIGGER_TYPES = new Set<TriggerType>(["webhook", "file_watch", "mail_idle"]);

export interface WebhookConfig {
  /** 可选密钥：请求需在 X-Trigger-Secret 头里带此值才放行。 */
  secret?: string;
  /** 允许的 HTTP 方法（默认 POST）。 */
  method?: string;
}

export interface FileWatchConfig {
  /** 监听路径（目录或文件，绝对路径）。 */
  path: string;
  /** 文件名 glob 过滤（可选，如 "*.log"）。 */
  glob?: string;
  /** 监听事件类型：change / rename / all。 */
  events?: "change" | "rename" | "all";
}

export interface MailIdleConfig {
  /** IMAP 文件夹（默认 INBOX）。 */
  folder?: string;
}

export interface TriggerItem {
  id: number;
  name: string;
  type: TriggerType;
  config: WebhookConfig | FileWatchConfig | MailIdleConfig;
  automationId: number | null;
  instructions: string | null;
  workspace: string | null;
  enabled: boolean;
  lastFiredAt: number | null;
  fireCount: number;
  createdAt: number | null;
}

// ---------------------------------------------------------------------------
// webhook server（固定端口 19785，与图片服务 19782 / 路由 19783 / 命令 19784 同段）
// ---------------------------------------------------------------------------

const WEBHOOK_PORT = 19785;
const MAX_WEBHOOK_BODY_BYTES = 1024 * 1024; // 1MB — body 拼进 agent 指令，太大撑爆 prompt
let webhookServer: ReturnType<typeof Bun.serve> | null = null;

/**
 * 读取请求体，最多 maxBytes 字节，超出截断。
 *
 * 不能直接 `await req.text()`：chunked 编码无 content-length 时会把整个 body 读进内存，
 * 一个 10GB 的 POST 直接 OOM。先查 content-length 快速拒绝，再用 ReadableStream 流式读取。
 */
async function readBodyLimited(req: Request, maxBytes: number): Promise<string> {
  const declared = Number(req.headers.get("content-length") ?? 0);
  if (declared > maxBytes) {
    throw new Error(`body too large (${declared} > ${maxBytes})`);
  }
  const reader = req.body?.getReader();
  if (!reader) return "";
  const decoder = new TextDecoder();
  let result = "";
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxBytes) {
        // 超限：抛异常而非静默截断，避免调用方用不完整 body 做错误决策
        throw new Error(`body too large (${total} > ${maxBytes})`);
      }
      result += decoder.decode(value, { stream: true });
    }
    result += decoder.decode();
    return result;
  } finally {
    // 确保流释放（异常路径或提前 break 时 reader 未关闭会泄漏连接）
    reader.cancel().catch(() => {});
  }
}

/**
 * 启动 webhook 接收 server。每个启用的 webhook 触发源对应一个端点 /trigger/<id>。
 *
 * 幂等：已在跑则不重启。端口被占时记日志但不崩（webhook 是附属功能，不该卡主进程）。
 */
export function startWebhookServer(): { ok: boolean; error?: string } {
  if (webhookServer) return { ok: true };
  try {
    webhookServer = Bun.serve({
      port: WEBHOOK_PORT,
      hostname: "127.0.0.1",
      async fetch(req) {
        const url = new URL(req.url);
        // 端点：POST /trigger/<id>
        const match = /^\/trigger\/(\d+)$/.exec(url.pathname);
        if (!match) return new Response("not found", { status: 404 });
        const id = Number(match[1]);
        const trigger = getTrigger(id);
        if (!trigger || !trigger.enabled || trigger.type !== "webhook") {
          return new Response("trigger not found", { status: 404 });
        }
        const cfg = trigger.config as WebhookConfig;
        // 密钥校验
        if (cfg.secret) {
          const provided = req.headers.get("x-trigger-secret");
          if (provided !== cfg.secret) return new Response("unauthorized", { status: 401 });
        }
        // 方法校验
        const expectedMethod = cfg.method ?? "POST";
        if (req.method !== expectedMethod)
          return new Response("method not allowed", { status: 405 });

        // 读取请求体（作为触发上下文），限制 1MB 防止 OOM / prompt 爆炸
        let body = "";
        try {
          body = await readBodyLimited(req, MAX_WEBHOOK_BODY_BYTES);
        } catch (bodyErr) {
          const err = bodyErr instanceof Error ? bodyErr.message : String(bodyErr);
          logEvent({
            source: "agent",
            level: "warn",
            event: "triggers.webhook.body_too_large",
            message: err,
            detail: { id },
          });
          return Response.json({ ok: false, error: err }, { status: 413 });
        }

        // 异步触发，不阻塞 HTTP 响应
        void fireTrigger(id, body).catch((e) => {
          logEvent({
            level: "warn",
            source: "agent",
            event: "triggers.fire_async_failed",
            message: `Webhook 异步触发失败：${e instanceof Error ? e.message : String(e)}`,
            detail: { id },
          });
        });
        return Response.json({ ok: true, message: "triggered" });
      },
    });
    logEvent({
      level: "info",
      source: "agent",
      event: "triggers.webhook.started",
      message: `Webhook 触发源服务已启动（端口 ${WEBHOOK_PORT}）`,
      detail: { port: WEBHOOK_PORT },
    });
    return { ok: true };
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "triggers.webhook.start_failed",
      message: `Webhook 服务启动失败：${error instanceof Error ? error.message : String(error)}`,
    });
    return { ok: false, error: error instanceof Error ? error.message : String(error) };
  }
}

export function stopWebhookServer(): void {
  if (webhookServer) {
    webhookServer.stop(true);
    webhookServer = null;
    logEvent({
      level: "info",
      source: "agent",
      event: "triggers.webhook.stopped",
      message: "Webhook 触发源服务已停止",
    });
  }
}

/** 没有启用的 webhook 触发源时停止 server，释放端口。 */
function maybeStopWebhookServer(): void {
  if (!webhookServer) return;
  let activeCount = 0;
  try {
    activeCount =
      db
        .select({ n: sql<number>`count(*)` })
        .from(agentTriggers)
        .where(and(eq(agentTriggers.type, "webhook"), eq(agentTriggers.enabled, 1)))
        .get()?.n ?? 0;
  } catch {
    // DB 锁定：保守不停止 server，避免误关正在使用的 webhook
    return;
  }
  if (activeCount === 0) stopWebhookServer();
}

export function getWebhookPort(): number {
  return webhookServer ? WEBHOOK_PORT : 0;
}

// ---------------------------------------------------------------------------
// file-watch 监听
// ---------------------------------------------------------------------------

const fileWatchers = new Map<number, FSWatcher>();
/** 防抖计时器：同一触发源 500ms 内的连续事件只触发一次。 */
const debounceTimers = new Map<number, ReturnType<typeof setTimeout>>();
const FILE_WATCH_DEBOUNCE_MS = 500;

/**
 * 启动一个 file-watch 监听。
 *
 * 用 fs.watch（非 fs.watchFile）：内核事件，不轮询，CPU 开销低。
 * 防抖：编辑器保存会触发多次 fs 事件（write + rename），500ms 内只触发一次。
 */
export function startFileWatch(id: number): { ok: boolean; error?: string } {
  if (fileWatchers.has(id)) return { ok: true };
  const trigger = getTrigger(id);
  if (!trigger || trigger.type !== "file_watch")
    return { ok: false, error: "trigger not found or not file_watch" };
  const cfg = trigger.config as FileWatchConfig;
  const watchPath = resolve(cfg.path);

  try {
    const watcher = watch(watchPath, { recursive: true }, (eventType, filename) => {
      // glob 过滤
      if (cfg.glob && filename) {
        const base = filename.split(/[\\/]/).pop() ?? "";
        if (!matchGlob(base, cfg.glob)) return;
      }
      // 事件类型过滤
      if (cfg.events && cfg.events !== "all" && eventType !== cfg.events) return;

      // 防抖
      const existing = debounceTimers.get(id);
      if (existing) clearTimeout(existing);
      debounceTimers.set(
        id,
        setTimeout(() => {
          debounceTimers.delete(id);
          void fireTrigger(id, `${eventType}: ${filename ?? ""}`).catch((e) => {
            logEvent({
              level: "warn",
              source: "agent",
              event: "triggers.file_watch.fire_failed",
              message: `文件监听触发失败：${e instanceof Error ? e.message : String(e)}`,
              detail: { id },
            });
          });
        }, FILE_WATCH_DEBOUNCE_MS),
      );
    });
    watcher.on("error", (error) => {
      logEvent({
        level: "warn",
        source: "agent",
        event: "triggers.file_watch.error",
        message: `文件监听出错：${error instanceof Error ? error.message : String(error)}`,
        detail: { id, path: watchPath },
      });
      stopFileWatch(id);
    });
    fileWatchers.set(id, watcher);
    logEvent({
      level: "info",
      source: "agent",
      event: "triggers.file_watch.started",
      message: `文件监听已启动：${trigger.name}（路径 ${watchPath}）`,
      detail: { id, path: watchPath },
    });
    return { ok: true };
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "triggers.file_watch.start_failed",
      message: `文件监听启动失败：${error instanceof Error ? error.message : String(error)}`,
      detail: { id, path: watchPath },
    });
    return { ok: false, error: error instanceof Error ? error.message : String(error) };
  }
}

export function stopFileWatch(id: number): void {
  const watcher = fileWatchers.get(id);
  if (watcher) {
    try {
      watcher.close();
    } catch {
      /* watcher 可能已出错/关闭 */
    }
    fileWatchers.delete(id);
  }
  const timer = debounceTimers.get(id);
  if (timer) {
    clearTimeout(timer);
    debounceTimers.delete(id);
  }
}

function stopAllFileWatches(): void {
  for (const id of fileWatchers.keys()) stopFileWatch(id);
}

/** 简单 glob 匹配（只支持 * 和后缀匹配，如 "*.log"）。 */
function matchGlob(filename: string, pattern: string): boolean {
  if (pattern === "*") return true;
  if (pattern.startsWith("*.")) {
    return filename.endsWith(pattern.slice(1));
  }
  return filename === pattern;
}

// ---------------------------------------------------------------------------
// 触发执行
// ---------------------------------------------------------------------------

/**
 * 触发一个触发源：运行关联的自动化或直接用 instructions 创建会话 + runAgentTurn。
 *
 * body 是触发上下文（webhook body / file-watch 事件描述），拼到 instructions 里。
 */
export async function fireTrigger(
  id: number,
  body: string,
): Promise<{ ok: boolean; error?: string }> {
  const trigger = getTrigger(id);
  if (!trigger || !trigger.enabled) return { ok: false, error: "trigger not found or disabled" };

  // 更新触发统计（用 SQL 原子自增，避免并发触发时 read-then-write 丢失计数）
  try {
    db.update(agentTriggers)
      .set({ lastFiredAt: Date.now(), fireCount: sql`${agentTriggers.fireCount} + 1` })
      .where(eq(agentTriggers.id, id))
      .run();
  } catch {
    // 统计更新失败不阻断触发。
  }

  logEvent({
    level: "info",
    source: "agent",
    event: "triggers.fired",
    message: `触发源 ${trigger.name} 已触发（body=${body.slice(0, 200)}）`,
    detail: { id, name: trigger.name, type: trigger.type },
  });

  // 模式 1：关联自动化
  if (trigger.automationId) {
    try {
      const result = await runAutomation(trigger.automationId, "manual");
      return { ok: result.ok, error: result.error };
    } catch (error) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "triggers.fire_failed",
        message: `触发源 ${trigger.name} 自动化执行失败：${error instanceof Error ? error.message : String(error)}`,
        detail: { id, automationId: trigger.automationId },
      });
      return { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
  }

  // 模式 2：直接指令
  if (!trigger.instructions) return { ok: false, error: "触发源没有关联自动化也没有指令" };

  const instructionText = body.trim()
    ? `${trigger.instructions}\n\n[触发上下文]\n${body}`
    : trigger.instructions;

  try {
    const conversation = createConversation(`触发：${trigger.name}`, "agent");
    if (trigger.workspace) {
      try {
        db.update(conversations)
          .set({ workspace: trigger.workspace })
          .where(eq(conversations.id, conversation.id))
          .run();
      } catch {
        // DB 锁定：workspace 设置失败不阻断触发，runAgentTurn 仍用 trigger.workspace 参数
      }
    }
    const result = await runAgentTurn({
      conversationId: conversation.id,
      content: instructionText,
      workspace: trigger.workspace ?? undefined,
      headless: true,
    });
    return result;
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "triggers.fire_failed",
      message: `触发源 ${trigger.name} 执行失败：${error instanceof Error ? error.message : String(error)}`,
      detail: { id },
    });
    return { ok: false, error: error instanceof Error ? error.message : String(error) };
  }
}

// ---------------------------------------------------------------------------
// CRUD
// ---------------------------------------------------------------------------

export function listTriggers(): TriggerItem[] {
  try {
    return db
      .select()
      .from(agentTriggers)
      .orderBy(desc(agentTriggers.createdAt))
      .all()
      .map(parseTriggerRow);
  } catch {
    return [];
  }
}

export function getTrigger(id: number): TriggerItem | null {
  try {
    const row = db.select().from(agentTriggers).where(eq(agentTriggers.id, id)).get();
    return row ? parseTriggerRow(row) : null;
  } catch {
    return null;
  }
}

export function createTrigger(input: {
  name: string;
  type: TriggerType;
  config: WebhookConfig | FileWatchConfig | MailIdleConfig;
  automationId?: number;
  instructions?: string;
  workspace?: string;
  enabled?: boolean;
}): { ok: boolean; id?: number; error?: string; warning?: string } {
  if (!VALID_TRIGGER_TYPES.has(input.type)) {
    return {
      ok: false,
      error: `未知的触发源类型：${input.type}（允许 webhook/file_watch/mail_idle）`,
    };
  }
  if (!input.name || !input.name.trim()) {
    return { ok: false, error: "触发源名称不能为空" };
  }
  // file_watch 必须有 path，否则 startFileWatch 会失败但 trigger 已入库，用户得到成功响应但触发源永不工作
  if (input.type === "file_watch" && !(input.config as FileWatchConfig).path) {
    return { ok: false, error: "file_watch 触发源需要配置 path" };
  }
  try {
    const result = db
      .insert(agentTriggers)
      .values({
        name: input.name,
        type: input.type,
        config: JSON.stringify(input.config),
        automationId: input.automationId ?? null,
        instructions: input.instructions ?? null,
        workspace: input.workspace ?? null,
        enabled: input.enabled === false ? 0 : 1,
      })
      .returning({ id: agentTriggers.id })
      .get();
    const warnings: string[] = [];
    // 如果是 file_watch 且启用，立即开始监听
    if (input.type === "file_watch" && input.enabled !== false) {
      const r = startFileWatch(result.id);
      if (!r.ok) warnings.push(`文件监听启动失败：${r.error}`);
    }
    // 如果是 webhook 且启用，确保 webhook server 在跑
    // （startAllTriggers 只在有启用的 webhook 时启动 server，运行时新建需要手动拉起）
    if (input.type === "webhook" && input.enabled !== false) {
      const r = startWebhookServer();
      if (!r.ok) warnings.push(`Webhook 服务启动失败：${r.error}`);
    }
    return { ok: true, id: result.id, warning: warnings.length ? warnings.join("; ") : undefined };
  } catch (error) {
    const err = error instanceof Error ? error.message : String(error);
    logEvent({
      source: "agent",
      level: "warn",
      event: "triggers.create_failed",
      message: err,
      detail: { name: input.name, type: input.type },
    });
    return { ok: false, error: err };
  }
}

export function updateTrigger(
  id: number,
  input: Partial<{
    name: string;
    config: WebhookConfig | FileWatchConfig | MailIdleConfig;
    automationId: number | null;
    instructions: string | null;
    workspace: string | null;
    enabled: boolean;
  }>,
): { ok: boolean; error?: string; warning?: string } {
  // file_watch 更新 config 时也必须校验 path
  if (input.config && !(input.config as FileWatchConfig).path) {
    const existing = getTrigger(id);
    if (existing?.type === "file_watch") {
      return { ok: false, error: "file_watch 触发源需要配置 path" };
    }
  }
  try {
    const updates: Record<string, unknown> = {};
    if (input.name !== undefined) updates.name = input.name;
    if (input.config !== undefined) updates.config = JSON.stringify(input.config);
    if (input.automationId !== undefined) updates.automationId = input.automationId;
    if (input.instructions !== undefined) updates.instructions = input.instructions;
    if (input.workspace !== undefined) updates.workspace = input.workspace;
    if (input.enabled !== undefined) updates.enabled = input.enabled ? 1 : 0;
    db.update(agentTriggers).set(updates).where(eq(agentTriggers.id, id)).run();
    const warnings: string[] = [];
    // 如果是 file_watch，重启监听
    const trigger = getTrigger(id);
    if (trigger?.type === "file_watch") {
      stopFileWatch(id);
      if (trigger.enabled) {
        const r = startFileWatch(id);
        if (!r.ok) warnings.push(`文件监听启动失败：${r.error}`);
      }
    }
    // 如果是 webhook 且启用，确保 server 在跑（可能之前没启动）
    if (trigger?.type === "webhook" && trigger.enabled) {
      const r = startWebhookServer();
      if (!r.ok) warnings.push(`Webhook 服务启动失败：${r.error}`);
    } else if (trigger?.type === "webhook" && !trigger.enabled) {
      // 禁用 webhook 后如果没有其他启用的 webhook，停止 server
      maybeStopWebhookServer();
    }
    return { ok: true, warning: warnings.length ? warnings.join("; ") : undefined };
  } catch (error) {
    const err = error instanceof Error ? error.message : String(error);
    logEvent({
      source: "agent",
      level: "warn",
      event: "triggers.update_failed",
      message: err,
      detail: { id },
    });
    return { ok: false, error: err };
  }
}

export function deleteTrigger(id: number): { ok: boolean; error?: string } {
  try {
    const trigger = getTrigger(id);
    stopFileWatch(id);
    db.delete(agentTriggers).where(eq(agentTriggers.id, id)).run();
    // 删除 webhook 后如果没有其他启用的 webhook，停止 server 释放端口
    if (trigger?.type === "webhook") maybeStopWebhookServer();
    return { ok: true };
  } catch (error) {
    const err = error instanceof Error ? error.message : String(error);
    logEvent({
      source: "agent",
      level: "warn",
      event: "triggers.delete_failed",
      message: err,
      detail: { id },
    });
    return { ok: false, error: err };
  }
}

function parseTriggerRow(row: typeof agentTriggers.$inferSelect): TriggerItem {
  let config: WebhookConfig | FileWatchConfig | MailIdleConfig = {};
  try {
    config = JSON.parse(row.config);
  } catch {
    // 损坏的 config 用空对象兜底。
  }
  return {
    id: row.id,
    name: row.name,
    type: row.type as TriggerType,
    config,
    automationId: row.automationId,
    instructions: row.instructions,
    workspace: row.workspace,
    enabled: row.enabled === 1,
    lastFiredAt: row.lastFiredAt,
    fireCount: row.fireCount,
    createdAt: row.createdAt,
  };
}

// ---------------------------------------------------------------------------
// 启动 / 停止（供 index.ts 调用）
// ---------------------------------------------------------------------------

/**
 * 启动所有已启用的触发源。供 index.ts 在应用启动时调用。
 */
export function startAllTriggers(): void {
  const triggers = listTriggers().filter((t) => t.enabled);
  // webhook：只要有启用的 webhook 触发源就启动 server
  if (triggers.some((t) => t.type === "webhook")) {
    startWebhookServer();
  }
  // file_watch：逐个启动
  for (const t of triggers) {
    if (t.type === "file_watch") startFileWatch(t.id);
  }
  // mail_idle：接口预留（需要 IMAP IDLE 库支持）
  const mailIdleCount = triggers.filter((t) => t.type === "mail_idle").length;
  if (mailIdleCount > 0) {
    logEvent({
      level: "info",
      source: "agent",
      event: "triggers.mail_idle.not_implemented",
      message: `${mailIdleCount} 个 mail_idle 触发源已配置，但 IMAP IDLE 尚未实现（当前走 mail-poll 轮询）`,
    });
  }
}

export function stopAllTriggers(): void {
  stopWebhookServer();
  stopAllFileWatches();
}
