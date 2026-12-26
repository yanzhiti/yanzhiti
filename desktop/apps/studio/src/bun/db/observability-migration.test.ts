import { describe, test, expect, afterAll } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import * as schema from "./schema";
import { join } from "node:path";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { rmTree } from "../test-support/rm-tree";

const tmpDir = mkdtempSync(join(tmpdir(), "b2-t1-obs-"));
const dbPath = join(tmpDir, "test.db");
const sqlite = new Database(dbPath);
sqlite.exec("PRAGMA journal_mode = WAL;");
const db = drizzle({ client: sqlite, schema });

const migrationsFolder = join(import.meta.dir, "migrations");
migrate(db, { migrationsFolder });

afterAll(async () => {
  sqlite.close();
  await rmTree(tmpDir);
});

describe("B2-T1 agent_events 可观测扩展", () => {
  test("agent_events 表含 4 个新字段", () => {
    const cols = sqlite.query("PRAGMA table_info(agent_events)").all() as { name: string }[];
    const names = cols.map((c) => c.name);
    expect(names).toContain("token_breakdown");
    expect(names).toContain("task_type");
    expect(names).toContain("cost_usd");
    expect(names).toContain("turn_id");
  });

  test("3 个新索引存在", () => {
    const idxs = sqlite.query("PRAGMA index_list(agent_events)").all() as { name: string }[];
    const names = idxs.map((i) => i.name);
    expect(names).toContain("agent_events_turn_id_idx");
    expect(names).toContain("agent_events_task_type_idx");
    expect(names).toContain("agent_events_created_at_idx");
  });

  test("可写入并读回新字段", () => {
    sqlite.exec(
      "INSERT INTO conversations (id, title, created_at, updated_at) " + "VALUES (1, 't', 0, 0);",
    );
    sqlite.exec(
      "INSERT INTO agent_events (conversation_id, kind, token_breakdown, task_type, cost_usd, turn_id, created_at) " +
        "VALUES (1, 'text', '{\"total\":100}', 'chat', 0.002, 'turn-1', 1000);",
    );
    const row = sqlite
      .query(
        "SELECT token_breakdown, task_type, cost_usd, turn_id FROM agent_events WHERE conversation_id = 1",
      )
      .get() as {
      token_breakdown: string;
      task_type: string;
      cost_usd: number;
      turn_id: string;
    };
    expect(row.token_breakdown).toBe('{"total":100}');
    expect(row.task_type).toBe("chat");
    expect(row.cost_usd).toBe(0.002);
    expect(row.turn_id).toBe("turn-1");
  });

  test("usage_turns 表建立 + 索引正确", () => {
    const cols = sqlite.query("PRAGMA table_info(usage_turns)").all() as { name: string }[];
    const names = cols.map((c) => c.name);
    expect(names).toContain("turn_id");
    expect(names).toContain("conversation_id");
    expect(names).toContain("account_id");
    expect(names).toContain("token_breakdown");
    expect(names).toContain("task_type");
    expect(names).toContain("duration_ms");
    expect(names).toContain("success");
    expect(names).toContain("cost_usd");
    expect(names).toContain("created_at");

    const idxs = sqlite.query("PRAGMA index_list(usage_turns)").all() as { name: string }[];
    const idxNames = idxs.map((i) => i.name);
    expect(idxNames).toContain("usage_turns_turn_id_idx");
    expect(idxNames).toContain("usage_turns_account_id_idx");
    expect(idxNames).toContain("usage_turns_conversation_id_idx");
    expect(idxNames).toContain("usage_turns_task_type_idx");
    expect(idxNames).toContain("usage_turns_created_at_idx");
  });

  test("usage_quotas 表建立 + 联合唯一索引", () => {
    const cols = sqlite.query("PRAGMA table_info(usage_quotas)").all() as { name: string }[];
    const names = cols.map((c) => c.name);
    expect(names).toContain("scope");
    expect(names).toContain("scope_id");
    expect(names).toContain("limit_tokens");
    expect(names).toContain("period");
    expect(names).toContain("exceed_policy");

    const idxs = sqlite.query("PRAGMA index_list(usage_quotas)").all() as { name: string }[];
    const idxNames = idxs.map((i) => i.name);
    expect(idxNames).toContain("usage_quotas_scope_scope_id_idx");
  });

  test("usage_turns 可写入并读回", () => {
    sqlite.exec(
      "INSERT INTO usage_turns (turn_id, conversation_id, account_id, token_breakdown, task_type, duration_ms, success, cost_usd, created_at) " +
        "VALUES ('turn-2', 1, 'acct-1', '{\"total\":200}', 'chat', 5000, 1, 0.001, 1000);",
    );
    const row = sqlite
      .query("SELECT turn_id, account_id, cost_usd FROM usage_turns WHERE turn_id = 'turn-2'")
      .get() as { turn_id: string; account_id: string; cost_usd: number };
    expect(row.turn_id).toBe("turn-2");
    expect(row.account_id).toBe("acct-1");
    expect(row.cost_usd).toBe(0.001);
  });

  test("usage_turns turn_id 唯一约束生效", () => {
    expect(() =>
      sqlite.exec(
        "INSERT INTO usage_turns (turn_id, conversation_id, account_id, token_breakdown, task_type, duration_ms, success, cost_usd, created_at) " +
          "VALUES ('turn-2', 1, 'acct-1', '{}', 'chat', 1000, 1, 0, 1000);",
      ),
    ).toThrow();
  });

  test("usage_quotas 联合唯一约束生效", () => {
    sqlite.exec(
      "INSERT INTO usage_quotas (scope, scope_id, limit_tokens, period, exceed_policy, created_at, updated_at) " +
        "VALUES ('account', 'acct-1', 1000000, 'daily', 'warn', 0, 0);",
    );
    expect(() =>
      sqlite.exec(
        "INSERT INTO usage_quotas (scope, scope_id, limit_tokens, period, exceed_policy, created_at, updated_at) " +
          "VALUES ('account', 'acct-1', 2000000, 'weekly', 'block', 0, 0);",
      ),
    ).toThrow();
  });
});
