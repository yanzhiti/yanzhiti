import { describe, expect, test } from "bun:test";

import {
  buildConsolidationTranscript,
  consolidationStateForTests,
  markConsolidationState,
  parseConsolidationCandidates,
  resetConsolidationStateForTests,
  shouldRunConsolidation,
  CONSOLIDATION_MIN_INTERVAL_MS,
  CONSOLIDATION_MIN_NEW_MESSAGES,
} from "./agent-memory-consolidation";

/**
 * 会话巩固的纯逻辑单测：LLM 输出解析 / 轨迹拼装 / 限频判定。
 * LLM 调用与 DB 路径不在此测（no_raise 由调用方的 fire-and-forget 保证）。
 */

describe("parseConsolidationCandidates", () => {
  test("标准输出：字段齐全收下，截断到 5 条", () => {
    const raw = JSON.stringify({
      memories: Array.from({ length: 7 }, (_, i) => ({
        content: `候选${i}`,
        category: "fact",
        confidence: 0.8,
      })),
    });
    const parsed = parseConsolidationCandidates(raw);
    expect(parsed).toHaveLength(5);
    expect(parsed[0]).toEqual({ content: "候选0", category: "fact", confidence: 0.8 });
  });

  test("非法类别降级 fact，非法置信度降级 0.6", () => {
    const raw = '{"memories":[{"content":"x","category":"购物","confidence":9}]}';
    expect(parseConsolidationCandidates(raw)[0]).toEqual({
      content: "x",
      category: "fact",
      confidence: 0.6,
    });
  });

  test("空内容 / 非对象条目 / 空数组 / 非 JSON 全部安全返回", () => {
    expect(parseConsolidationCandidates('{"memories":[{"content":""}]}')).toHaveLength(0);
    expect(parseConsolidationCandidates('{"memories":["x",null,42]}')).toHaveLength(0);
    expect(parseConsolidationCandidates('{"memories":[]}')).toHaveLength(0);
    expect(parseConsolidationCandidates("坏了不是 JSON")).toHaveLength(0);
    expect(parseConsolidationCandidates("")).toHaveLength(0);
  });

  test("带代码块与前后缀的输出可解析", () => {
    const raw =
      '提炼结果：\n```json\n{"memories":[{"content":"用户部署用 pnpm","category":"fact","confidence":0.9}]}\n```';
    expect(parseConsolidationCandidates(raw)[0]!.content).toBe("用户部署用 pnpm");
  });
});

describe("buildConsolidationTranscript", () => {
  test("前缀标注 + 空内容与已停止占位剔除", () => {
    const text = buildConsolidationTranscript([
      { role: "user", content: "  帮我  看看部署 \n" },
      { role: "assistant", content: "" },
      { role: "assistant", content: "_（已停止）_" },
      { role: "assistant", content: "部署脚本在 scripts/deploy.sh" },
    ]);
    expect(text).toBe("[用户] 帮我 看看部署\n[助手] 部署脚本在 scripts/deploy.sh");
  });

  test("单条超长截断（省略号 + 上限保护）", () => {
    const long = "很长的消息".repeat(200); // 1000 字 > 单条 600 截断
    const text = buildConsolidationTranscript([{ role: "assistant", content: long }]);
    expect(text).toContain("…");
    expect(text.length).toBeLessThanOrEqual(610); // [助手] + 600 截断 + 省略号
  });

  test("整体超预算从最旧一端丢，保住最新的拍板", () => {
    const rows = [
      { role: "user", content: "最早的被挤掉" },
      { role: "assistant", content: "中间消息" },
      { role: "user", content: "最新拍板：用 pnpm" },
    ];
    const text = buildConsolidationTranscript(rows, 30);
    // 最旧一条被丢；最新一条必须在（最近的话承载最新的拍板）
    expect(text).not.toContain("最早的被挤掉");
    expect(text).toContain("最新拍板：用 pnpm");
    expect(text.length).toBeLessThanOrEqual(30);
  });
});

describe("shouldRunConsolidation（限频判定）", () => {
  test("无状态（首次）→ 跑", () => {
    expect(shouldRunConsolidation(undefined, 100, 0, 1_000_000)).toBe(true);
  });

  test("间隔不够 → 不跑；间隔够了但没新消息 → 不跑", () => {
    const now = 10_000_000;
    const state = { at: now - CONSOLIDATION_MIN_INTERVAL_MS + 1_000, lastMessageId: 50 };
    expect(shouldRunConsolidation(state, 100, 10, now)).toBe(false);
    const mature = { at: now - CONSOLIDATION_MIN_INTERVAL_MS - 1_000, lastMessageId: 50 };
    expect(shouldRunConsolidation(mature, 50, 10, now)).toBe(false);
  });

  test("间隔够 + 新消息足量 → 跑；新消息不足 → 不跑", () => {
    const now = 10_000_000;
    const state = { at: now - CONSOLIDATION_MIN_INTERVAL_MS - 1_000, lastMessageId: 50 };
    expect(shouldRunConsolidation(state, 100, CONSOLIDATION_MIN_NEW_MESSAGES, now)).toBe(true);
    expect(shouldRunConsolidation(state, 100, CONSOLIDATION_MIN_NEW_MESSAGES - 1, now)).toBe(false);
  });

  test("latestMessageId 未推进（无新消息落库）→ 不跑", () => {
    const now = 10_000_000;
    const state = { at: now - CONSOLIDATION_MIN_INTERVAL_MS - 1_000, lastMessageId: 50 };
    expect(shouldRunConsolidation(state, 50, 5, now)).toBe(false);
  });
});

describe("markConsolidationState（限频状态推进）", () => {
  const now = 10_000_000;

  test("护栏未过 / 提炼失败：只推进游标，不启动 20 分钟间隔", () => {
    resetConsolidationStateForTests();
    markConsolidationState(7, 42, false, now);
    expect(consolidationStateForTests(7)).toEqual({ at: 0, lastMessageId: 42 });
    // 新消息攒够后立刻可跑，不再被 20 分钟限频挡住。
    expect(
      shouldRunConsolidation(
        consolidationStateForTests(7),
        50,
        CONSOLIDATION_MIN_NEW_MESSAGES,
        now + 1_000,
      ),
    ).toBe(true);
  });

  test("真正开始巩固：才写入时间戳并启动限频", () => {
    resetConsolidationStateForTests();
    markConsolidationState(8, 42, true, now);
    expect(consolidationStateForTests(8)).toEqual({ at: now, lastMessageId: 42 });
    expect(
      shouldRunConsolidation(
        consolidationStateForTests(8),
        50,
        CONSOLIDATION_MIN_NEW_MESSAGES,
        now + 1_000,
      ),
    ).toBe(false);
  });

  test("提炼失败回滚：把占位的时间戳清回 0", () => {
    resetConsolidationStateForTests();
    markConsolidationState(9, 42, true, now);
    markConsolidationState(9, 42, false, now);
    expect(consolidationStateForTests(9)).toEqual({ at: 0, lastMessageId: 42 });
  });
});
