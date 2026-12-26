import { describe, test, expect, beforeAll, afterAll } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import * as schema from "./db/schema";
import { join } from "node:path";
import { mkdtempSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import {
  recordDestructiveAudit,
  queryDestructiveAudit,
  rollbackDestructiveOp,
  _setAuditDb,
  type DestructiveOpDescription,
} from "./delete-safety-audit";
import { moveToTrash } from "./trash";
import { rmTree } from "./test-support/rm-tree";

const tmpDir = mkdtempSync(join(tmpdir(), "dsa-test-"));
const dbPath = join(tmpDir, "test.db");
const sqlite = new Database(dbPath);
sqlite.exec("PRAGMA journal_mode = WAL;");
const testDb = drizzle({ client: sqlite, schema });

const migrationsFolder = join(import.meta.dir, "db", "migrations");
migrate(testDb, { migrationsFolder });

beforeAll(() => {
  _setAuditDb(testDb);
});

afterAll(async () => {
  try {
    sqlite.close();
  } catch {}
  try {
    await rmTree(tmpDir);
  } catch {}
});

const baseDesc: DestructiveOpDescription = {
  opType: "dir_delete",
  targetPath: "/tmp/test",
  affectedCount: 10,
  estimatedSizeBytes: 1024,
  riskLevel: "high",
  recoverable: true,
  willLoseWhat: "10 个文件",
  sourceInstruction: "rm -rf /tmp/test",
};

describe("T4 破坏性操作审计", () => {
  describe("T4.1 recordDestructiveAudit", () => {
    test("写入返回 auditId", () => {
      const id = recordDestructiveAudit({
        description: baseDesc,
        conversationId: 1,
        decision: "once_allow",
        rollbackPointer: "trash-001",
      });
      expect(id).not.toBe("");
      expect(Number(id)).toBeGreaterThan(0);
    });

    test("sourceInstruction 脱敏密钥", () => {
      recordDestructiveAudit({
        description: { ...baseDesc, sourceInstruction: "rm -rf /path secret=abc123 token=xyz" },
        conversationId: 2,
        decision: "reject",
      });
      const rows = queryDestructiveAudit({ conversationId: 2 });
      expect(rows.length).toBe(1);
      expect(rows[0]!.sourceInstruction).not.toContain("abc123");
      expect(rows[0]!.sourceInstruction).not.toContain("xyz");
      expect(rows[0]!.sourceInstruction).toContain("[REDACTED]");
    });

    test("sourceInstruction 截断超长", () => {
      const long = "x".repeat(1000);
      recordDestructiveAudit({
        description: { ...baseDesc, sourceInstruction: long },
        conversationId: 3,
        decision: "once_allow",
      });
      const rows = queryDestructiveAudit({ conversationId: 3 });
      expect(rows[0]!.sourceInstruction!.length).toBe(500);
    });
  });

  describe("T4.2 queryDestructiveAudit", () => {
    test("按 conversationId 过滤", () => {
      recordDestructiveAudit({
        description: baseDesc,
        conversationId: 100,
        decision: "once_allow",
      });
      recordDestructiveAudit({
        description: baseDesc,
        conversationId: 101,
        decision: "once_allow",
      });
      const rows = queryDestructiveAudit({ conversationId: 100 });
      expect(rows.every((r) => r.conversationId === 100)).toBe(true);
      expect(rows.length).toBeGreaterThanOrEqual(1);
    });

    test("按 opType 过滤", () => {
      const rows = queryDestructiveAudit({ opType: "dir_delete" });
      expect(rows.every((r) => r.opType === "dir_delete")).toBe(true);
    });

    test("按 decision 过滤", () => {
      recordDestructiveAudit({ description: baseDesc, conversationId: 200, decision: "timeout" });
      const rows = queryDestructiveAudit({ decision: "timeout" });
      expect(rows.every((r) => r.decision === "timeout")).toBe(true);
      expect(rows.length).toBeGreaterThanOrEqual(1);
    });

    test("按时间范围过滤", () => {
      const now = Date.now();
      recordDestructiveAudit({
        description: baseDesc,
        conversationId: 300,
        decision: "once_allow",
      });
      const rows = queryDestructiveAudit({ since: now, until: now + 60000 });
      expect(rows.every((r) => r.createdAt! >= now && r.createdAt! <= now + 60000)).toBe(true);
    });

    test("按 createdAt 降序", () => {
      recordDestructiveAudit({
        description: baseDesc,
        conversationId: 400,
        decision: "once_allow",
      });
      recordDestructiveAudit({
        description: baseDesc,
        conversationId: 401,
        decision: "once_allow",
      });
      const rows = queryDestructiveAudit({ limit: 100 });
      for (let i = 1; i < rows.length; i++) {
        expect(rows[i]!.createdAt!).toBeLessThanOrEqual(rows[i - 1]!.createdAt!);
      }
    });

    test("limit 生效", () => {
      const rows = queryDestructiveAudit({ limit: 2 });
      expect(rows.length).toBeLessThanOrEqual(2);
    });
  });

  describe("T4.3 rollbackDestructiveOp", () => {
    test("审计记录不存在返回错误", async () => {
      const r = await rollbackDestructiveOp("999999");
      expect(r.ok).toBe(false);
      expect((r as { error: string }).error).toContain("不存在");
    });

    test("无回滚指针返回错误", async () => {
      const id = recordDestructiveAudit({
        description: baseDesc,
        conversationId: 500,
        decision: "reject",
      });
      const r = await rollbackDestructiveOp(id);
      expect(r.ok).toBe(false);
      expect((r as { error: string }).error).toContain("无回滚指针");
    });

    test("指针失效返回过期错误", async () => {
      const id = recordDestructiveAudit({
        description: baseDesc,
        conversationId: 501,
        decision: "once_allow",
        rollbackPointer: "nonexistent-trash-id",
      });
      const r = await rollbackDestructiveOp(id);
      expect(r.ok).toBe(false);
      expect((r as { error: string }).error).toContain("过期清理");
    });

    test("有效指针恢复成功", async () => {
      const target = join(tmpDir, "to-delete.txt");
      writeFileSync(target, "hello");
      const trashResult = moveToTrash(target, { source: "test", workspaceRoot: tmpDir });
      expect(trashResult.ok).toBe(true);
      if (!trashResult.ok) return;

      const id = recordDestructiveAudit({
        description: { ...baseDesc, targetPath: target },
        conversationId: 502,
        decision: "once_allow",
        rollbackPointer: trashResult.value.id,
      });
      const r = await rollbackDestructiveOp(id);
      expect(r.ok).toBe(true);
      if (r.ok) {
        expect(existsSync(r.restoredPath)).toBe(true);
      }
    });
  });
});
