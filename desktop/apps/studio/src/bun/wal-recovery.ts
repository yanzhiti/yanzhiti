import { existsSync, mkdirSync, renameSync, rmSync, statSync, copyFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { Database } from "bun:sqlite";
import { logEvent } from "./app-log";

/**
 * 副本恢复：原位 `wal_checkpoint(TRUNCATE)` 失败时的兜底。
 *
 * 真实故障（2026-11-19）：应用被硬杀留下脏 WAL，下次启动 SQLite 在数据目录里
 * 做恢复截断时报 SQLITE_IOERR_TRUNCATE —— 应用在打开数据库的 import 阶段直接
 * 闪退、无任何日志，且每次失败重启都会再毒化一遍。同样的文件复制到别处就能
 * 正常恢复（现场被外部程序锁的是原位文件的截断操作）。
 *
 * 做法：把 db/-wal/-shm 复制到系统临时目录，在副本上让 SQLite 完成恢复 +
 * checkpoint（数据合并进副本主库），quick_check 通过后把原位三个文件挪进
 * db-backups/wal-recovery-<ts>/ 备份，再用副本主库替换回原位。已提交的事务
 * 一条不丢，原位脏 WAL 归零，下次启动不再进入恢复分支。
 */
export function recoverWalViaCopy(dbPath: string): { ok: boolean; reason?: string } {
  const walPath = `${dbPath}-wal`;
  const shmPath = `${dbPath}-shm`;
  const stamp = Date.now();
  const workDir = join(tmpdir(), `yanzhiti-wal-recovery-${stamp}-${process.pid}`);
  try {
    mkdirSync(workDir, { recursive: true });
    const name = basename(dbPath);
    const copyDb = join(workDir, name);
    copyFileSync(dbPath, copyDb);
    if (existsSync(walPath)) copyFileSync(walPath, `${copyDb}-wal`);
    if (existsSync(shmPath)) copyFileSync(shmPath, `${copyDb}-shm`);

    // 副本不受原目录文件锁影响：打开即触发恢复，再显式 checkpoint 截断
    const copy = new Database(copyDb);
    try {
      copy.exec("PRAGMA wal_checkpoint(TRUNCATE);");
      const chk = copy.query("PRAGMA quick_check").get() as { quick_check: string } | null;
      if (!chk || chk.quick_check !== "ok") {
        return { ok: false, reason: `副本 quick_check 未通过: ${JSON.stringify(chk)}` };
      }
    } finally {
      try {
        copy.close();
      } catch {}
    }

    // 原位三件套整体挪进备份目录（保留现场、可回滚），再用恢复好的副本主库替换
    const backupDir = join(dbPath, "..", "db-backups", `wal-recovery-${stamp}`);
    mkdirSync(backupDir, { recursive: true });
    for (const f of [dbPath, walPath, shmPath]) {
      if (existsSync(f)) renameSync(f, join(backupDir, basename(f)));
    }
    copyFileSync(copyDb, dbPath);
    return { ok: true };
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    return { ok: false, reason: msg };
  } finally {
    rmSync(workDir, { recursive: true, force: true });
  }
}

export function recoverWalCheckpointSync(dbPath: string): { recovered: boolean; reason?: string } {
  const walPath = `${dbPath}-wal`;
  if (!existsSync(walPath)) {
    return { recovered: false, reason: "无 WAL 文件" };
  }

  try {
    const walStat = statSync(walPath);
    if (walStat.size === 0) {
      return { recovered: false, reason: "WAL 文件为空" };
    }

    let db: Database;
    try {
      // 不传 options：bun:sqlite 1.4.3 在 Windows 上，若已有连接持有该 WAL 库，
      // 显式 readonly:false 会让第二个连接抛 SQLITE_MISUSE，恢复静默失败。
      db = new Database(dbPath);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      logEvent({
        level: "warn",
        source: "wal-recovery",
        event: "wal_open_failed",
        message: msg,
      });
      return { recovered: false, reason: `无法打开数据库: ${msg}` };
    }

    try {
      db.exec("PRAGMA wal_checkpoint(TRUNCATE);");
      db.close();
      return { recovered: true };
    } catch (e) {
      try {
        db.close();
      } catch {}
      const msg = e instanceof Error ? e.message : String(e);
      logEvent({
        level: "warn",
        source: "wal-recovery",
        event: "wal_checkpoint_failed",
        message: msg,
      });
      // 原位截断失败 ≠ 数据丢失：换到临时目录做副本恢复，保住 WAL 里已提交的事务
      const viaCopy = recoverWalViaCopy(dbPath);
      if (viaCopy.ok) {
        logEvent({
          level: "info",
          source: "wal-recovery",
          event: "wal_recovery_via_copy",
          message:
            "原位 checkpoint 失败，已通过副本恢复 WAL 数据并替换主库（原文件备份在 db-backups/wal-recovery-*）",
          detail: { dbPath },
        });
        return { recovered: true };
      }
      logEvent({
        level: "error",
        source: "wal-recovery",
        event: "wal_recovery_copy_failed",
        message: viaCopy.reason ?? "unknown",
        detail: { dbPath, checkpointError: msg },
      });
      return {
        recovered: false,
        reason: `WAL checkpoint 失败: ${msg}；副本恢复也失败: ${viaCopy.reason}`,
      };
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "warn",
      source: "wal-recovery",
      event: "wal_recovery_error",
      message: msg,
    });
    return { recovered: false, reason: `WAL 恢复异常: ${msg}` };
  }
}

export async function recoverWalCheckpoint(
  dbPath: string,
): Promise<{ recovered: boolean; reason?: string }> {
  return recoverWalCheckpointSync(dbPath);
}
