import { describe, test, expect, afterAll } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import * as schema from "./schema";
import { eq } from "drizzle-orm";
import { join } from "node:path";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { rmTree } from "../test-support/rm-tree";

const tmpDir = mkdtempSync(join(tmpdir(), "dsa-schema-"));
const dbPath = join(tmpDir, "test.db");
const sqlite = new Database(dbPath);
sqlite.exec("PRAGMA journal_mode = WAL;");
const db = drizzle({ client: sqlite, schema });

const migrationsFolder = join(import.meta.dir, "migrations");
migrate(db, { migrationsFolder });

afterAll(async () => {
  try {
    sqlite.close();
  } catch {}
  try {
    await rmTree(tmpDir);
  } catch {}
});

describe("T1.3 delete_safety_audit 建表验证", () => {
  test("表含全部 10 个字段", () => {
    const cols = sqlite.query("PRAGMA table_info(delete_safety_audit)").all() as { name: string }[];
    const names = cols.map((c) => c.name);
    expect(names).toContain("id");
    expect(names).toContain("conversation_id");
    expect(names).toContain("confirm_request_id");
    expect(names).toContain("op_type");
    expect(names).toContain("target_path");
    expect(names).toContain("risk_level");
    expect(names).toContain("decision");
    expect(names).toContain("rollback_pointer");
    expect(names).toContain("anomaly_flag");
    expect(names).toContain("source_instruction");
    expect(names).toContain("created_at");
  });

  test("5 个索引存在", () => {
    const idxs = sqlite.query("PRAGMA index_list(delete_safety_audit)").all() as { name: string }[];
    const names = idxs.map((i) => i.name);
    expect(names).toContain("delete_safety_audit_conversation_id_idx");
    expect(names).toContain("delete_safety_audit_op_type_idx");
    expect(names).toContain("delete_safety_audit_decision_idx");
    expect(names).toContain("delete_safety_audit_created_at_idx");
    expect(names).toContain("delete_safety_audit_confirm_request_id_idx");
  });

  test("可插入并按各字段查询", () => {
    const inserted = db
      .insert(schema.deleteSafetyAudit)
      .values({
        conversationId: 42,
        confirmRequestId: "req-001",
        opType: "dir_delete",
        targetPath: "/tmp/test",
        riskLevel: "high",
        decision: "once_allow",
        rollbackPointer: "trash-abc",
        sourceInstruction: "rm -rf /tmp/test",
      })
      .returning()
      .all()[0]!;
    expect(inserted.id).toBeGreaterThan(0);
    expect(inserted.opType).toBe("dir_delete");

    const byConv = db
      .select()
      .from(schema.deleteSafetyAudit)
      .where(eq(schema.deleteSafetyAudit.conversationId, 42))
      .all();
    expect(byConv.length).toBe(1);

    const byOpType = db
      .select()
      .from(schema.deleteSafetyAudit)
      .where(eq(schema.deleteSafetyAudit.opType, "dir_delete"))
      .all();
    expect(byOpType.length).toBe(1);

    const byDecision = db
      .select()
      .from(schema.deleteSafetyAudit)
      .where(eq(schema.deleteSafetyAudit.decision, "once_allow"))
      .all();
    expect(byDecision.length).toBe(1);

    const byConfirmId = db
      .select()
      .from(schema.deleteSafetyAudit)
      .where(eq(schema.deleteSafetyAudit.confirmRequestId, "req-001"))
      .all();
    expect(byConfirmId.length).toBe(1);
  });
});
