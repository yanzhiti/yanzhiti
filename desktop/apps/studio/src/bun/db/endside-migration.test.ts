import { describe, test, expect, afterAll } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import * as schema from "./schema";
import { join } from "node:path";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { rmTree } from "../test-support/rm-tree";

const tmpDir = mkdtempSync(join(tmpdir(), "b6-endside-"));
const dbPath = join(tmpDir, "test.db");
const sqlite = new Database(dbPath);
sqlite.exec("PRAGMA journal_mode = WAL;");
const db = drizzle({ client: sqlite, schema });

const migrationsFolder = join(import.meta.dir, "migrations");
migrate(db, { migrationsFolder });

afterAll(async () => {
  sqlite.close();
  try {
    await rmTree(tmpDir);
  } catch {
    /* Windows */
  }
});

describe("B6 端侧基座表迁移", () => {
  test("wechat_messages 表建立 + 索引", () => {
    const cols = sqlite.query("PRAGMA table_info(wechat_messages)").all() as { name: string }[];
    const names = cols.map((c) => c.name);
    expect(names).toContain("message_id");
    expect(names).toContain("session_id");
    expect(names).toContain("signature");
    expect(names).toContain("persist_status");

    const idxs = sqlite.query("PRAGMA index_list(wechat_messages)").all() as { name: string }[];
    const idxNames = idxs.map((i) => i.name);
    expect(idxNames).toContain("wechat_messages_session_id_idx");
    expect(idxNames).toContain("wechat_messages_persist_status_idx");
  });

  test("swarm_tasks + swarm_trajectories 表建立", () => {
    const taskCols = sqlite.query("PRAGMA table_info(swarm_tasks)").all() as { name: string }[];
    expect(taskCols.map((c) => c.name)).toContain("task_id");
    expect(taskCols.map((c) => c.name)).toContain("status");

    const trajCols = sqlite.query("PRAGMA table_info(swarm_trajectories)").all() as {
      name: string;
    }[];
    expect(trajCols.map((c) => c.name)).toContain("task_id");
  });

  test("pr_deliveries 表建立 + 索引", () => {
    const cols = sqlite.query("PRAGMA table_info(pr_deliveries)").all() as { name: string }[];
    expect(cols.map((c) => c.name)).toContain("pr_url");
    expect(cols.map((c) => c.name)).toContain("ci_status");
    expect(cols.map((c) => c.name)).toContain("auto_fix_attempts");

    const idxs = sqlite.query("PRAGMA index_list(pr_deliveries)").all() as { name: string }[];
    expect(idxs.map((i) => i.name)).toContain("pr_deliveries_ci_status_idx");
  });

  test("hitl_review_items 表建立 + 索引", () => {
    const cols = sqlite.query("PRAGMA table_info(hitl_review_items)").all() as { name: string }[];
    expect(cols.map((c) => c.name)).toContain("item_id");
    expect(cols.map((c) => c.name)).toContain("kind");
    expect(cols.map((c) => c.name)).toContain("review_status");

    const idxs = sqlite.query("PRAGMA index_list(hitl_review_items)").all() as { name: string }[];
    expect(idxs.map((i) => i.name)).toContain("hitl_review_items_review_status_idx");
  });
});
