/**
 * 历史迁移 when 值倒填造成的缺口修复（幂等垫片）。
 *
 * drizzle 的 SQLite migrator 只执行「__drizzle_migrations 最近一条的 created_at <
 * 迁移.when」的迁移，而 0006（conversations.pinned）与 0007（image_records）的
 * when 在旧项目时代被倒填到**小于 0005** —— 任何「已应用到 0005 或更晚、但从未
 * 应用过这两条」的存量库升级时会**永久跳过它们**（AGENTS.md 迁移规则的 Critical
 * 场景），随后 conversations 查询缺列、图片功能缺表，应用等于残废。
 *
 * 为什么不直接把 journal 里的 when 改正：那会让「已按旧 when 应用过 0006、还没
 * 应用 0007」的存量库重复执行 0006 —— ALTER TABLE ADD 列第二次执行报
 * duplicate column，迁移事务崩溃（正是 AGENTS.md Troubleshooting 里的
 * "Migration fails on startup"）。补执行与防重复对同一个 when 值不可兼得，
 * 所以这里改用存在性检查垫片：缺什么补什么。
 *
 * - 已有这两样（正常库 / 全新库）：PRAGMA 探测为 no-op，零开销；
 * - 缺列缺表的受害库：补上与 0006/0007 完全相同的 SQL；
 * - 不写 __drizzle_migrations 记录：保持 drizzle 的迁移账本不动，
 *   垫片每次启动幂等复查。
 *
 * 修改 0006/0007 的 SQL 内容时必须同步这里的副本（语义上它们是同一份迁移）。
 */
import { appendFileSync, existsSync, mkdirSync } from "fs";
import { join } from "path";

import type { Database } from "bun:sqlite";

import { getDataDir } from "../paths";
import { logEvent } from "../app-log";

export function repairSkippedMigrations(conn: Database): void {
  try {
    // 0006_right_champions：conversations.pinned
    // conversations 表本身不存在（全新库）时 PRAGMA 返回空数组 → 跳过，
    // 让 drizzle migrate 自己去建表，垫片不越权。
    const convCols = conn.query("PRAGMA table_info('conversations')").all() as Array<{
      name: string;
    }>;
    if (convCols.length > 0 && !convCols.some((c) => c.name === "pinned")) {
      conn.run("ALTER TABLE `conversations` ADD `pinned` integer DEFAULT 0 NOT NULL");
      logEvent({
        level: "warn",
        source: "app",
        event: "db.migrate.repair",
        message: "补执行被 when 倒填跳过的迁移 0006（conversations.pinned）",
      });
    }

    // 0007_add_image_records：image_records 表
    const hasImageRecords = conn
      .query("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_records'")
      .get();
    if (!hasImageRecords) {
      conn.run(`CREATE TABLE \`image_records\` (
\t\`id\` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
\t\`status\` text NOT NULL,
\t\`backend\` text,
\t\`model\` text,
\t\`prompt\` text,
\t\`negative_prompt\` text,
\t\`width\` integer,
\t\`height\` integer,
\t\`seed\` integer,
\t\`steps\` integer,
\t\`image_path\` text,
\t\`error\` text,
\t\`created_at\` integer
)`);
      logEvent({
        level: "warn",
        source: "app",
        event: "db.migrate.repair",
        message: "补执行被 when 倒填跳过的迁移 0007（image_records）",
      });
    }
  } catch (e) {
    // 垫片失败不能反过来挡住启动（migrate 已成功，缺列的库由这里尽力修复）；
    // 失败现场落统一日志 + 迁移错误日志双通道，与 db/index.ts 的 logMigrateFailure 一致。
    const message = `迁移缺口修复垫片失败：${e instanceof Error ? e.message : String(e)}`;
    logEvent({
      level: "error",
      source: "app",
      event: "db.migrate.repair_failed",
      message,
      detail: { error: e },
    });
    try {
      const dir = join(getDataDir(), "logs");
      if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
      appendFileSync(
        join(dir, "db-migrate-error.log"),
        `[${new Date().toISOString()}] ${message}\n\n`,
      );
    } catch {
      // ignore
    }
  }
}
