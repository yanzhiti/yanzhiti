/**
 * 真实任务队列（RealTaskQueue）—— 移植自 YANZHITI07 `real_task_queue.py`。
 *
 * 队列是**人工确认过**的真实任务源（失败/缺口/接线任务），不是合成遥测：
 *   - append-only / 状态原地改，不删历史行；写入走「临时文件 + rename」原子替换；
 *   - 目标文件必须落在沙箱白名单内（否则执行期硬门必拒，任务结构性不可达）；
 *   - in_progress 带租赁时间戳，超时的僵尸任务由 `reclaimStaleInProgress()` 回收为 pending。
 *
 * 字段：taskId, title, targetFiles[], acceptanceTest?, status, priority,
 *       evidence?, kind?, createdAt, resolvedAt?, startedAt?, startedTs?, resolution?
 */
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { checkWritable } from "./invariants";
import { dataPath, writeAtomic } from "./store";

export type TaskStatus = "pending" | "in_progress" | "resolved" | "failed";
const VALID_STATUS: TaskStatus[] = ["pending", "in_progress", "resolved", "failed"];
const DEFAULT_LEASE_SECONDS = 3600;

export interface RealTask {
  taskId: string;
  title: string;
  targetFiles: string[];
  acceptanceTest?: string;
  status: TaskStatus;
  priority: number;
  evidence?: string;
  kind?: string;
  createdAt: string;
  resolvedAt?: string;
  startedAt?: string;
  startedTs?: number;
  resolution?: string;
  [key: string]: unknown;
}

export function queuePath(): string {
  const env = (process.env.YZT_RSI_REAL_TASK_QUEUE ?? "").trim();
  if (env) return resolve(env);
  return dataPath("real-task-queue.jsonl");
}

export function leaseSeconds(): number {
  const raw = (process.env.YZT_RSI_REAL_TASK_LEASE_SECONDS ?? "").trim();
  const parsed = Number.parseFloat(raw);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : DEFAULT_LEASE_SECONDS;
}

function readRows(path: string): RealTask[] {
  try {
    if (!existsSync(path)) return [];
    const out: RealTask[] = [];
    for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
      const text = line.trim();
      if (!text) continue;
      try {
        const row: unknown = JSON.parse(text);
        if (typeof row === "object" && row !== null && typeof (row as RealTask).taskId === "string") {
          out.push(row as RealTask);
        }
      } catch {
        // 跳过坏行
      }
    }
    return out;
  } catch {
    return [];
  }
}

function writeRows(path: string, rows: RealTask[]): boolean {
  return writeAtomic(path, rows.map((r) => JSON.stringify(r)).join("\n") + (rows.length > 0 ? "\n" : ""));
}

export class RealTaskQueue {
  readonly path: string;

  constructor(path?: string) {
    this.path = path ?? queuePath();
  }

  loadAll(): RealTask[] {
    return readRows(this.path);
  }

  /** 新增一条任务（targetFiles 必须全部在沙箱白名单内，`whitelistOk` 随行记录）。 */
  add(input: {
    taskId?: string;
    title: string;
    targetFiles: string[];
    acceptanceTest?: string;
    priority?: number;
    evidence?: string;
    kind?: string;
  }): RealTask | undefined {
    try {
      const rows = this.loadAll();
      const id = input.taskId ?? `task-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
      if (rows.some((r) => r.taskId === id)) return undefined;
      const whitelistOk = input.targetFiles.every((f) => checkWritable(f).ok);
      const row: RealTask = {
        taskId: id,
        title: input.title,
        targetFiles: input.targetFiles,
        acceptanceTest: input.acceptanceTest,
        status: "pending",
        priority: input.priority ?? 5,
        evidence: input.evidence,
        kind: input.kind,
        createdAt: new Date().toISOString(),
        whitelistOk,
      };
      rows.push(row);
      return writeRows(this.path, rows) ? row : undefined;
    } catch {
      return undefined;
    }
  }

  /** 可执行的 pending 任务（白名单已确认）。 */
  eligiblePending(): RealTask[] {
    return this.loadAll().filter((r) => r.status === "pending" && r.whitelistOk === true);
  }

  /** 取优先级最高（数字最小）的一条 pending。 */
  nextPending(): RealTask | undefined {
    const rows = this.eligiblePending();
    rows.sort((a, b) => (a.priority ?? 99) - (b.priority ?? 99) || a.createdAt.localeCompare(b.createdAt));
    return rows[0] ? { ...rows[0] } : undefined;
  }

  private transition(taskId: string, status: TaskStatus, extra?: Partial<RealTask>): boolean {
    if (!VALID_STATUS.includes(status)) return false;
    const rows = this.loadAll();
    let hit = false;
    for (const row of rows) {
      if (row.taskId !== taskId) continue;
      row.status = status;
      if (status === "resolved") row.resolvedAt = new Date().toISOString();
      if (extra) Object.assign(row, extra);
      hit = true;
    }
    return hit && writeRows(this.path, rows);
  }

  markInProgress(taskId: string): boolean {
    return this.transition(taskId, "in_progress", {
      startedAt: new Date().toISOString(),
      startedTs: Date.now() / 1000,
    });
  }

  markResolved(taskId: string, extra?: Partial<RealTask>): boolean {
    return this.transition(taskId, "resolved", extra);
  }

  markFailed(taskId: string, reason = ""): boolean {
    return this.transition(taskId, "failed", { resolution: reason.slice(0, 300) });
  }

  /** 回收超时的 in_progress 僵尸任务为 pending（默认租赁 3600s）。 */
  reclaimStaleInProgress(lease = leaseSeconds(), nowTs = Date.now() / 1000): RealTask[] {
    const rows = this.loadAll();
    const reclaimed: RealTask[] = [];
    for (const row of rows) {
      if (row.status !== "in_progress") continue;
      const started = Number(row.startedTs ?? 0);
      if (!started || nowTs - started <= lease) continue;
      row.status = "pending";
      delete row.startedAt;
      delete row.startedTs;
      row.resolution = "lease_expired_reclaimed";
      reclaimed.push(row);
    }
    if (reclaimed.length > 0) writeRows(this.path, rows);
    return reclaimed;
  }

  stats(): { total: number; pending: number; inProgress: number; resolved: number; failed: number } {
    const rows = this.loadAll();
    return {
      total: rows.length,
      pending: rows.filter((r) => r.status === "pending").length,
      inProgress: rows.filter((r) => r.status === "in_progress").length,
      resolved: rows.filter((r) => r.status === "resolved").length,
      failed: rows.filter((r) => r.status === "failed").length,
    };
  }
}