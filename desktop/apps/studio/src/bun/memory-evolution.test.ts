import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { eq } from "drizzle-orm";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "./db/schema";
import { mockModulePartial } from "./test-mocks";
import { rmTree } from "./test-support/rm-tree";

/**
 * 记忆演化层单测：沿用 memory.test 的隔离套路（临时库 + mock ./db、./db/settings）。
 */
const tmpDb = join(tmpdir(), `memory-evolution-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });

const settingsMap: Record<string, string> = { MEMORY_ENABLED: "1" };
await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key: string) => settingsMap[key] ?? "",
  getNumericSetting: (key: string) => Number(settingsMap[key] ?? 0) || 0,
} as any);

const ME = await import("./memory-evolution");
const { memories } = await import("./db/schema");
const { predictConflictFactors } = await import("./conflict-factor-detector");

function insertRaw(values: Record<string, unknown> & { content: string }): number {
  return (db.insert(memories).values(values).returning({ id: memories.id }).get() as { id: number })
    .id;
}
function getRow(id: number) {
  return db.select().from(memories).where(eq(memories.id, id)).get() as any;
}

beforeEach(() => {
  db.delete(memories).run();
});
afterAll(async () => {
  try {
    await rmTree(tmpDb);
  } catch {}
});

describe("recordRecall", () => {
  test("命中即强化权重（封顶 10）并累加召回次数", () => {
    const id = insertRaw({ content: "喜欢简洁", category: "preference" });
    ME.recordRecall([id]);
    const r1 = getRow(id);
    expect(r1.weight).toBeCloseTo(1.15, 5);
    expect(r1.recallCount).toBe(1);
    // 反复命中直到触顶
    for (let i = 0; i < 20; i++) ME.recordRecall([id]);
    const r2 = getRow(id);
    expect(r2.weight).toBeLessThanOrEqual(10);
    expect(r2.recallCount).toBe(21);
  });
});

describe("decayMemories", () => {
  test("按真实经过时间衰减：偏好通道 1 天衰减 0.995，与维护频率无关", () => {
    const oneDayAgo = Date.now() - 86_400_000;
    const id = insertRaw({
      content: "偏好A",
      category: "preference",
      weight: 5,
      lastDecayedAt: oneDayAgo,
    });
    ME.decayMemories();
    const r = getRow(id);
    expect(r.weight).toBeCloseTo(5 * 0.995, 5);
    expect(r.lastDecayedAt).toBeGreaterThan(oneDayAgo);
  });

  test("刚写入的记忆（无衰减历史）不因反复维护被多次衰减", () => {
    const id = insertRaw({ content: "偏好A2", category: "preference", weight: 5 });
    ME.decayMemories();
    ME.decayMemories();
    expect(getRow(id).weight).toBe(5);
  });

  test("不应期内不衰减", () => {
    const id = insertRaw({
      content: "偏好B",
      category: "preference",
      weight: 5,
      refractoryUntil: Date.now() + 60_000,
    });
    ME.decayMemories();
    expect(getRow(id).weight).toBe(5);
  });
});

describe("crystallizeMemories", () => {
  test("权重+召回+反思验证+最小年龄达标才固化为本能", () => {
    const oldEnough = Date.now() - 8 * 86_400_000;
    const id = insertRaw({
      content: "被反复验证的偏好",
      category: "preference",
      weight: 6,
      recallCount: 12,
      reflectionVerified: 1,
      createdAt: oldEnough,
    });
    const res = ME.crystallizeMemories();
    expect(res.fired).toContain(id);
    expect(getRow(id).instinct).toBe(1);
  });

  test("新写入的记忆即使权重达标也不会立刻固化（防短期刷本能）", () => {
    const id = insertRaw({
      content: "刚写入的高权重偏好",
      category: "preference",
      weight: 9,
      recallCount: 50,
      reflectionVerified: 1,
    });
    ME.crystallizeMemories();
    expect(getRow(id).instinct).toBe(0);
  });

  test("未反思验证的不固化（避免过时事实变本能）", () => {
    const id = insertRaw({
      content: "只有权重够",
      category: "preference",
      weight: 9,
      recallCount: 50,
      reflectionVerified: 0,
    });
    ME.crystallizeMemories();
    expect(getRow(id).instinct).toBe(0);
  });
});

describe("detectConflict / reflectOnMemory", () => {
  test("相反陈述能检测出来（同主题约束）", () => {
    insertRaw({ content: "用户不吃辣", category: "preference" });
    const conflict = ME.detectConflict("用户现在吃辣了", "preference");
    expect(conflict).not.toBeNull();
    expect(conflict!.content).toContain("不吃辣");
  });

  test("无关主题不误报", () => {
    insertRaw({ content: "用户不吃辣", category: "preference" });
    const conflict = ME.detectConflict("用户喜欢蓝色", "preference");
    expect(conflict).toBeNull();
  });

  test("高优先级：反思推翻已固化本能时撤销固化，错误偏好不再常驻注入", async () => {
    const oldId = insertRaw({
      content: "用户不吃辣",
      category: "preference",
      weight: 8,
      instinct: 1,
      reflectionVerified: 1,
      createdAt: Date.now() - 30 * 86_400_000,
    });
    expect(getRow(oldId).instinct).toBe(1);
    const outcome = await ME.reflectOnMemory({
      content: "用户现在吃辣了",
      category: "preference",
      saveMemory: async ({ content, category }) => insertRaw({ content, category }),
    });
    expect(outcome.triggered).toBe(true);
    const old = getRow(oldId);
    expect(old.instinct).toBe(0);
    expect(old.reflectionVerified).toBe(0);
    expect(ME.instinctEntries(20).some((e) => e.id === oldId)).toBe(false);
  });

  test("反思：削弱旧记忆 + 写入新记忆 + 留认知日志", async () => {
    const oldId = insertRaw({ content: "用户不吃辣", category: "preference", weight: 4 });
    const before = getRow(oldId).weight;
    const outcome = await ME.reflectOnMemory({
      content: "用户现在吃辣了",
      category: "preference",
      saveMemory: async ({ content, category }) => insertRaw({ content, category }),
    });
    expect(outcome.triggered).toBe(true);
    expect(outcome.conflictWithId).toBe(oldId);
    // 旧记忆权重按冲突因子削弱（模型预测，非固定 0.5）
    const expected = predictConflictFactors("preference", before, 0);
    expect(getRow(oldId).weight).toBeCloseTo(before * expected.oldFactor, 3);
    // 新记忆已写入并标记为反思验证
    expect(outcome.newMemoryId).not.toBeNull();
    const nr = getRow(outcome.newMemoryId!);
    expect(nr.reflectionVerified).toBe(1);
    // 认知更新日志有记录
    expect(ME.listReflections(10).length).toBeGreaterThanOrEqual(1);
  });
});
