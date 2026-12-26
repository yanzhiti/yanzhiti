import { describe, it, expect, beforeEach } from "bun:test";
import { db } from "./db";
import { eq } from "drizzle-orm";
import { memoryTriples, memories } from "./db/schema";

import {
  extractMemoryTriples,
  deleteMemoryTriples,
  listMemoryTriples,
  listTriplesForMemory,
  getMemoryGraphStats,
  memoryGraphSignals,
  findRelatedMemories,
  getEntityNeighbors,
  MEMORY_GRAPH_ENABLED_KEY,
} from "./agent-memory-graph";
import { getSetting, updateSettings } from "./db/settings";

beforeEach(() => {
  db.delete(memoryTriples).run();
  // 不清 memories 表，其他测试可能在用
  updateSettings({ [MEMORY_GRAPH_ENABLED_KEY]: "1" });
});

describe("agent-memory-graph", () => {
  function insertMemory(content: string): number {
    return db
      .insert(memories)
      .values({
        content,
        contentHash: `hash-${Date.now()}-${Math.random()}`,
        category: "fact",
        tags: "[]",
        source: "manual",
        sourceRef: "test",
        status: "active",
      })
      .returning({ id: memories.id })
      .get().id;
  }

  function insertTriple(subject: string, relation: string, object: string, memoryId: number): void {
    db.insert(memoryTriples).values({ subject, relation, object, memoryId, confidence: 1.0 }).run();
  }

  describe("listMemoryTriples", () => {
    it("空表返回空数组", () => {
      expect(listMemoryTriples()).toEqual([]);
    });

    it("插入后可查询", () => {
      const memId = insertMemory("用户偏好使用 TypeScript");
      insertTriple("用户", "偏好", "TypeScript", memId);

      const triples = listMemoryTriples();
      expect(triples.length).toBe(1);
      expect(triples[0]!.subject).toBe("用户");
      expect(triples[0]!.relation).toBe("偏好");
      expect(triples[0]!.object).toBe("TypeScript");
      expect(triples[0]!.memoryId).toBe(memId);
    });

    it("分页参数生效", () => {
      const memId = insertMemory("测试记忆");
      for (let i = 0; i < 5; i++) {
        insertTriple(`实体${i}`, "关系", `对象${i}`, memId);
      }
      expect(listMemoryTriples(2, 0).length).toBe(2);
      expect(listMemoryTriples(2, 2).length).toBe(2);
      expect(listMemoryTriples(100, 0).length).toBe(5);
    });
  });

  describe("listTriplesForMemory", () => {
    it("返回指定记忆的三元组", () => {
      const memId1 = insertMemory("记忆1");
      const memId2 = insertMemory("记忆2");
      insertTriple("A", "关系", "B", memId1);
      insertTriple("C", "关系", "D", memId1);
      insertTriple("E", "关系", "F", memId2);

      expect(listTriplesForMemory(memId1).length).toBe(2);
      expect(listTriplesForMemory(memId2).length).toBe(1);
      expect(listTriplesForMemory(99999)).toEqual([]);
    });
  });

  describe("deleteMemoryTriples", () => {
    it("删除指定记忆的所有三元组", () => {
      const memId = insertMemory("测试");
      insertTriple("A", "r", "B", memId);
      insertTriple("C", "r", "D", memId);

      expect(listTriplesForMemory(memId).length).toBe(2);
      deleteMemoryTriples(memId);
      expect(listTriplesForMemory(memId).length).toBe(0);
    });

    it("不影响其他记忆", () => {
      const memId1 = insertMemory("记忆1");
      const memId2 = insertMemory("记忆2");
      insertTriple("A", "r", "B", memId1);
      insertTriple("C", "r", "D", memId2);

      deleteMemoryTriples(memId1);
      expect(listTriplesForMemory(memId1).length).toBe(0);
      expect(listTriplesForMemory(memId2).length).toBe(1);
    });
  });

  describe("getMemoryGraphStats", () => {
    it("空表返回零统计", () => {
      const stats = getMemoryGraphStats();
      expect(stats.totalTriples).toBe(0);
      expect(stats.totalEntities).toBe(0);
      expect(stats.totalMemoriesWithTriples).toBe(0);
      expect(stats.avgTriplesPerMemory).toBe(0);
    });

    it("正确统计实体和三元组", () => {
      const memId = insertMemory("用户偏好 TypeScript，项目使用 Bun");
      insertTriple("用户", "偏好", "TypeScript", memId);
      insertTriple("项目", "使用", "Bun", memId);

      const stats = getMemoryGraphStats();
      expect(stats.totalTriples).toBe(2);
      expect(stats.totalEntities).toBe(4); // 用户, TypeScript, 项目, Bun
      expect(stats.totalMemoriesWithTriples).toBe(1);
      expect(stats.avgTriplesPerMemory).toBe(2);
    });
  });

  describe("memoryGraphSignals", () => {
    it("查询命中实体时加分", () => {
      const memId = insertMemory("用户偏好 TypeScript");
      insertTriple("用户", "偏好", "TypeScript", memId);

      const signals = memoryGraphSignals("TypeScript 有什么优势", [memId]);
      expect(signals.boosts.has(memId)).toBe(true);
      expect(signals.boosts.get(memId)!).toBeGreaterThan(0);
    });

    it("查询不命中实体时不加分", () => {
      const memId = insertMemory("用户偏好 TypeScript");
      insertTriple("用户", "偏好", "TypeScript", memId);

      const signals = memoryGraphSignals("今天天气怎么样", [memId]);
      expect(signals.boosts.has(memId)).toBe(false);
    });

    it("扩池：经三元组关联拉进新记忆", () => {
      const memId1 = insertMemory("用户偏好 TypeScript");
      const memId2 = insertMemory("TypeScript 是编程语言");
      insertTriple("用户", "偏好", "TypeScript", memId1);
      insertTriple("TypeScript", "属于", "编程语言", memId2);

      // 查询包含"用户"，候选只有 memId1，但经三元组应扩池到 memId2
      const signals = memoryGraphSignals("用户", [memId1]);
      expect(signals.expandedIds.length).toBeGreaterThan(0);
    });

    it("高优先级：归档/待确认记忆的三元组不参与加分与扩池", () => {
      const activeId = insertMemory("用户偏好 TypeScript");
      const archivedId = insertMemory("归档记忆偏好 Rust");
      db.update(memories).set({ status: "archived" }).where(eq(memories.id, archivedId)).run();
      const pendingId = insertMemory("待确认记忆偏好 Go");
      db.update(memories).set({ status: "pending" }).where(eq(memories.id, pendingId)).run();
      insertTriple("用户", "偏好", "TypeScript", activeId);
      insertTriple("归档实体", "偏好", "Rust", archivedId);
      insertTriple("待确认实体", "偏好", "Go", pendingId);

      const signals = memoryGraphSignals("用户 归档实体 待确认实体", [
        activeId,
        archivedId,
        pendingId,
      ]);
      expect(signals.boosts.has(activeId)).toBe(true);
      expect(signals.boosts.has(archivedId)).toBe(false);
      expect(signals.boosts.has(pendingId)).toBe(false);
    });

    it("开关关闭时返回空结果", () => {
      updateSettings({ [MEMORY_GRAPH_ENABLED_KEY]: "0" });
      const memId = insertMemory("测试");
      insertTriple("A", "r", "B", memId);

      const signals = memoryGraphSignals("A", [memId]);
      expect(signals.boosts.size).toBe(0);
      expect(signals.expandedIds.length).toBe(0);
    });

    it("空查询返回空结果", () => {
      const memId = insertMemory("测试");
      insertTriple("A", "r", "B", memId);
      const signals = memoryGraphSignals("", [memId]);
      expect(signals.boosts.size).toBe(0);
    });
  });

  describe("findRelatedMemories", () => {
    it("无三元组时返回空", () => {
      const memId = insertMemory("测试");
      expect(findRelatedMemories(memId)).toEqual([]);
    });

    it("hop 1：共享实体", () => {
      const memId1 = insertMemory("用户偏好 TypeScript");
      const memId2 = insertMemory("用户使用 Bun");
      insertTriple("用户", "偏好", "TypeScript", memId1);
      insertTriple("用户", "使用", "Bun", memId2);

      const related = findRelatedMemories(memId1, 1, 5);
      expect(related.length).toBeGreaterThan(0);
      expect(related.some((r) => r.memoryId === memId2)).toBe(true);
      expect(related[0]!.hops).toBe(1);
    });

    it("不返回自身", () => {
      const memId = insertMemory("用户偏好 TypeScript");
      insertTriple("用户", "偏好", "TypeScript", memId);

      const related = findRelatedMemories(memId);
      expect(related.every((r) => r.memoryId !== memId)).toBe(true);
    });
  });

  describe("getEntityNeighbors", () => {
    it("返回含该实体的所有记忆", () => {
      const memId1 = insertMemory("用户偏好 TypeScript");
      const memId2 = insertMemory("用户使用 Bun");
      insertTriple("用户", "偏好", "TypeScript", memId1);
      insertTriple("用户", "使用", "Bun", memId2);

      const neighbors = getEntityNeighbors("用户");
      expect(neighbors.length).toBe(2);
    });

    it("不存在的实体返回空", () => {
      expect(getEntityNeighbors("不存在的实体")).toEqual([]);
    });
  });
});

// ---------------------------------------------------------------------------
// 抽取失败 fail-closed：正文已变的记忆，抽取失败要清掉陈旧三元组
// ---------------------------------------------------------------------------
describe("extractMemoryTriples fail-closed", () => {
  function insertMemory(content: string): number {
    return db
      .insert(memories)
      .values({
        content,
        contentHash: `hash-${Date.now()}-${Math.random()}`,
        category: "fact",
        tags: "[]",
        source: "manual",
        sourceRef: "test",
        status: "active",
      })
      .returning({ id: memories.id })
      .get().id;
  }

  function insertTriple(subject: string, relation: string, object: string, memoryId: number): void {
    db.insert(memoryTriples).values({ subject, relation, object, memoryId, confidence: 1.0 }).run();
  }

  function setupBrokenEndpoint(): () => void {
    const origFetch = globalThis.fetch;
    const origBase = getSetting("VLLM_API_BASE");
    const origModel = getSetting("VLLM_MODEL_NAME");
    updateSettings({ VLLM_API_BASE: "http://127.0.0.1:9", VLLM_MODEL_NAME: "test-model" });
    globalThis.fetch = (async () => {
      throw new Error("network down");
    }) as unknown as typeof fetch;
    return () => {
      globalThis.fetch = origFetch;
      updateSettings({ VLLM_API_BASE: origBase ?? "", VLLM_MODEL_NAME: origModel ?? "" });
    };
  }

  it("抽取失败且内容已变更：清掉旧三元组（不留错误关联）", async () => {
    const restore = setupBrokenEndpoint();
    try {
      const memId = insertMemory("编辑后的新正文：偏好 TypeScript");
      insertTriple("旧实体", "偏好", "Rust", memId);
      const n = await extractMemoryTriples(memId, "编辑后的新正文：偏好 TypeScript", {
        clearStaleOnFailure: true,
      });
      expect(n).toBe(0);
      expect(listTriplesForMemory(memId)).toHaveLength(0);
    } finally {
      restore();
    }
  });

  it("内容未变时抽取失败：保留旧三元组（状态恢复场景，旧关联仍匹配正文）", async () => {
    const restore = setupBrokenEndpoint();
    try {
      const memId = insertMemory("未变更的正文：偏好 TypeScript");
      insertTriple("用户", "偏好", "TypeScript", memId);
      const n = await extractMemoryTriples(memId, "未变更的正文：偏好 TypeScript");
      expect(n).toBe(0);
      expect(listTriplesForMemory(memId)).toHaveLength(1);
    } finally {
      restore();
    }
  });
});
