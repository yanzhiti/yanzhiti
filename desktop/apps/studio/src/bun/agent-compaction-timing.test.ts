/**
 * P4 压缩时机决策单测：计划步边界判定、动态成本门的门限与推迟规则。
 *
 * 三个函数都是纯函数（不碰 DB / 网络），直接喂普通对象 —— 边界规则与门限
 * 数学一旦写错，线上只会表现为"长会话越跑越慢"或"莫名多压几次"，肉眼难查，
 * 所以这里把每条规则都钉死。
 */
import { describe, expect, test } from "bun:test";

import {
  COMPACTION_SAFETY_RATIO,
  DEFAULT_CACHE_RATIO,
  MARGIN_CAP,
  MARGIN_STEP,
  compactionMargin,
  evaluateCompactionGate,
  isAtStepBoundary,
    shouldSkipTrimOnDefer,
    staticOverheadBlocksCompaction,
} from "./agent-compaction-timing";

/**
 * 「固定开销撑爆窗口」判定。
 *
 * 现场：16k 窗口的 4B 模型 + 未配工具路由 → 122 个工具全挂，请求 32319 tokens，
 * 历史只有一句 hello；压缩重试 6 次全败、白等 5.8 秒。这条判定就是让那种情况
 * 第一次就停下，而不是反复压历史。
 */
describe("staticOverheadBlocksCompaction", () => {
  test("16k 窗口 + 32k 固定开销（122 工具全挂的现场）→ 挡下，不再重试", () => {
    expect(
      staticOverheadBlocksCompaction({
        systemPromptTokens: 12_000,
        toolSchemaTokens: 20_319,
        contextWindow: 16_384,
      }),
    ).toBe(true);
  });

  test("固定开销只占窗口一半 → 仍交给压缩重试（历史长才是主因）", () => {
    expect(
      staticOverheadBlocksCompaction({
        systemPromptTokens: 3_000,
        toolSchemaTokens: 5_000,
        contextWindow: 16_384,
      }),
    ).toBe(false);
  });

  test("窗口未知（0 / NaN）时不做判断，保持原重试行为", () => {
    expect(
      staticOverheadBlocksCompaction({
        systemPromptTokens: 99_999,
        toolSchemaTokens: 0,
        contextWindow: 0,
      }),
    ).toBe(false);
    expect(
      staticOverheadBlocksCompaction({
        systemPromptTokens: 99_999,
        toolSchemaTokens: 0,
        contextWindow: Number.NaN,
      }),
    ).toBe(false);
  });

  test("缺少估算值按 0 处理（不误挡）", () => {
    expect(staticOverheadBlocksCompaction({ contextWindow: 16_384 })).toBe(false);
  });
});

describe("isAtStepBoundary", () => {
  test("todo 里没有 in_progress 项 = 边界（刚做完一步）", () => {
    expect(
      isAtStepBoundary({
        todos: [{ status: "completed" }, { status: "pending" }],
      }),
    ).toBe(true);
  });

  test("有 in_progress 项 = 步中间，不是边界", () => {
    expect(
      isAtStepBoundary({
        todos: [{ status: "completed" }, { status: "in_progress" }, { status: "pending" }],
      }),
    ).toBe(false);
  });

  test("全部 completed = 边界", () => {
    expect(isAtStepBoundary({ todos: [{ status: "completed" }, { status: "completed" }] })).toBe(
      true,
    );
  });

  test("cancelled 项不算活跃：只剩 cancelled 时不给边界信号", () => {
    expect(isAtStepBoundary({ todos: [{ status: "cancelled" }] })).toBe(false);
  });

  test("刚写完清单还没开工（全 pending）= 边界", () => {
    expect(isAtStepBoundary({ todos: [{ status: "pending" }, { status: "pending" }] })).toBe(true);
  });

  test("没有 todo 清单 = 不是边界（保守，不提前压缩）", () => {
    expect(isAtStepBoundary({ todos: [] })).toBe(false);
    expect(isAtStepBoundary({ todos: null })).toBe(false);
    expect(isAtStepBoundary({})).toBe(false);
  });

  test("目标已终态（complete / dropped）= 边界，与 todo 无关", () => {
    expect(
      isAtStepBoundary({ goal: { status: "complete" }, todos: [{ status: "in_progress" }] }),
    ).toBe(true);
    expect(isAtStepBoundary({ goal: { status: "dropped" }, todos: [] })).toBe(true);
  });

  test("目标仍在跑（active）时由 todo 决定", () => {
    expect(
      isAtStepBoundary({ goal: { status: "active" }, todos: [{ status: "in_progress" }] }),
    ).toBe(false);
  });
});

describe("compactionMargin", () => {
  test("第 0 次压缩 = keepRecent 基线（与旧静态门同基线）", () => {
    expect(compactionMargin(1000, 0)).toBe(1000);
  });

  test("每次递增 25%，封顶 2 倍", () => {
    expect(compactionMargin(1000, 1)).toBe(1250);
    expect(compactionMargin(1000, 2)).toBe(1500);
    expect(compactionMargin(1000, 4)).toBe(2000);
    // 8 次之后封顶，不再增长
    expect(compactionMargin(1000, 8)).toBe(2000);
    expect(compactionMargin(1000, 100)).toBe(2000);
  });

  test("边界时刻门限减半（更愿意在步边界压缩）", () => {
    expect(compactionMargin(1000, 0, { atBoundary: true })).toBe(500);
    expect(compactionMargin(1000, 2, { atBoundary: true })).toBe(750);
  });

  test("缓存越便宜门限越小（默认 cacheRatio 归一为 1.0 不变）", () => {
    expect(compactionMargin(1000, 0, { cacheRatio: DEFAULT_CACHE_RATIO })).toBe(1000);
    // 无缓存（=1 不参与，返回原值）—— clamp 只对 (0,1) 的 ratio 生效
    expect(compactionMargin(1000, 0, { cacheRatio: 0.5 })).toBeLessThan(1000);
  });

  test("非法输入不炸：负数 keepRecent / 负次数都给安全下限", () => {
    expect(compactionMargin(-5, 0)).toBe(1);
    expect(compactionMargin(0, 3)).toBe(1);
    expect(compactionMargin(1000, -2)).toBe(1000);
  });
});

describe("evaluateCompactionGate", () => {
  const base = {
    estimatedEffective: 5000,
    contextWindow: 10_000,
    overflowTokens: 800,
    margin: 1000,
    serverOverflowCount: 0,
  };

  test("超预算量 < 门限 → 推迟，理由里带数字", () => {
    const gate = evaluateCompactionGate(base);
    expect(gate.defer).toBe(true);
    expect(gate.reason).toContain("800");
    expect(gate.reason).toContain("1000");
  });

  test("超预算量 ≥ 门限 → 压", () => {
    expect(evaluateCompactionGate({ ...base, overflowTokens: 1000 }).defer).toBe(false);
    expect(evaluateCompactionGate({ ...base, overflowTokens: 1500 }).defer).toBe(false);
  });

  test("服务端已超窗拒绝过 → 永不推迟（不赌估算）", () => {
    expect(evaluateCompactionGate({ ...base, serverOverflowCount: 1 }).defer).toBe(false);
    expect(
      evaluateCompactionGate({ ...base, serverOverflowCount: 3, overflowTokens: 1 }).defer,
    ).toBe(false);
  });

  test(`估算用量 ≥ 窗口 ${COMPACTION_SAFETY_RATIO} → 永不推迟（宁可多压不可超窗）`, () => {
    expect(
      evaluateCompactionGate({
        ...base,
        estimatedEffective: 10_000 * COMPACTION_SAFETY_RATIO,
        overflowTokens: 1,
      }).defer,
    ).toBe(false);
    expect(
      evaluateCompactionGate({ ...base, estimatedEffective: 8_999, overflowTokens: 1 }).defer,
    ).toBe(true);
  });

  test("不推迟时理由为空串（不往轨迹里写噪音）", () => {
    expect(evaluateCompactionGate({ ...base, overflowTokens: 2000 }).reason).toBe("");
  });

  test("组合回归：递增门限让第二次小超预算被推迟（MARGIN_STEP 生效）", () => {
    const margin = compactionMargin(1000, 1); // 1250
    expect(evaluateCompactionGate({ ...base, overflowTokens: 1100, margin }).defer).toBe(true);
    expect(
      evaluateCompactionGate({ ...base, overflowTokens: 1100, margin: compactionMargin(1000, 0) })
        .defer,
    ).toBe(false);
  });

  test("常量口径钉死（防止后人无意改掉行为）", () => {
    expect(MARGIN_STEP).toBe(0.25);
    expect(MARGIN_CAP).toBe(2);
    expect(COMPACTION_SAFETY_RATIO).toBe(0.9);
    expect(DEFAULT_CACHE_RATIO).toBe(0.1);
  });
});

describe("shouldSkipTrimOnDefer", () => {
  test("未 defer → 不跳过裁剪", () => {
    expect(shouldSkipTrimOnDefer(false, 0, 1000, 49152)).toBe(false);
  });

  test("defer + 窗口有余量 → 跳过裁剪（真正放过这一轮）", () => {
    expect(shouldSkipTrimOnDefer(true, 0, 20000, 49152)).toBe(true);
  });

  test("安全底线：服务端已超窗拒绝 → 哪怕 defer 也必须裁", () => {
    expect(shouldSkipTrimOnDefer(true, 1, 20000, 49152)).toBe(false);
  });

  test("安全底线：估算逼近 90% 窗口 → 哪怕 defer 也必须裁", () => {
    expect(shouldSkipTrimOnDefer(true, 0, 45000, 49152)).toBe(false);
    expect(shouldSkipTrimOnDefer(true, 0, 49152 * COMPACTION_SAFETY_RATIO, 49152)).toBe(false);
  });
});
