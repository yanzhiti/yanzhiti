import { describe, test, expect, afterAll } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import * as schema from "../db/schema";
import { join } from "node:path";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { rmTree } from "../test-support/rm-tree";

const tmpDir = mkdtempSync(join(tmpdir(), "b4-t1-judgment-"));
const dbPath = join(tmpDir, "test.db");
const sqlite = new Database(dbPath);
sqlite.exec("PRAGMA journal_mode = WAL;");
const db = drizzle({ client: sqlite, schema });

const migrationsFolder = join(import.meta.dir, "..", "db", "migrations");
migrate(db, { migrationsFolder });

afterAll(async () => {
  sqlite.close();
  try {
    await rmTree(tmpDir);
  } catch {
    // Windows 文件锁
  }
});

describe("B4-T1 judgment_ledger 表", () => {
  test("表存在且含核心字段", () => {
    const cols = sqlite.query("PRAGMA table_info(judgment_ledger)").all() as { name: string }[];
    const names = cols.map((c) => c.name);
    expect(names).toContain("point");
    expect(names).toContain("judge_version");
    expect(names).toContain("question_version");
    expect(names).toContain("question_id");
    expect(names).toContain("primitive_type");
    expect(names).toContain("answer");
    expect(names).toContain("confidence");
    expect(names).toContain("policy");
    expect(names).toContain("backend");
    expect(names).toContain("fallback");
    expect(names).toContain("latency_ms");
    expect(names).toContain("state_digest");
  });

  test("2 个索引存在", () => {
    const idxs = sqlite.query("PRAGMA index_list(judgment_ledger)").all() as { name: string }[];
    const names = idxs.map((i) => i.name);
    expect(names).toContain("judgment_ledger_point_idx");
    expect(names).toContain("judgment_ledger_created_at_idx");
  });

  test("可写入并读回", () => {
    sqlite.exec(
      "INSERT INTO judgment_ledger (point, judge_version, question_id, primitive_type, answer, confidence, policy, backend, fallback, latency_ms, state_digest, created_at) " +
        "VALUES ('tool_risk_gate', 'v1.0', 'q1', 'noul', '0.95', 0.9, 'pass', 'local_model', 0, 50, 'abc123', 1000);",
    );
    const row = sqlite
      .query(
        "SELECT point, judge_version, primitive_type, answer, policy, backend FROM judgment_ledger WHERE point = 'tool_risk_gate'",
      )
      .get() as {
      point: string;
      judge_version: string;
      primitive_type: string;
      answer: string;
      policy: string;
      backend: string;
    };
    expect(row.point).toBe("tool_risk_gate");
    expect(row.judge_version).toBe("v1.0");
    expect(row.primitive_type).toBe("noul");
    expect(row.answer).toBe("0.95");
    expect(row.policy).toBe("pass");
    expect(row.backend).toBe("local_model");
    sqlite.exec("DELETE FROM judgment_ledger WHERE point = 'tool_risk_gate';");
  });
});
