import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "../db/schema";
import { mockModulePartial } from "../test-mocks";
import { rmTree } from "../test-support/rm-tree";

/**
 * 质量回归用例单测：CRUD + P1b 闭环（skillUsage failure → 转化 → 标注 → 回归）。
 * 隔离套路同 evolution.test。
 */
const tmpDb = join(tmpdir(), `quality-cases-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "../db/migrations") });

const settingsMap: Record<string, string> = {};
await mockModulePartial<typeof import("../db")>("./db", { db });
await mockModulePartial<typeof import("../db/settings")>("./db/settings", {
  getSetting: (key: string) => settingsMap[key] ?? "",
  getNumericSetting: (key: string) => Number(settingsMap[key] ?? 0) || 0,
} as any);
await mockModulePartial<typeof import("../app-log")>("./app-log", { logEvent: () => {} } as any);

const QC = await import("./quality-cases");
const EV = await import("./evolution");

beforeEach(() => {
  db.delete(schema.qualityCases).run();
  db.delete(schema.skillUsage).run();
  db.delete(schema.skillAuditLog).run();
});
afterAll(async () => {
  try {
    await rmTree(tmpDb);
  } catch {}
});

describe("createQualityCase", () => {
  test("创建带 expected 的用例 → annotated=true", () => {
    const r = QC.createQualityCase({ input: "你好", expected: "你好！" });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    const cases = QC.listQualityCases();
    expect(cases.length).toBe(1);
    expect(cases[0]!.input).toBe("你好");
    expect(cases[0]!.expected).toBe("你好！");
    expect(cases[0]!.annotated).toBe(true);
    expect(cases[0]!.source).toBe("manual");
  });

  test("创建不带 expected 的用例 → annotated=false（待标注）", () => {
    const r = QC.createQualityCase({ input: "测试输入" });
    expect(r.ok).toBe(true);
    const pending = QC.listPendingCases();
    expect(pending.length).toBe(1);
    expect(pending[0]!.annotated).toBe(false);
  });

  test("input 为空 → 拒绝", () => {
    const r = QC.createQualityCase({ input: "  " });
    expect(r.ok).toBe(false);
  });
});

describe("convertSkillFailureToCase（P1b 闭环入口）", () => {
  test("从 failure 记录转化成待标注用例", () => {
    EV.recordSkillEvent({ skillId: "sk1", outcome: "failure", note: "命令执行失败" });
    const usage = db.select().from(schema.skillUsage).all();
    expect(usage.length).toBe(1);

    const r = QC.convertSkillFailureToCase(usage[0]!.id);
    expect(r.ok).toBe(true);

    const cases = QC.listQualityCases();
    expect(cases.length).toBe(1);
    expect(cases[0]!.source).toBe("skill_failure");
    expect(cases[0]!.input).toBe("命令执行失败");
    expect(cases[0]!.annotated).toBe(false);
    expect(cases[0]!.skillId).toBe("sk1");
  });

  test("非 failure 记录 → 拒绝", () => {
    EV.recordSkillEvent({ skillId: "sk1", outcome: "success" });
    const usage = db.select().from(schema.skillUsage).all();
    const r = QC.convertSkillFailureToCase(usage[0]!.id);
    expect(r.ok).toBe(false);
  });

  test("同一条 skillUsage 去重", () => {
    EV.recordSkillEvent({ skillId: "sk1", outcome: "failure", note: "失败1" });
    const usage = db.select().from(schema.skillUsage).all();

    const r1 = QC.convertSkillFailureToCase(usage[0]!.id);
    const r2 = QC.convertSkillFailureToCase(usage[0]!.id);
    expect(r1.ok).toBe(true);
    expect(r2.ok).toBe(true);
    if (!r1.ok || !r2.ok) return;
    expect(r1.id).toBe(r2.id);
    expect(QC.listQualityCases().length).toBe(1);
  });

  test("不存在的 skillUsage → 拒绝", () => {
    const r = QC.convertSkillFailureToCase(99999);
    expect(r.ok).toBe(false);
  });
});

describe("convertAllSkillFailures", () => {
  test("批量转化某技能的所有 failure", () => {
    EV.recordSkillEvent({ skillId: "sk1", outcome: "failure", note: "失败1" });
    EV.recordSkillEvent({ skillId: "sk1", outcome: "failure", note: "失败2" });
    EV.recordSkillEvent({ skillId: "sk1", outcome: "success" });

    const r = QC.convertAllSkillFailures("sk1");
    expect(r.converted).toBe(2);
    expect(QC.listQualityCases().length).toBe(2);
  });

  test("重复调用不重复转化", () => {
    EV.recordSkillEvent({ skillId: "sk1", outcome: "failure", note: "失败1" });
    QC.convertAllSkillFailures("sk1");
    const r2 = QC.convertAllSkillFailures("sk1");
    expect(r2.converted).toBe(0);
  });
});

describe("annotateQualityCase", () => {
  test("标注待标注用例", () => {
    const r = QC.createQualityCase({ input: "测试" });
    expect(r.ok).toBe(true);
    if (!r.ok) return;

    const ann = QC.annotateQualityCase(r.id, "期望输出");
    expect(ann.ok).toBe(true);

    const annotated = QC.listAnnotatedCases();
    expect(annotated.length).toBe(1);
    expect(annotated[0]!.expected).toBe("期望输出");
  });

  test("空 expected → 拒绝", () => {
    const r = QC.createQualityCase({ input: "测试" });
    if (!r.ok) return;
    const ann = QC.annotateQualityCase(r.id, "  ");
    expect(ann.ok).toBe(false);
  });
});

describe("updateCaseResult + delete", () => {
  test("更新回归结果", () => {
    const r = QC.createQualityCase({ input: "测试", expected: "期望" });
    if (!r.ok) return;
    QC.updateCaseResult(r.id, "pass", 42);
    const cases = QC.listQualityCases();
    expect(cases[0]!.lastResult).toBe("pass");
    expect(cases[0]!.lastRunId).toBe(42);
  });

  test("删除用例", () => {
    const r = QC.createQualityCase({ input: "测试" });
    if (!r.ok) return;
    const d = QC.deleteQualityCase(r.id);
    expect(d.ok).toBe(true);
    expect(QC.listQualityCases().length).toBe(0);
  });
});

describe("P1b 完整闭环", () => {
  test("skillUsage failure → convert → annotate → listAnnotated → updateResult", () => {
    EV.recordSkillEvent({ skillId: "sk-buggy", outcome: "failure", note: "生成了错误的命令" });
    const usage = db.select().from(schema.skillUsage).all();

    const conv = QC.convertSkillFailureToCase(usage[0]!.id);
    expect(conv.ok).toBe(true);
    expect(QC.listPendingCases().length).toBe(1);
    expect(QC.listAnnotatedCases().length).toBe(0);

    if (!conv.ok) return;
    const ann = QC.annotateQualityCase(conv.id, "正确的命令");
    expect(ann.ok).toBe(true);
    expect(QC.listPendingCases().length).toBe(0);
    expect(QC.listAnnotatedCases().length).toBe(1);

    QC.updateCaseResult(conv.id, "pass", 100);
    const cases = QC.listAnnotatedCases();
    expect(cases[0]!.lastResult).toBe("pass");
    expect(cases[0]!.lastRunId).toBe(100);
  });
});
