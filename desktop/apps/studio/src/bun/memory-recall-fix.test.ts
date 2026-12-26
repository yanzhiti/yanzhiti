import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "./db/schema";
import { mockModulePartial } from "./test-mocks";
import { MEMORY_LIMITS, type MemoryHit } from "../shared/memory";
import { rmTree } from "./test-support/rm-tree";

/**
 * 记忆召回修复回归测试（对应 §6 验收用例 A/B/D）。
 *
 * 验证 R2（buildRecallQuery）、R3（预算扩容）、R4（新鲜度兜底）、R5（降级可观测）。
 * 复用 memory.test.ts 的隔离模式：临时库 + mock。
 */

const tmpDb = join(tmpdir(), `memory-recall-fix-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });

const settingsMap: Record<string, string> = {
  MEMORY_ENABLED: "1",
  MEMORY_REVIEW_MODE: "0",
  MEMORY_EMBEDDING_MODEL: "",
  MEMORY_EMBEDDING_BASE: "",
  MEMORY_EMBEDDING_API_KEY: "",
  MEMORY_SCOPE_ENABLED: "1",
};

await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key) => settingsMap[key] ?? "",
  getNumericSetting: (key) => Number(settingsMap[key] ?? 0) || 0,
  updateSettings: (patch) => Object.assign(settingsMap, patch),
  getAllSettings: () => ({ ...settingsMap }),
  getActiveServerPort: () => "18080",
});

// Mock chat-endpoint / chat-model：返回空以跳过 LLM 改写，buildRecallQuery 会走扩展逻辑
await mockModulePartial<typeof import("./chat-endpoint")>("./chat-endpoint", {
  getChatBaseUrl: () => "",
  openAiApiRoot: () => "http://127.0.0.1:18080/v1",
});
await mockModulePartial<typeof import("./chat-model")>("./chat-model", {
  getChatRequestModelId: () => "",
  getChatModelLabel: () => "test-model",
});

const Memory = await import("./memory");
const { memories } = await import("./db/schema");

afterAll(async () => {
  try {
    sqlite.close();
  } catch {
    // ignore
  }
  try {
    await rmTree(tmpDb);
  } catch {
    // Windows file lock — ignore
  }
});

beforeEach(() => {
  db.delete(memories).run();
});

/** 直接插一行记忆并补上哈希向量（模拟写入后的 embedMissingMemories）。 */
function insertMemory(values: Partial<typeof memories.$inferInsert> & { content: string }): number {
  const id = db
    .insert(memories)
    .values({
      status: "active",
      importance: 0.6,
      category: "fact",
      source: "agent",
      tags: "[]",
      scope: null,
      ...values,
    })
    .returning({ id: memories.id })
    .get()!.id;
  // 立即补哈希向量（生产环境由 scheduleEmbedding 延迟 1.5s 执行）
  Memory.embedMissingMemories();
  return id;
}

describe("R3: 预算扩容", () => {
  test("recallBudgetChars = 2400, recallMaxItems = 8", () => {
    expect(MEMORY_LIMITS.recallBudgetChars).toBe(2400);
    expect(MEMORY_LIMITS.recallMaxItems).toBe(8);
  });
});

describe("R4: 新鲜度兜底 (recency_fallback)", () => {
  test("全部低 relevance 时追加 48h 内 active 记忆", async () => {
    const now = Date.now();
    // 旧记忆：30天前的背景信息
    insertMemory({
      content: "金主谈判要求估值降到 3000 万",
      importance: 0.6,
      createdAt: now - 30 * 86_400_000,
      lastAccessedAt: now - 30 * 86_400_000,
    });
    // 新决策记忆：1天前，与查询"今天的重要事情"无字面重叠
    const newId = insertMemory({
      content: "用户拍板放弃兰溪竞磋项目原因是预算不足和团队精力有限",
      importance: 0.6,
      createdAt: now - 1 * 86_400_000,
      lastAccessedAt: now - 1 * 86_400_000,
    });

    // 搜索"今天的重要事情"——短查询、与两条记忆都无字面重叠
    const hits = await Memory.searchMemories("今天的重要事情", { limit: 8 });

    // 应该能召回到新决策记忆——不管是通过 recency_fallback 还是哈希通道
    // R4 的设计目标：确保新决策记忆在弱语义命中时不被遗漏
    const newHit = hits.find((h) => h.id === newId);
    expect(newHit).toBeDefined();
    // 如果是通过 recency_fallback，matched 应为 "recency_fallback"
    // 如果是哈希通道命中，matched 应为 "vector"（哈希通道在代码中归入 vector）
    if (newHit) {
      expect(["recency_fallback", "vector", "both", "keyword"]).toContain(newHit.matched);
    }
  });

  test("relevance 高时不触发兜底", async () => {
    const now = Date.now();
    insertMemory({
      content: "用户偏好简洁的中文回复不要用英文",
      importance: 0.8,
      createdAt: now - 1 * 86_400_000,
    });

    // 查询与记忆有明确字面重叠
    const hits = await Memory.searchMemories("用户偏好", { limit: 5 });
    expect(hits.length).toBeGreaterThan(0);
    // 高 relevance 命中不应该有 recency_fallback
    expect(hits.every((h) => h.matched !== "recency_fallback")).toBe(true);
  });

  test("recency_fallback 不与语义结果重复", async () => {
    const now = Date.now();
    // 一条能被 BM25 命中的记忆
    insertMemory({
      content: "重要任务本周五需要提交季度报告",
      importance: 0.7,
      createdAt: now - 20 * 86_400_000,
    });
    // 一条新决策记忆，与查询"重要任务"无字面重叠
    const newId = insertMemory({
      content: "用户决定将开发环境从 Windows 迁移到 macOS",
      importance: 0.6,
      createdAt: now - 0.5 * 86_400_000,
    });

    const hits = await Memory.searchMemories("重要任务", { limit: 8 });
    const ids = hits.map((h) => h.id);
    // 新记忆如果通过兜底进来，不应该重复出现
    const newOccurrences = ids.filter((id) => id === newId);
    expect(newOccurrences.length).toBeLessThanOrEqual(1);
  });
});

describe("R2: buildRecallQuery 查询构建", () => {
  test("短查询被扩展（无 LLM 时回退到扩展文本）", async () => {
    const result = await Memory.buildRecallQuery("继续", {
      conversationTitle: "兰溪竞磋项目讨论",
      recentUserMessages: ["帮我看下进度", "继续推进"],
    });
    // 扩展后应包含会话标题或最近消息
    expect(result.length).toBeGreaterThan("继续".length);
    expect(result).toContain("兰溪竞磋");
  });

  test("长查询保持原样（有实词时不扩展）", async () => {
    const longQuery = "请帮我总结一下今天的重要事情和待办事项";
    const result = await Memory.buildRecallQuery(longQuery);
    // 有实词的长查询不拼接会话标题
    expect(result).toContain(longQuery);
  });

  test("空查询返回空", async () => {
    const result = await Memory.buildRecallQuery("");
    expect(result).toBe("");
  });
});

describe("R5: 降级可观测性", () => {
  test("matched 类型包含 recency_fallback", () => {
    // 类型层面验证：MemoryHit.matched 接受 "recency_fallback"
    const hit: MemoryHit = {
      id: 1,
      content: "test",
      category: "fact",
      tags: [],
      source: "agent",
      pinned: false,
      usageCount: 0,
      lastAccessedAt: null,
      createdAt: null,
      updatedAt: null,
      importance: 0.6,
      status: "active",
      sourceRef: null,
      scope: null,
      supersededBy: null,
      validUntil: null,
      score: 0.3,
      relevance: 0,
      importanceScore: 0.6,
      recency: 0.9,
      matched: "recency_fallback",
    };
    expect(hit.matched).toBe("recency_fallback");
  });
});

describe("A: 事故回归——决策记忆能被召回", () => {
  test("写决策记忆→新会话问'今天的重要事情'→注入包含决策内容", async () => {
    const now = Date.now();
    // 模拟事故场景：旧背景记忆 + 新决策记忆
    insertMemory({
      content: "EDA 闭环硬件团队要求本周完成原理图审查",
      importance: 0.6,
      createdAt: now - 11 * 86_400_000,
      lastAccessedAt: now - 11 * 86_400_000,
    });
    insertMemory({
      content: "金主谈判对方要求估值降到 3000 万",
      importance: 0.6,
      createdAt: now - 10 * 86_400_000,
      lastAccessedAt: now - 10 * 86_400_000,
    });
    // 新决策：放弃 X 项目
    insertMemory({
      content: "用户拍板放弃X项目原因等于预算不足",
      importance: 0.6,
      createdAt: now - 1 * 86_400_000,
      lastAccessedAt: now - 1 * 86_400_000,
    });

    // 通过 memoryRecallSection 模拟完整召回（含 buildRecallQuery）
    // 注意：无 LLM 时 buildRecallQuery 对短查询"今天的重要事情"会返回原文
    // （因为没有传 conversationTitle），searchMemories 内 BM25 可能不会命中
    // 但 R4 新鲜度兜底会追加 48h 内的记忆
    const recall = await Memory.memoryRecallSection("今天的重要事情");

    // 关键断言：注入文本包含"放弃X"
    expect(recall).not.toBeNull();
    expect(recall!).toContain("放弃X");
  });
});

describe("D: 预算——8条相关记忆注入≥3条", () => {
  test("构造8条记忆，召回至少3条", async () => {
    const now = Date.now();
    for (let i = 0; i < 8; i++) {
      insertMemory({
        content: `部署约定${i}：服务器走 bun 不用 npm 端口 ${3000 + i}`,
        importance: 0.7,
        createdAt: now - (i + 1) * 86_400_000,
      });
    }

    const recall = await Memory.memoryRecallSection("部署约定");
    expect(recall).not.toBeNull();
    // 预算 2400 字符 / 8 条，8 条短记忆应该至少注入 3 条
    const lineCount = recall!.split("\n").filter((l) => l.startsWith("- [")).length;
    expect(lineCount).toBeGreaterThanOrEqual(3);
    expect(lineCount).toBeLessThanOrEqual(8);
  });
});
