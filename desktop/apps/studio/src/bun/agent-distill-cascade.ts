/**
 * 蒸馏级联（对齐文档 P3 第 9 条「蒸馏级联」）。
 *
 * 级联思路：
 * 1. 本地模型失败 → 云端兜底成功 → 生成兜底对（agent-adaptive-switch.ts 已实现）
 * 2. 兜底对积累到阈值 → 导出 JSONL 训练数据
 * 3. 触发外部训练管线（用户配置的 DISTILL_TRAIN_COMMAND）
 * 4. 训练完成 → 新模型权重 → 用户加载 → 本地能力提升
 * 5. 本地能力提升 → 兜底减少 → 级联收敛
 *
 * 对齐 EVO 的 TrajectoryPool + Self-Distillation：
 * - 训练数据来源：exportFallbackTrainingPairs（已脱敏）
 * - 训练管线：用户自定义命令，支持 {data} / {out} 占位符
 * - 进程管理：detached spawn，退出时更新 DB 记录
 */

import { desc, eq, inArray, sql } from "drizzle-orm";
import { mkdir, writeFile } from "fs/promises";
import { join } from "path";

import { db } from "./db";
import { distillRuns } from "./db/schema";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { getDataDir } from "./paths";
import {
  exportFallbackTrainingPairs,
  unconsumedFallbackPairCount,
  markTrainingPairsConsumed,
  recordExportMaxCreatedAt,
  type FallbackTrainingPair,
} from "./agent-adaptive-switch";
import { getEvolutionState } from "./agent-evolve";
import { resolveShell } from "../shared/shell";
import { proxyChildEnv } from "./proxy";
import { spawn } from "./proc";

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

export interface DistillState {
  /** 未消费的兜底对数量。 */
  unconsumedPairs: number;
  /** 触发阈值（DISTILL_MIN_PAIRS）。 */
  threshold: number;
  /** 是否达到触发条件。 */
  canTrigger: boolean;
  /** 训练命令是否已配置。 */
  commandConfigured: boolean;
  /** 最近一次训练运行。 */
  lastRun: DistillRunInfo | null;
  /** 历史训练次数。 */
  totalRuns: number;
  /** 成功训练次数。 */
  successfulRuns: number;
}

export interface DistillRunInfo {
  id: number;
  status: string;
  pairsCount: number;
  dataPath: string | null;
  outputPath: string | null;
  command: string;
  pid: number | null;
  stdout: string | null;
  stderr: string | null;
  exitCode: number | null;
  startedAt: number | null;
  finishedAt: number | null;
  createdAt: number | null;
}

export interface ExportResult {
  /** JSONL 文件路径。 */
  dataPath: string;
  /** 导出的训练对数量。 */
  count: number;
}

export interface TriggerResult {
  ok: boolean;
  error?: string;
  runId?: number;
  exported?: ExportResult;
}

/** 解析 DISTILL_MIN_PAIRS 设置项，非法值（NaN / 负数）回退到默认 50。 */
function parseDistillMinPairs(): number {
  const n = parseInt(getSetting("DISTILL_MIN_PAIRS") || "50", 10);
  return Number.isFinite(n) && n > 0 ? n : 50;
}

// ---------------------------------------------------------------------------
// 运行中进程追踪（内存态，重启后从 DB status=running 恢复为 failed）
// ---------------------------------------------------------------------------

const runningProcesses = new Map<number, { process: import("bun").Subprocess; kill: () => void }>();
/** 防止 triggerDistillRun 并发竞态（DB 检查和 insert 之间有 await）。 */
let triggerInProgress = false;

/** 是否有训练进程正在运行（供 ProAct / 自进化互斥判断 GPU 算力）。 */
export function isDistillRunning(): boolean {
  return runningProcesses.size > 0;
}

// ---------------------------------------------------------------------------
// 核心函数
// ---------------------------------------------------------------------------

/**
 * 获取蒸馏级联的当前状态。
 */
export function getDistillState(): DistillState {
  try {
    const threshold = parseDistillMinPairs();
    const command = getSetting("DISTILL_TRAIN_COMMAND") || "";

    const unconsumedPairs = unconsumedFallbackPairCount();

    const lastRunRow = db
      .select()
      .from(distillRuns)
      .orderBy(desc(distillRuns.createdAt))
      .limit(1)
      .get();

    const totalRuns =
      db
        .select({ n: sql<number>`count(*)` })
        .from(distillRuns)
        .get()?.n ?? 0;
    const successfulRuns =
      db
        .select({ n: sql<number>`count(*)` })
        .from(distillRuns)
        .where(eq(distillRuns.status, "completed"))
        .get()?.n ?? 0;

    return {
      unconsumedPairs,
      threshold,
      canTrigger: unconsumedPairs >= threshold && command.length > 0,
      commandConfigured: command.length > 0,
      lastRun: lastRunRow ? rowToInfo(lastRunRow) : null,
      totalRuns,
      successfulRuns,
    };
  } catch {
    return {
      unconsumedPairs: 0,
      threshold: 50,
      canTrigger: false,
      commandConfigured: false,
      lastRun: null,
      totalRuns: 0,
      successfulRuns: 0,
    };
  }
}

/**
 * 导出训练数据为 JSONL 文件。
 *
 * 对齐 EVO TrajectoryPool.get_training_batch：每行一个 JSON 对象，
 * 包含 intent / localSteps / cloudSteps / gapAnalysis，已脱敏。
 */
export async function exportTrainingData(outputDir?: string): Promise<ExportResult> {
  const pairs = exportFallbackTrainingPairs(10000, true);
  if (pairs.length === 0) {
    return { dataPath: "", count: 0 };
  }

  // 记录本次导出的 maxCreatedAt，供训练成功后 markTrainingPairsConsumed 精确标记。
  // 只有 distill 路径记录，其他调用方（executor / dashboard）不记录，避免覆盖。
  recordExportMaxCreatedAt(pairs);

  const dir = outputDir || getSetting("DISTILL_OUTPUT_DIR") || getDataDir("distill");
  await mkdir(dir, { recursive: true });

  const timestamp = new Date().toISOString().replace(/[:.]/g, "-");
  const dataPath = join(dir, `training-${timestamp}.jsonl`);

  const lines = pairs.map((p) => JSON.stringify(pairToJsonl(p)));
  await writeFile(dataPath, lines.join("\n") + "\n", "utf8");

  logEvent({
    source: "agent",
    event: "distill.export",
    level: "info",
    message: `蒸馏：导出 ${pairs.length} 条训练对到 ${dataPath}`,
  });

  return { dataPath, count: pairs.length };
}

/**
 * 触发一次蒸馏训练运行。
 *
 * 流程：
 * 1. 检查阈值和命令配置
 * 2. 导出训练数据
 * 3. 替换命令占位符 {data} / {out}
 * 4. spawn 训练进程（detached）
 * 5. 记入 DB，进程退出时更新状态
 */
export async function triggerDistillRun(): Promise<TriggerResult> {
  let command: string;
  try {
    command = getSetting("DISTILL_TRAIN_COMMAND") || "";
  } catch (e) {
    const err = `读取训练命令设置失败：${e instanceof Error ? e.message : String(e)}`;
    logEvent({ source: "agent", level: "warn", event: "distill.trigger_failed", message: err });
    return { ok: false, error: err };
  }
  if (!command) {
    return { ok: false, error: "未配置训练命令（DISTILL_TRAIN_COMMAND）" };
  }

  let threshold: number;
  let state: DistillState;
  try {
    threshold = parseDistillMinPairs();
    state = getDistillState();
  } catch (e) {
    const err = `读取蒸馏状态失败：${e instanceof Error ? e.message : String(e)}`;
    logEvent({ source: "agent", level: "warn", event: "distill.trigger_failed", message: err });
    return { ok: false, error: err };
  }
  if (state.unconsumedPairs < threshold) {
    return {
      ok: false,
      error: `训练对不足：${state.unconsumedPairs} < ${threshold}（阈值）`,
    };
  }

  // 检查是否已有训练在运行（模块级 flag 防竞态：两个并发 triggerDistillRun
  // 都通过 DB 检查后各自 insert+spawn，会启动两个训练进程）
  if (triggerInProgress) {
    return { ok: false, error: "已有训练正在运行" };
  }
  let runningCount: number;
  try {
    runningCount =
      db
        .select({ n: sql<number>`count(*)` })
        .from(distillRuns)
        .where(eq(distillRuns.status, "running"))
        .get()?.n ?? 0;
  } catch (e) {
    const err = `检查运行中训练失败：${e instanceof Error ? e.message : String(e)}`;
    logEvent({ source: "agent", level: "warn", event: "distill.trigger_failed", message: err });
    return { ok: false, error: err };
  }
  if (runningCount > 0) {
    return { ok: false, error: "已有训练正在运行" };
  }
  triggerInProgress = true;
  try {
    // 导出训练数据
    let exported: ExportResult;
    try {
      exported = await exportTrainingData();
    } catch (e) {
      const err = `导出训练数据失败：${e instanceof Error ? e.message : String(e)}`;
      logEvent({ source: "agent", level: "warn", event: "distill.trigger_failed", message: err });
      return { ok: false, error: err };
    }
    if (exported.count === 0) {
      return { ok: false, error: "导出训练数据失败：无可用数据" };
    }

    // 输出目录
    let outputDir: string;
    try {
      outputDir = getSetting("DISTILL_OUTPUT_DIR") || getDataDir("distill", "output");
    } catch (e) {
      const err = `读取输出目录设置失败：${e instanceof Error ? e.message : String(e)}`;
      logEvent({ source: "agent", level: "warn", event: "distill.trigger_failed", message: err });
      return { ok: false, error: err };
    }
    try {
      await mkdir(outputDir, { recursive: true });
    } catch (e) {
      const err = `创建输出目录失败：${e instanceof Error ? e.message : String(e)}`;
      logEvent({ source: "agent", level: "warn", event: "distill.trigger_failed", message: err });
      return { ok: false, error: err };
    }

    // 替换占位符
    const resolvedCommand = command
      .replace(/\{data\}/g, exported.dataPath)
      .replace(/\{out\}/g, outputDir);

    // 创建 DB 记录
    const now = Date.now();
    let runId: number;
    try {
      runId = db
        .insert(distillRuns)
        .values({
          status: "pending",
          pairsCount: exported.count,
          dataPath: exported.dataPath,
          outputPath: outputDir,
          command: resolvedCommand,
          startedAt: now,
        })
        .returning({ id: distillRuns.id })
        .get().id;
    } catch (e) {
      const err = `创建训练运行记录失败：${e instanceof Error ? e.message : String(e)}`;
      logEvent({ source: "agent", level: "warn", event: "distill.trigger_failed", message: err });
      return { ok: false, error: err };
    }

    // spawn 训练进程
    try {
      const { shell, shellFlag } = resolveShell();
      const proc = spawn({
        cmd: [shell, shellFlag, resolvedCommand],
        cwd: outputDir,
        env: { ...(process.env as Record<string, string>), ...proxyChildEnv() },
        stdin: "ignore",
        stdout: "pipe",
        stderr: "pipe",
        detached: process.platform !== "win32",
        onExit: async (subprocess, exitCode, signalCode) => {
          // Bun 的 onExit 回调把 exitCode/signalCode 联合了 Signals 名称（string）。
          // 信号 / null 退出统一折算为 null，走失败路径 —— 与数字退出码语义一致。
          await handleProcessExit(
            runId,
            subprocess,
            typeof exitCode === "number" ? exitCode : null,
            typeof signalCode === "number" ? signalCode : null,
          );
        },
      });

      const pid = proc.pid;
      try {
        db.update(distillRuns)
          .set({ status: "running", pid, startedAt: now })
          .where(eq(distillRuns.id, runId))
          .run();
      } catch (e) {
        // DB 更新失败但进程已 spawn：kill 进程避免孤儿，标记 failed
        try {
          proc.kill("SIGTERM");
        } catch {
          /* 进程可能已退出 */
        }
        try {
          db.update(distillRuns)
            .set({
              status: "failed",
              stderr: `更新运行状态失败：${e instanceof Error ? e.message : String(e)}`,
              finishedAt: Date.now(),
            })
            .where(eq(distillRuns.id, runId))
            .run();
        } catch {
          /* DB 仍锁定，记录已在 insert 时创建 */
        }
        const err = `更新训练运行状态失败：${e instanceof Error ? e.message : String(e)}`;
        logEvent({
          source: "agent",
          level: "warn",
          event: "distill.trigger_failed",
          message: err,
          detail: { runId },
        });
        return { ok: false, error: err, runId };
      }

      runningProcesses.set(runId, {
        process: proc,
        kill: () => {
          try {
            // Linux: detached 进程必须杀整个进程组（kill(-pid)），
            // 否则训练框架 spawn 的 dataloader workers 等 become 孤儿进程占 VRAM。
            // Windows 不支持进程组 kill，退化为杀直接子进程。
            if (process.platform !== "win32" && pid) {
              try {
                process.kill(-pid, "SIGTERM");
              } catch {
                proc.kill("SIGTERM");
              }
            } else {
              proc.kill("SIGTERM");
            }
          } catch {
            // 进程可能已退出
          }
        },
      });

      logEvent({
        source: "agent",
        event: "distill.spawn",
        level: "info",
        message: `蒸馏：启动训练进程 pid=${pid} runId=${runId} 命令="${resolvedCommand}"`,
      });

      return { ok: true, runId, exported };
    } catch (err) {
      const errorMsg = err instanceof Error ? err.message : String(err);
      try {
        db.update(distillRuns)
          .set({ status: "failed", stderr: errorMsg, finishedAt: Date.now() })
          .where(eq(distillRuns.id, runId))
          .run();
      } catch {
        // DB 锁定：记录留在 pending，recoverDistillRuns 会在下次启动时清理
      }

      logEvent({
        source: "agent",
        event: "distill.spawn_error",
        level: "error",
        message: `蒸馏：启动训练进程失败：${errorMsg}`,
      });

      return { ok: false, error: errorMsg, runId };
    }
  } finally {
    triggerInProgress = false;
  }
}

/**
 * 处理训练进程退出。
 */
async function handleProcessExit(
  runId: number,
  subprocess: import("bun").Subprocess,
  exitCode: number | null,
  signalCode: number | null,
): Promise<void> {
  runningProcesses.delete(runId);

  // 整个函数在 onExit 异步回调中调用，任何未捕获异常都会成为 unhandled rejection
  // 致 process.exit(1)。DB 操作可能因锁竞争抛异常，必须兜底。
  let current: typeof distillRuns.$inferSelect | undefined;
  try {
    current = db.select().from(distillRuns).where(eq(distillRuns.id, runId)).get();
  } catch {
    // DB 锁定：无法检查 cancelled 状态，继续走完成/失败路径（最坏情况是覆盖 cancelled，可接受）
  }

  // cancelDistillRun 可能已将状态置为 cancelled，不覆盖
  if (current?.status === "cancelled") {
    logEvent({
      source: "agent",
      event: "distill.exit.cancelled",
      level: "info",
      message: `蒸馏：训练进程退出 runId=${runId}（已取消，不覆盖状态）`,
    });
    return;
  }

  // 读取 stdout / stderr（截断到最后 5000 字符）
  // detached 进程的子进程可能继承 pipe 不关闭，new Response(stream).text() 会永久挂起，
  // 导致 DB 记录卡在 running。加 5s 超时，超时后以已读内容继续。
  const STDOUT_TIMEOUT_MS = 5_000;
  let stdoutText = "";
  let stderrText = "";
  try {
    const stream = subprocess.stdout;
    if (stream && typeof stream !== "number") {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const text = await Promise.race([
        new Response(stream).text().catch(() => ""),
        new Promise<string>((resolve) => {
          timer = setTimeout(() => resolve(""), STDOUT_TIMEOUT_MS);
        }),
      ]);
      if (timer) clearTimeout(timer);
      stdoutText = text.slice(-5000);
    }
  } catch {
    // pipe 可能已关闭
  }
  try {
    const stream = subprocess.stderr;
    if (stream && typeof stream !== "number") {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const text = await Promise.race([
        new Response(stream).text().catch(() => ""),
        new Promise<string>((resolve) => {
          timer = setTimeout(() => resolve(""), STDOUT_TIMEOUT_MS);
        }),
      ]);
      if (timer) clearTimeout(timer);
      stderrText = text.slice(-5000);
    }
  } catch {
    // pipe 可能已关闭
  }

  const status = exitCode === 0 ? "completed" : "failed";
  const effectiveExitCode = exitCode ?? -1;

  // 更新前再检查一次：读取 stdout/stderr 的 await 期间 cancelDistillRun 可能已将状态置为 cancelled，
  // 此处同步检查（无 await）与下方 update 之间不会有异步切换，避免覆盖 cancelled 状态。
  let beforeUpdate: typeof distillRuns.$inferSelect | undefined;
  try {
    beforeUpdate = db.select().from(distillRuns).where(eq(distillRuns.id, runId)).get();
  } catch {
    // DB 锁定：跳过 cancelled 检查，尽力更新
  }
  if (beforeUpdate?.status === "cancelled") {
    logEvent({
      source: "agent",
      event: "distill.exit.cancelled",
      level: "info",
      message: `蒸馏：训练进程退出 runId=${runId}（已取消，不覆盖状态）`,
    });
    return;
  }

  try {
    db.update(distillRuns)
      .set({
        status,
        exitCode: effectiveExitCode,
        stdout: stdoutText,
        stderr: stderrText,
        finishedAt: Date.now(),
      })
      .where(eq(distillRuns.id, runId))
      .run();
  } catch (dbErr) {
    // DB 锁定：状态更新失败，记录日志但不抛异常（onExit 回调中抛异常致 unhandled rejection）
    logEvent({
      source: "agent",
      event: "distill.exit.db_update_failed",
      level: "error",
      message: `蒸馏：更新运行状态失败 runId=${runId}：${dbErr instanceof Error ? dbErr.message : String(dbErr)}`,
    });
    return;
  }

  // 训练成功才标记训练对为已消费。
  // 失败时不标记——下次导出仍会包含这些对，可重试训练。
  if (status === "completed") {
    try {
      markTrainingPairsConsumed();
    } catch {
      // 标记失败不阻断状态更新
    }
  }

  logEvent({
    source: "agent",
    event: "distill.exit",
    level: status === "completed" ? "info" : "error",
    message: `蒸馏：训练进程退出 runId=${runId} status=${status} exitCode=${effectiveExitCode} signal=${signalCode ?? "none"}`,
  });
}

/**
 * 列出最近的蒸馏训练运行。
 */
export function listDistillRuns(limit = 20): DistillRunInfo[] {
  const safeLimit = Math.max(1, Math.min(500, Math.trunc(limit) || 20));
  try {
    return db
      .select()
      .from(distillRuns)
      .orderBy(desc(distillRuns.createdAt))
      .limit(safeLimit)
      .all()
      .map(rowToInfo);
  } catch {
    return [];
  }
}

/**
 * 获取单次训练运行详情。
 */
export function getDistillRun(id: number): DistillRunInfo | null {
  try {
    const row = db.select().from(distillRuns).where(eq(distillRuns.id, id)).get();
    return row ? rowToInfo(row) : null;
  } catch {
    return null;
  }
}

/**
 * 取消正在运行的训练进程。
 */
export function cancelDistillRun(id: number): { ok: boolean; error?: string } {
  try {
    const run = db.select().from(distillRuns).where(eq(distillRuns.id, id)).get();
    if (!run) {
      return { ok: false, error: "运行记录不存在" };
    }
    if (run.status !== "running" && run.status !== "pending") {
      return { ok: false, error: `运行已结束（状态：${run.status}）` };
    }

    const entry = runningProcesses.get(id);
    if (entry) {
      entry.kill();
    }

    db.update(distillRuns)
      .set({ status: "cancelled", finishedAt: Date.now() })
      .where(eq(distillRuns.id, id))
      .run();

    runningProcesses.delete(id);
    return { ok: true };
  } catch (error) {
    const err = error instanceof Error ? error.message : String(error);
    logEvent({
      source: "agent",
      level: "warn",
      event: "distill.cancel_failed",
      message: err,
      detail: { id },
    });
    return { ok: false, error: err };
  }
}

/**
 * 启动时恢复：将 status=running 或 status=pending 的记录标记为 failed（进程已不在）。
 *
 * pending 也需要恢复：记录插入后、spawn 确认前若进程崩溃，记录会永久卡在 pending。
 */
export function recoverDistillRuns(): void {
  let stuck: (typeof distillRuns.$inferSelect)[] = [];
  try {
    stuck = db
      .select()
      .from(distillRuns)
      .where(inArray(distillRuns.status, ["running", "pending"]))
      .all();
  } catch {
    // DB 锁定：跳过恢复，下次启动再试
    return;
  }

  for (const run of stuck) {
    try {
      db.update(distillRuns)
        .set({
          status: "failed",
          stderr: (run.stderr ?? "") + "\n[系统恢复：进程在重启时不在了]",
          finishedAt: Date.now(),
        })
        .where(eq(distillRuns.id, run.id))
        .run();
    } catch {
      // DB 锁定：跳过这条，下次启动再试
    }
  }

  if (stuck.length > 0) {
    logEvent({
      source: "agent",
      event: "distill.recover",
      level: "warn",
      message: `蒸馏：恢复 ${stuck.length} 条中断的训练运行（标记为 failed）`,
    });
  }
}

/**
 * 自动触发检查（可由定时器或闲置检测调用）。
 *
 * 达到阈值 + 命令已配置 + 无运行中任务 → 自动触发。
 */
export async function checkAndAutoTrigger(): Promise<TriggerResult | null> {
  // 与自进化互斥：自进化在跑时跳过蒸馏触发（避免抢 GPU 算力）。
  try {
    if (getEvolutionState().running) return null;
  } catch {
    /* getSetting DB 锁定：保守跳过 */
  }
  const state = getDistillState();
  if (!state.canTrigger) {
    return null;
  }
  return triggerDistillRun();
}

// ---------------------------------------------------------------------------
// 自动触发定时器（供 index.ts 启动/停止）
// ---------------------------------------------------------------------------

let autoTriggerTicker: ReturnType<typeof setInterval> | null = null;

/**
 * 启动蒸馏自动触发定时器（重复调用无副作用）。
 *
 * 定时检查兜底对是否达到阈值，达到则自动触发训练。
 * 定时器已 unref，不阻塞应用退出。
 */
export function startDistillAutoTrigger(intervalMs?: number): void {
  if (autoTriggerTicker) return;
  try {
    const configured = intervalMs ?? Number(getSetting("DISTILL_AUTO_TRIGGER_INTERVAL_MS"));
    const interval = configured > 0 ? configured : 600_000;
    autoTriggerTicker = setInterval(() => {
      void checkAndAutoTrigger().catch((e) => {
        logEvent({
          source: "agent",
          event: "distill.auto_trigger_error",
          level: "warn",
          message: `蒸馏自动触发异常：${e instanceof Error ? e.message : String(e)}`,
        });
      });
    }, interval);
    (autoTriggerTicker as unknown as { unref?: () => void }).unref?.();
    logEvent({
      source: "agent",
      event: "distill.auto_trigger.started",
      level: "info",
      message: `蒸馏自动触发已启动（间隔 ${Math.round(interval / 1000)} 秒）`,
    });
  } catch (e) {
    logEvent({
      source: "agent",
      event: "distill.auto_trigger.start_failed",
      level: "warn",
      message: `蒸馏自动触发启动失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
}

/** 停止蒸馏自动触发定时器（幂等）。 */
export function stopDistillAutoTrigger(): void {
  if (!autoTriggerTicker) return;
  clearInterval(autoTriggerTicker);
  autoTriggerTicker = null;
}

/**
 * 杀死所有正在运行的训练进程（供 shutdown 调用）。
 *
 * 训练进程是 detached 的，应用关闭时不杀会变孤儿占 GPU/CPU。
 * recoverDistillRuns 只标记 failed，不杀进程。
 */
export function stopAllDistillProcesses(): void {
  for (const [runId, entry] of runningProcesses) {
    try {
      entry.kill();
    } catch {
      /* 进程可能已退出 */
    }
    try {
      db.update(distillRuns)
        .set({ status: "cancelled", finishedAt: Date.now() })
        .where(eq(distillRuns.id, runId))
        .run();
    } catch {
      /* DB 锁定：recoverDistillRuns 下次启动时清理 */
    }
    runningProcesses.delete(runId);
  }
}

// ---------------------------------------------------------------------------
// 辅助函数
// ---------------------------------------------------------------------------

function rowToInfo(row: typeof distillRuns.$inferSelect): DistillRunInfo {
  return {
    id: row.id,
    status: row.status,
    pairsCount: row.pairsCount,
    dataPath: row.dataPath,
    outputPath: row.outputPath,
    command: row.command,
    pid: row.pid,
    stdout: row.stdout,
    stderr: row.stderr,
    exitCode: row.exitCode,
    startedAt: row.startedAt,
    finishedAt: row.finishedAt,
    createdAt: row.createdAt,
  };
}

/**
 * 将兜底对转换为 JSONL 行格式。
 *
 * 对齐 SDFT 训练数据格式：每条包含 instruction + response（云端成功步骤）。
 */
function pairToJsonl(pair: FallbackTrainingPair): Record<string, unknown> {
  return {
    pairId: pair.pairId,
    intent: pair.intent,
    instruction: pair.intentText,
    response: pair.cloudSteps.join("\n"),
    localFail: {
      steps: pair.localSteps,
      error: pair.localError,
    },
    gapAnalysis: pair.gapAnalysis,
    createdAt: pair.createdAt,
  };
}
