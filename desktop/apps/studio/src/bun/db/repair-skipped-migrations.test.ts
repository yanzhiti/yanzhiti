/**
 * 迁移缺口修复垫片（repairSkippedMigrations）的回归测试。
 *
 * 背景：0006（conversations.pinned）与 0007（image_records）的 when 值在旧项目
 * 时代被倒填到小于 0005 —— drizzle 的 SQLite migrator 只执行
 * 「__drizzle_migrations 最近一条 created_at < 迁移.when」的迁移，于是任何
 * 「已应用到 0005 或更晚、但从未应用过这两条」的存量库升级时会**永久跳过它们**。
 *
 * 垫片契约：缺列缺表就补（与迁移 SQL 一字不差）、已有就 no-op、
 * 垫片自身失败不抛（记日志），绝不写 __drizzle_migrations 记录。
 */
import { describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";

import { repairSkippedMigrations } from "./repair-skipped-migrations";

describe("repairSkippedMigrations：0006/0007 when 倒填缺口", () => {
  test("模拟受害库（0005 已应用、0006/0007 被跳过）：补列补表", () => {
    const db = new Database(":memory:");
    // conversations 表按 0005 时代的样子建出来（没有 pinned），并伪装 image_records 缺失。
    db.run("CREATE TABLE `conversations` (`id` integer PRIMARY KEY, `title` text)");
    db.run("INSERT INTO `conversations` (`id`, `title`) VALUES (1, '会话 A')");

    repairSkippedMigrations(db);

    const cols = db.query("PRAGMA table_info('conversations')").all() as Array<{ name: string }>;
    expect(cols.some((c) => c.name === "pinned")).toBe(true);
    const tables = db
      .query("SELECT name FROM sqlite_master WHERE type='table' AND name='image_records'")
      .all();
    expect(tables).toHaveLength(1);
    // 补列后旧行可读、默认值生效。
    const row = db.query("SELECT pinned FROM conversations WHERE id = 1").get() as {
      pinned: number;
    };
    expect(row.pinned).toBe(0);
    db.close();
  });

  test("正常库（列与表都在）：no-op 不抛错", () => {
    const db = new Database(":memory:");
    db.run(
      "CREATE TABLE `conversations` (`id` integer PRIMARY KEY, `pinned` integer DEFAULT 0 NOT NULL)",
    );
    db.run(`CREATE TABLE \`image_records\` (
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
    // 不抛异常即契约达成（no-op）。
    repairSkippedMigrations(db);
    const cols = db.query("PRAGMA table_info('conversations')").all() as Array<{ name: string }>;
    expect(cols.filter((c) => c.name === "pinned")).toHaveLength(1); // 没有重复加列
    db.close();
  });

  test("conversations 表不存在（全新库前夜）：不误建表", () => {
    const db = new Database(":memory:");
    repairSkippedMigrations(db);
    const conv = db
      .query("SELECT name FROM sqlite_master WHERE type='table' AND name='conversations'")
      .all();
    expect(conv).toHaveLength(0);
    db.close();
  });

  test("垫片失败不抛（把异常吞成日志事件）", () => {
    // 只读文件库强制让 CREATE/ALTER 失败，验证垫片兜底不抛
    // （:memory: 不能以 readonly 打开；readonly 不能与 create 同用，先建好再开只读）。
    const { mkdtempSync, rmSync } = require("fs") as typeof import("fs");
    const { tmpdir } = require("os") as typeof import("os");
    const { join } = require("path") as typeof import("path");
    const dir = mkdtempSync(join(tmpdir(), "yz-mig-repair-"));
    const seed = new Database(join(dir, "ro.db"), { create: true });
    seed.close();
    const db = new Database(join(dir, "ro.db"), { readonly: true });
    try {
      expect(() => repairSkippedMigrations(db)).not.toThrow();
    } finally {
      db.close();
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
