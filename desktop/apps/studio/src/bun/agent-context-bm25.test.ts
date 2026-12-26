/**
 * BM25 上下文精选单元测试。
 *
 * 覆盖：
 * - extractQueryTerms：中英文分词、停用词过滤、空输入
 * - bm25Score：词频、文档长度归一化、空查询
 * - rankByRelevance：受保护集合、分数排序、fail-open
 */
import { describe, expect, test } from "bun:test";
import {
  computeLowRelevanceIndices,
  extractNamedFiles,
  rankByRelevance,
  type ToolResultEntry,
} from "./agent-context-bm25";

describe("BM25 rankByRelevance", () => {
  test("空目标 → 所有分数为 0，保持原序", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "a", text: "foo", index: 0, protected: false },
      { toolName: "b", text: "bar", index: 1, protected: false },
    ];
    const { ranked, scores } = rankByRelevance(entries, "");
    expect(ranked).toEqual(entries);
    expect(scores.get(0)).toBe(0);
    expect(scores.get(1)).toBe(0);
  });

  test("空列表 → 空列表", () => {
    const { ranked, scores } = rankByRelevance([], "some goal");
    expect(ranked).toEqual([]);
    expect(scores.size).toBe(0);
  });

  test("单条目 → 原样返回", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "bash", text: "output", index: 0, protected: false },
    ];
    const { ranked } = rankByRelevance(entries, "test");
    expect(ranked).toEqual(entries);
  });

  test("受保护条目永远排前", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "unrelated", text: "zzzzzzz", index: 0, protected: false },
      { toolName: "related", text: "auth bug fix", index: 1, protected: false },
      { toolName: "user_msg", text: "fix auth bug", index: 2, protected: true },
    ];
    const { ranked } = rankByRelevance(entries, "fix auth bug");
    expect(ranked[0]!.protected).toBe(true);
  });

  test("非受保护条目按 BM25 分数降序排列", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "a", text: "completely unrelated content about npm", index: 0, protected: false },
      { toolName: "b", text: "the auth bug is in canAccess function", index: 1, protected: false },
      { toolName: "c", text: "more unrelated stuff about docker", index: 2, protected: false },
    ];
    const { ranked, scores } = rankByRelevance(entries, "auth bug canAccess");
    expect(ranked[0]!.toolName).toBe("b");
    expect(scores.get(1)!).toBeGreaterThan(scores.get(0)!);
    expect(scores.get(1)!).toBeGreaterThan(scores.get(2)!);
  });

  test("全受保护 → 保持原相对顺序", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "a", text: "x", index: 0, protected: true },
      { toolName: "b", text: "y", index: 1, protected: true },
    ];
    const { ranked } = rankByRelevance(entries, "goal");
    expect(ranked[0]!.index).toBe(0);
    expect(ranked[1]!.index).toBe(1);
  });

  test("中文目标正确提取 2-gram 查询词", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "a", text: "权限检查模块的测试", index: 0, protected: false },
      { toolName: "b", text: "完全无关的内容", index: 1, protected: false },
    ];
    const { ranked, scores } = rankByRelevance(entries, "修复权限检查bug");
    expect(scores.get(0)!).toBeGreaterThan(scores.get(1)!);
    expect(ranked[0]!.toolName).toBe("a");
  });

  test("英文目标正确提取查询词（过滤停用词）", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "a", text: "the implementation of the auth module", index: 0, protected: false },
      { toolName: "b", text: "completely unrelated", index: 1, protected: false },
    ];
    const { ranked, scores } = rankByRelevance(entries, "fix the auth module implementation");
    expect(scores.get(0)!).toBeGreaterThan(scores.get(1)!);
    expect(ranked[0]!.toolName).toBe("a");
  });

  test("混合中英文目标", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "a", text: "修复 auth module 的权限 check", index: 0, protected: false },
      { toolName: "b", text: "unrelated content", index: 1, protected: false },
    ];
    const { ranked, scores } = rankByRelevance(entries, "修复 auth module 权限 check bug");
    expect(scores.get(0)!).toBeGreaterThan(scores.get(1)!);
    expect(ranked[0]!.toolName).toBe("a");
  });

  test("受保护条目分数为 Infinity", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "user", text: "task description", index: 0, protected: true },
      { toolName: "tool", text: "result", index: 1, protected: false },
    ];
    const { scores } = rankByRelevance(entries, "task");
    expect(scores.get(0)).toBe(Infinity);
    expect(scores.get(1)).not.toBe(Infinity);
  });

  test("相同分数条目保持稳定排序", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "a", text: "x", index: 0, protected: false },
      { toolName: "b", text: "y", index: 1, protected: false },
    ];
    const { ranked } = rankByRelevance(entries, "completely_absent_query");
    expect(ranked[0]!.index).toBe(0);
    expect(ranked[1]!.index).toBe(1);
  });
});

/**
 * 当前文件豁免：正在读取的文件即使 BM25 零相关，也不得进「优先丢弃」集合。
 * conv25/26/27 的软目标是「学习源码」，读 docs/architecture.md 的结果与
 * 目标字面零重合 → 被 BM25 标记零相关优先裁掉，模型再也拿不到刚读的内容。
 */
describe("BM25 当前文件豁免（零相关优先丢弃）", () => {
  test("从目标与清单文本提取点名文件（含 Windows 路径）", () => {
    const files = extractNamedFiles([
      "学习 docs/architecture.md 和 AGENTS.md",
      "D:\\YANZHITIDESK10\\apps\\studio\\src\\bun\\agent.ts",
    ]);
    expect(files.has("docs/architecture.md")).toBe(true);
    expect(files.has("agent.ts")).toBe(true); // basename 也算命中
    expect(files.has("AGENTS.md")).toBe(true);
  });

  test("正在读取的文件结果零相关也不被标记淘汰", () => {
    const entries: ToolResultEntry[] = [
      {
        toolName: "tool",
        text: "   1 | # Architecture\n   2 | ...",
        index: 5,
        protected: false,
        path: "docs/architecture.md",
      },
      { toolName: "tool", text: "完全无关的噪声输出 zzz", index: 6, protected: false },
    ];
    const scores = new Map([
      [5, 0],
      [6, 0],
    ]);
    const named = extractNamedFiles(["学习 docs/architecture.md"]);
    const low = computeLowRelevanceIndices(entries, scores, named);
    expect(low.has(5)).toBe(false); // 点名文件的读取结果 → 豁免
    expect(low.has(6)).toBe(true); // 真无关条目 → 仍淘汰
  });

  test("无 path 字段时按文本里的文件名兜底豁免", () => {
    const entries: ToolResultEntry[] = [
      {
        toolName: "tool",
        text: "AGENTS.md 内容：先搜后做……",
        index: 3,
        protected: false,
      },
    ];
    const low = computeLowRelevanceIndices(
      entries,
      new Map([[3, 0]]),
      extractNamedFiles(["阅读 AGENTS.md"]),
    );
    expect(low.has(3)).toBe(false);
  });

  test("无点名文件时行为与旧版一致（所有零相关都淘汰）", () => {
    const entries: ToolResultEntry[] = [
      { toolName: "tool", text: "zzz", index: 0, protected: false },
    ];
    const low = computeLowRelevanceIndices(entries, new Map([[0, 0]]), new Set());
    expect(low.has(0)).toBe(true);
  });
});
