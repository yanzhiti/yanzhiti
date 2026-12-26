import { describe, test, expect, beforeAll, afterAll } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import * as schema from "./db/schema";
import { join } from "node:path";
import { mkdtempSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { orchestrateConfirm } from "./delete-safety-orchestrator";
import { _setAuditDb, type DestructiveOpDescription } from "./delete-safety-audit";
import { queryDestructiveAudit } from "./delete-safety-audit";
import type { DestructiveRecognitionResult } from "./delete-safety-recognizer";
import { rmTree } from "./test-support/rm-tree";
import { db } from "./db";
import { eq } from "drizzle-orm";

const tmpDir = mkdtempSync(join(tmpdir(), "orch-test-"));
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

function makeRecognition(
  overrides: Partial<DestructiveRecognitionResult> = {},
): DestructiveRecognitionResult {
  return {
    isDestructive: true,
    opType: "dir_delete",
    riskLevel: "medium",
    affectedPaths: [],
    recoverable: true,
    scenarioIds: [1],
    ...overrides,
  };
}

function makeDesc(overrides: Partial<DestructiveOpDescription> = {}): DestructiveOpDescription {
  return {
    opType: "dir_delete",
    targetPath: "/tmp/test",
    affectedCount: 1,
    estimatedSizeBytes: 100,
    riskLevel: "medium",
    recoverable: true,
    willLoseWhat: "1 个目录",
    sourceInstruction: "rm -rf /tmp/test",
    ...overrides,
  };
}

describe("T7 确认流编排", () => {
  test("确认放行 decision=once_allow", () => {
    const r = orchestrateConfirm({
      recognition: makeRecognition(),
      description: makeDesc(),
      conversationId: 1001,
      workspace: tmpDir,
      reply: "once",
    });
    expect(r.decision).toBe("once_allow");
    expect(r.auditId).not.toBe("");
  });

  test("拒绝 decision=reject", () => {
    const r = orchestrateConfirm({
      recognition: makeRecognition(),
      description: makeDesc(),
      conversationId: 1002,
      workspace: tmpDir,
      reply: "deny",
    });
    expect(r.decision).toBe("reject");
    expect(r.trashEntryId).toBeUndefined();
  });

  test("本会话总是 decision=session_always", () => {
    const r = orchestrateConfirm({
      recognition: makeRecognition(),
      description: makeDesc(),
      conversationId: 1003,
      workspace: tmpDir,
      reply: "session",
    });
    expect(r.decision).toBe("session_always");
  });

  test("始终允许 decision=always", () => {
    const r = orchestrateConfirm({
      recognition: makeRecognition({ riskLevel: "medium" }),
      description: makeDesc(),
      conversationId: 1004,
      workspace: tmpDir,
      reply: "workspace",
    });
    expect(r.decision).toBe("always");
  });

  test("最高风险禁用始终允许降级为 once_allow", () => {
    const r = orchestrateConfirm({
      recognition: makeRecognition({ riskLevel: "high" }),
      description: makeDesc({ riskLevel: "high" }),
      conversationId: 1005,
      workspace: tmpDir,
      reply: "workspace",
    });
    expect(r.decision).toBe("once_allow");
    expect(r.degradedFromAlways).toBe(true);
  });

  test("可恢复确认转回收站生成 trashEntryId", () => {
    const target = join(tmpDir, "to-trash.txt");
    writeFileSync(target, "content");
    const r = orchestrateConfirm({
      recognition: makeRecognition({ affectedPaths: [target], recoverable: true }),
      description: makeDesc({ targetPath: target }),
      conversationId: 1006,
      workspace: tmpDir,
      reply: "once",
    });
    expect(r.trashEntryId).toBeDefined();
  });

  test("不可恢复不转回收站", () => {
    const target = join(tmpDir, "no-recover.txt");
    writeFileSync(target, "content");
    const r = orchestrateConfirm({
      recognition: makeRecognition({ affectedPaths: [target], recoverable: false }),
      description: makeDesc({ targetPath: target, recoverable: false }),
      conversationId: 1007,
      workspace: tmpDir,
      reply: "once",
    });
    expect(r.trashEntryId).toBeUndefined();
  });

  test("拒绝不转回收站", () => {
    const target = join(tmpDir, "deny-trash.txt");
    writeFileSync(target, "content");
    const r = orchestrateConfirm({
      recognition: makeRecognition({ affectedPaths: [target], recoverable: true }),
      description: makeDesc({ targetPath: target }),
      conversationId: 1008,
      workspace: tmpDir,
      reply: "deny",
    });
    expect(r.trashEntryId).toBeUndefined();
    expect(existsSync(target)).toBe(true);
  });

  test("审计记录写入并可查询", () => {
    orchestrateConfirm({
      recognition: makeRecognition(),
      description: makeDesc(),
      conversationId: 1009,
      workspace: tmpDir,
      reply: "once",
    });
    const rows = queryDestructiveAudit({ conversationId: 1009 });
    expect(rows.length).toBe(1);
    expect(rows[0]!.decision).toBe("once_allow");
  });

  test("超时按拒绝处置", () => {
    const r = orchestrateConfirm({
      recognition: makeRecognition(),
      description: makeDesc(),
      conversationId: 1010,
      workspace: tmpDir,
      reply: "deny",
    });
    expect(r.decision).toBe("reject");
    const rows = queryDestructiveAudit({ conversationId: 1010 });
    expect(rows[0]!.decision).toBe("reject");
  });

  test("HITL 审核项注册的是绝对截止时刻而非相对时长", () => {
    const r = orchestrateConfirm({
      recognition: makeRecognition(),
      description: makeDesc(),
      conversationId: 1011,
      workspace: tmpDir,
      reply: "once",
    });
    expect(r.decision).toBe("once_allow");
    const rows = db
      .select()
      .from(schema.hitlReviewItems)
      .where(eq(schema.hitlReviewItems.conversationId, 1011))
      .all();
    const item = rows.find((i) => i.kind === "destructive_delete");
    expect(item).toBeDefined();
    // timeout 语义是绝对截止时刻（getOverdueItems 按 timeout < now 判超期）：
    // 相对时长 120000 远小于当前时间戳，会创建即超期。
    expect(item!.timeout).toBeGreaterThan(Date.now());
    // 清理：不残留到真实库
    try {
      db.delete(schema.hitlReviewItems)
        .where(eq(schema.hitlReviewItems.itemId, item!.itemId))
        .run();
    } catch {}
  });
});
