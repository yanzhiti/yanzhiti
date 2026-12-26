import { accessSync, constants, existsSync, statSync } from "fs";

import { logEvent } from "../app-log";

/**
 * SQLite「只读库」写失败的诊断与可读报错（规范见 docs/db-write-denied-guard-spec.md）。
 *
 * 真实故障（2026-12-07 17:56）：账号库主文件在 OS 层失去写权限（疑似外部工具改动），
 * WAL 模式下 `INSERT INTO conversations` 抛 `attempt to write a readonly database`，
 * 原始错误直透 UI 且无日志，完全无法排查。本模块三件事：识别只读类错误、
 * 落一条可诊断日志、把错误翻译成含路径与修复建议的可读文案。
 * 刻意不做的事：不改权限、不自动重试 —— 只读可能是外部工具的刻意状态。
 */

const READONLY_MESSAGE_RE = /readonly database/i;
const READONLY_CODE = "SQLITE_READONLY";

/** 只读类 SQLite 错误：消息匹配或 code 为 SQLITE_READONLY。 */
export function isReadonlyDbError(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error);
  if (READONLY_MESSAGE_RE.test(message)) return true;
  const code = (error as { code?: unknown } | null)?.code;
  return typeof code === "string" && code === READONLY_CODE;
}

/**
 * 纯诊断：库文件当前为什么写不了。三档 —— 文件不存在 / 无写权限（含权限与属主）/
 * 可写但仍只读（指向进程锁或卷只读）。不改任何文件状态。
 */
export function diagnoseWriteDenied(dbPath: string): string {
  if (!existsSync(dbPath)) {
    return `文件不存在：${dbPath}`;
  }
  try {
    accessSync(dbPath, constants.W_OK);
  } catch (fsErr) {
    const st = statSync(dbPath);
    return (
      `文件无写权限：${dbPath}（权限 ${(st.mode & 0o777).toString(8)}，` +
      `uid=${st.uid} gid=${st.gid}）`
    );
  }
  return `文件可写但仍报只读：${dbPath}（可能被其他进程锁定，或所在卷只读）`;
}

/**
 * 把只读写失败翻译成含路径与修复建议的错误并落日志。
 * 返回的 Error.message 直接进 UI 错误条，cause 保留原始错误供日志与调试。
 */
export function explainWriteDenied(error: unknown, dbPath: string, context: string): Error {
  const diagnosis = diagnoseWriteDenied(dbPath);
  logEvent({
    level: "error",
    source: "app", // 与 db/index.ts 的 db.open.failed / db.migrate.failed 同一来源约定
    event: "db.write.denied",
    message: diagnosis,
    detail: { dbPath, context, error: String(error) },
  });
  return new Error(
    `数据库写入被拒绝（文件只读）：${diagnosis}。\n` +
      `请检查是否有清理/同步/备份类工具在改动数据目录，修复文件权限（chmod 644）后重启应用。`,
    { cause: error },
  );
}
