/**
 * ProAct 闲置预计算（对齐文档 P2 第 7 条）。
 *
 * 核心思路：用户闲置时，Agent 主动预计算可能需要的任务，让下次交互首 token 更快。
 * 与自进化（agent-evolve）的区别：自进化是"改进自身"（技能提炼/模型微调），
 * ProAct 是"预计算用户可能需要的东西"（预热推理缓存/预读文件）。
 *
 * 预计算任务：
 * 1. 预热推理缓存：对最近 N 条会话的最后一条用户消息发 max_tokens=1 的 completion，
 *    预热 llama.cpp / vLLM 的 KV cache —— 下次用户发类似消息时 prefill 命中，首 token 更快。
 * 2. 预读常用文件：从最近会话提取 read_file 用过的路径，fs.readFile 预读到 OS 文件缓存。
 *
 * 与自进化互斥：自进化在跑时跳过 ProAct（避免抢本地推理算力）。
 * 闲置检测复用 agent-evolve 的 isIdle() / markActivity()。
 */
import { and, desc, eq, sql } from "drizzle-orm";
import { readFile, stat } from "fs/promises";

import { db } from "./db";
import { conversations, messages } from "./db/schema";
import { getSetting } from "./db/settings";
import { asQuietProbe } from "./proxy";
import { logEvent } from "./app-log";
import { isIdle, getEvolutionState } from "./agent-evolve";
import { isDistillRunning } from "./agent-distill-cascade";
import { getChatBaseUrl } from "./chat-endpoint";
import { getChatRequestModelId } from "./chat-model";

// ---------------------------------------------------------------------------
// 配置
// ---------------------------------------------------------------------------

export type ProActMode = "off" | "idle" | "always";

export function proactMode(): ProActMode {
  try {
    const raw = getSetting("PROACT_MODE");
    return raw === "idle" || raw === "always" ? raw : "off";
  } catch {
    return "off";
  }
}

export function proactIntervalMs(): number {
  try {
    const n = Number(getSetting("PROACT_INTERVAL_MS"));
    return Number.isFinite(n) && n >= 60_000 ? n : 300_000;
  } catch {
    return 300_000;
  }
}

export function proactWarmupCount(): number {
  try {
    const n = Number(getSetting("PROACT_WARMUP_COUNT"));
    return Number.isFinite(n) && n >= 1 && n <= 10 ? n : 3;
  } catch {
    return 3;
  }
}

// ---------------------------------------------------------------------------
// 预热推理缓存
// ---------------------------------------------------------------------------

/**
 * 对最近 N 条会话的最后一条用户消息发 max_tokens=1 的 completion 请求，
 * 预热推理服务器的 KV cache。
 *
 * 只在本地模式下有意义（云端没有 KV cache 概念，且会产生费用）。
 * 失败 no_raise：预热失败不影响任何功能。
 */
export async function warmupInferenceCache(): Promise<{ warmed: number; failed: number }> {
  // 只预热本地模式（云端没 KV cache，且产生费用）
  if (getSetting("SERVER_MODE") !== "local") return { warmed: 0, failed: 0 };

  const baseUrl = getChatBaseUrl().replace(/\/+$/, "");
  if (!baseUrl) return { warmed: 0, failed: 0 };
  const modelId = getChatRequestModelId();
  if (!modelId) return { warmed: 0, failed: 0 };

  const apiKey = getSetting("VLLM_API_KEY");
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (apiKey && apiKey !== "EMPTY") headers.Authorization = `Bearer ${apiKey}`;

  const count = proactWarmupCount();
  const recentConvs = db
    .select({ id: conversations.id })
    .from(conversations)
    .orderBy(sql`COALESCE(${conversations.updatedAt}, ${conversations.id}) DESC`)
    .limit(count)
    .all();

  let warmed = 0;
  let failed = 0;

  for (const conv of recentConvs) {
    // 取最后一条用户消息（按 role 过滤，避免取到 assistant 消息）
    const lastUser = db
      .select({ content: messages.content })
      .from(messages)
      .where(and(eq(messages.conversationId, conv.id), eq(messages.role, "user")))
      .orderBy(desc(messages.id))
      .limit(1)
      .all()
      .find((m) => m.content?.trim());
    if (!lastUser?.content?.trim()) continue;

    try {
      // 发 max_tokens=1 的 completion 请求，预热 KV cache。
      // asQuietProbe：服务器已被空闲卸载时这条必然拒连 —— idle 模式下每 5 分钟
      // 一条会把 app.log 刷成 error 海；预热本就不该把已卸载的模型拉起来。
      const response = await fetch(
        `${baseUrl}/v1/chat/completions`,
        asQuietProbe({
          method: "POST",
          headers,
          body: JSON.stringify({
            model: modelId,
            messages: [{ role: "user", content: lastUser.content.slice(0, 2000) }],
            max_tokens: 1,
            temperature: 0,
            stream: false,
          }),
          signal: AbortSignal.timeout(10_000),
        }),
      );
      if (response.ok) {
        warmed++;
      } else {
        failed++;
      }
    } catch {
      failed++;
    }
  }

  return { warmed, failed };
}

// ---------------------------------------------------------------------------
// 预读常用文件
// ---------------------------------------------------------------------------

/**
 * 从最近会话的消息内容中提取文件路径，预读到 OS 文件缓存。
 *
 * 提取方式：简单正则匹配消息内容中的文件路径（如 /path/to/file 或 C:\path\to\file）。
 * 不解析工具调用参数（太复杂），只从消息文本中提取。
 */
export async function preadCommonFiles(): Promise<{ read: number; failed: number }> {
  const count = proactWarmupCount();
  const recentConvs = db
    .select({ id: conversations.id })
    .from(conversations)
    .orderBy(sql`COALESCE(${conversations.updatedAt}, ${conversations.id}) DESC`)
    .limit(count)
    .all();

  // 从最近消息中提取文件路径
  const paths = new Set<string>();
  for (const conv of recentConvs) {
    const recentMessages = db
      .select({ content: messages.content })
      .from(messages)
      .where(eq(messages.conversationId, conv.id))
      .orderBy(desc(messages.id))
      .limit(10)
      .all();
    for (const msg of recentMessages) {
      if (!msg.content) continue;
      // 匹配绝对路径（Unix / Windows）
      const unixPaths = msg.content.matchAll(
        /(?:^|\s)(\/(?:home|usr|var|tmp|etc|opt|root|Users|src|app|projects|workspaces)\/[^\s"'`,;}\]]+)/g,
      );
      for (const m of unixPaths) {
        if (m[1]) paths.add(m[1]);
      }
      const winPaths = msg.content.matchAll(/(?:^|\s)([A-Z]:[\\/][^\s"'`,;}\]]+)/g);
      for (const m of winPaths) {
        if (m[1]) paths.add(m[1]);
      }
    }
  }

  // 预读文件上限：超过此大小的文件跳过（readFile 会把内容读入 JS 堆，
  // 预读 1GB 日志会导致 OOM。预读目的是加载到 OS 文件缓存，大文件不值得）
  const PREAD_MAX_BYTES = 10 * 1024 * 1024; // 10MB
  let read = 0;
  let failed = 0;
  for (const p of paths) {
    try {
      const info = await stat(p);
      if (!info.isFile() || info.size > PREAD_MAX_BYTES) continue;
      await readFile(p);
      read++;
    } catch {
      failed++;
    }
  }

  return { read, failed };
}

// ---------------------------------------------------------------------------
// ProAct 循环
// ---------------------------------------------------------------------------

let ticker: ReturnType<typeof setInterval> | null = null;
let running = false;

/**
 * 跑一次 ProAct 预计算。
 *
 * 与自进化互斥：如果自进化正在跑（running 标记），跳过。
 * 闲置模式下要求 isIdle() 才跑；always 模式始终跑（无人值守产线用）。
 */
export async function runProActCycle(): Promise<{
  warmed: number;
  pread: number;
  skipped: boolean;
}> {
  // fail-open：proactMode / isIdle / getEvolutionState 内部调 getSetting，
  // DB 锁定时抛异常。整个函数包 try/catch，避免 RPC handler 和 setInterval
  // 回调需要各自兜底。
  try {
    const mode = proactMode();
    if (mode === "off") return { warmed: 0, pread: 0, skipped: true };
    if (mode === "idle" && !isIdle()) return { warmed: 0, pread: 0, skipped: true };
    if (running) return { warmed: 0, pread: 0, skipped: true };
    // 与自进化互斥：自进化在跑时跳过 ProAct（避免抢本地推理算力）。
    if (getEvolutionState().running) return { warmed: 0, pread: 0, skipped: true };
    // 与蒸馏训练互斥：蒸馏在跑时跳过 ProAct（避免抢 GPU 算力）。
    if (isDistillRunning()) return { warmed: 0, pread: 0, skipped: true };

    running = true;
    try {
      // 预热推理缓存 + 预读文件
      const warmup = await warmupInferenceCache().catch(() => ({ warmed: 0, failed: 0 }));
      const pread = await preadCommonFiles().catch(() => ({ read: 0, failed: 0 }));

      if (warmup.warmed > 0 || pread.read > 0) {
        logEvent({
          level: "info",
          source: "agent",
          event: "agent.proact.cycle",
          message: `ProAct 预计算：预热 ${warmup.warmed} 条缓存，预读 ${pread.read} 个文件`,
          detail: { warmed: warmup.warmed, pread: pread.read },
        });
      }

      return { warmed: warmup.warmed, pread: pread.read, skipped: false };
    } finally {
      running = false;
    }
  } catch (e) {
    logEvent({
      source: "agent",
      level: "warn",
      event: "proact.cycle_failed",
      message: `ProAct 周期失败：${e instanceof Error ? e.message : String(e)}`,
    });
    return { warmed: 0, pread: 0, skipped: true };
  }
}

/** 启动 ProAct 循环（重复调用无副作用）。 */
export function startProActLoop(intervalMs?: number): void {
  if (ticker) return;
  try {
    const interval = intervalMs ?? proactIntervalMs();
    ticker = setInterval(() => {
      void runProActCycle().catch(() => undefined);
    }, interval);
    (ticker as unknown as { unref?: () => void }).unref?.();
    logEvent({
      level: "info",
      source: "agent",
      event: "agent.proact.started",
      message: `ProAct 闲置预计算已启动（间隔 ${Math.round(interval / 1000)} 秒，模式 ${proactMode()}）`,
    });
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.proact.start_failed",
      message: `ProAct 启动失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
}

/** 停止 ProAct 循环（幂等）。 */
export function stopProActLoop(): void {
  if (!ticker) return;
  clearInterval(ticker);
  ticker = null;
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.proact.stopped",
    message: "ProAct 闲置预计算已停止",
  });
}

export function isProActRunning(): boolean {
  return running;
}
