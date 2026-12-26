/**
 * goal-anchor 模块单元测试。
 *
 * 覆盖：
 * - reset() 不重置 originalGoal
 * - snapshot() 返回正确状态（含 isSummary）
 * - 多次注入后 anchorInjectedCount 递增
 * - check() 返回的锚定文本格式（原文 / 摘要两种措辞）
 * - incrementStep 累加、间隔内只注入一次
 * - 2026-11-16 修复 A：超长目标压缩 + 缓存复用 + 目标变更重压 + 失败兜底
 */
import { describe, expect, test } from "bun:test";

import { GoalAnchorState, type GoalCompressor } from "./agent-goal-anchor";
import { PENDING_GOAL_ANCHOR_MAX_CHARS } from "./agent-scaffold-params";

const MAX = PENDING_GOAL_ANCHOR_MAX_CHARS;

describe("GoalAnchorState 补充覆盖", () => {
  test("reset() 不重置 originalGoal", async () => {
    const g = new GoalAnchorState();
    await g.setGoal("实现 LRU cache");
    g.incrementStep();
    g.reset();
    // reset 后步数清零但目标保留
    expect(g.check()).toBe(null); // 步数 < 阈值 → null
    // 但目标仍在——步数够后会注入
    for (let i = 0; i < 15; i++) g.incrementStep();
    const anchor = g.check();
    expect(anchor).not.toBe(null);
    expect(anchor).toContain("实现 LRU cache");
  });

  test("snapshot() 返回正确状态", async () => {
    const g = new GoalAnchorState(42);
    await g.setGoal("测试目标");
    g.incrementStep();
    g.incrementStep();
    g.incrementStep();
    const snap = g.snapshot();
    expect(snap.goal).toBe("测试目标");
    expect(snap.stepCount).toBe(3);
    expect(snap.anchorInjectedCount).toBe(0);
    expect(snap.lastInjectStep).toBe(0);
    expect(snap.isSummary).toBe(false);
  });

  test("多次注入后 anchorInjectedCount 递增", async () => {
    const g = new GoalAnchorState();
    await g.setGoal("长任务目标");
    for (let i = 0; i < 10; i++) g.incrementStep();
    const a1 = g.check();
    expect(a1).not.toBe(null);
    expect(g.snapshot().anchorInjectedCount).toBe(1);
    expect(g.snapshot().lastInjectStep).toBe(10);
    for (let i = 0; i < 4; i++) g.incrementStep();
    expect(g.check()).toBe(null);
    g.incrementStep(); // step 15
    const a2 = g.check();
    expect(a2).not.toBe(null);
    expect(g.snapshot().anchorInjectedCount).toBe(2);
    expect(g.snapshot().lastInjectStep).toBe(15);
  });

  test("check() 返回的锚定文本包含目标和步数", async () => {
    const g = new GoalAnchorState();
    await g.setGoal("实现快速排序");
    for (let i = 0; i < 12; i++) g.incrementStep();
    const anchor = g.check();
    expect(anchor).not.toBe(null);
    expect(anchor).toContain("实现快速排序");
    expect(anchor).toContain("12 步");
    expect(anchor).toContain("目标锚定");
    // 短目标走"原始目标"措辞
    expect(anchor).toContain("任务原始目标");
  });

  test("incrementStep 累加正确", () => {
    const g = new GoalAnchorState();
    for (let i = 0; i < 5; i++) g.incrementStep();
    expect(g.snapshot().stepCount).toBe(5);
    g.incrementStep();
    expect(g.snapshot().stepCount).toBe(6);
  });

  test("连续 check() 在间隔内只注入一次", async () => {
    const g = new GoalAnchorState();
    await g.setGoal("连续检查测试");
    for (let i = 0; i < 10; i++) g.incrementStep();
    expect(g.check()).not.toBe(null);
    expect(g.check()).toBe(null);
    g.incrementStep();
    expect(g.check()).toBe(null);
  });
});

// ── 2026-11-16 修复 A：超长目标压缩 + 缓存复用 ──────────────────────
const longGoal = "约束A：只在 src 下改。".repeat(100); // 远超 MAX

describe("GoalAnchorState 超长目标压缩", () => {
  test("超限第一次调用压缩器，结果被采用且注入用摘要措辞", async () => {
    let calls = 0;
    const compressor: GoalCompressor = async (goal, maxChars) => {
      calls++;
      expect(goal).toBe(longGoal);
      expect(maxChars).toBe(MAX);
      return "压缩后的目标摘要：只改 src，保留约束";
    };
    const g = new GoalAnchorState(1, compressor);
    await g.setGoal(longGoal);
    expect(calls).toBe(1);
    expect(g.snapshot().isSummary).toBe(true);
    expect(g.snapshot().goal).toBe("压缩后的目标摘要：只改 src，保留约束");
    for (let i = 0; i < 12; i++) g.incrementStep();
    const anchor = g.check();
    expect(anchor).toContain("任务目标摘要");
    expect(anchor).toContain("压缩后的目标摘要");
    expect(anchor).not.toContain("任务原始目标");
  });

  test("同一目标再次 setGoal 复用缓存，不重复调压缩器", async () => {
    let calls = 0;
    const compressor: GoalCompressor = async () => {
      calls++;
      return "摘要";
    };
    const g = new GoalAnchorState(2, compressor);
    await g.setGoal(longGoal);
    await g.setGoal(longGoal); // 同一目标（续跑轮）
    expect(calls).toBe(1); // 只压一次
  });

  test("目标变了才重新压缩", async () => {
    let calls = 0;
    const compressor: GoalCompressor = async () => {
      calls++;
      return `摘要${calls}`;
    };
    const g = new GoalAnchorState(3, compressor);
    await g.setGoal(longGoal);
    await g.setGoal(longGoal); // 复用
    expect(calls).toBe(1);
    const otherLong = "另一段超长目标".repeat(100);
    await g.setGoal(otherLong); // 目标变了 → 重压
    expect(calls).toBe(2);
    expect(g.snapshot().goal).toBe("摘要2");
  });

  test("压缩失败（返回 null）退回中段截断兜底，不抛错", async () => {
    const compressor: GoalCompressor = async () => null;
    const g = new GoalAnchorState(4, compressor);
    await g.setGoal(longGoal);
    const goal = g.snapshot().goal;
    expect(goal).not.toBe(null);
    expect(goal).toContain("中段已省略");
    expect(goal!.length).toBeLessThan(longGoal.length);
    expect(g.snapshot().isSummary).toBe(true);
  });

  test("压缩器抛错也兜底，不阻断", async () => {
    const compressor: GoalCompressor = async () => {
      throw new Error("service down");
    };
    const g = new GoalAnchorState(5, compressor);
    await g.setGoal(longGoal);
    expect(g.snapshot().goal).toContain("中段已省略");
  });

  test("压缩失败不写缓存：下次同一目标会重试压缩（2026-11-16 修复）", async () => {
    let calls = 0;
    const compressor: GoalCompressor = async () => {
      calls++;
      return calls === 1 ? null : "第二次压缩成功";
    };
    const g = new GoalAnchorState(8, compressor);
    await g.setGoal(longGoal); // 第一次失败 → 兜底截断，不缓存
    expect(g.snapshot().goal).toContain("中段已省略");
    await g.setGoal(longGoal); // 同一目标 → 因为失败未缓存，重试压缩
    expect(calls).toBe(2);
    expect(g.snapshot().goal).toBe("第二次压缩成功");
  });

  test("压缩结果仍超上限则不用，退回兜底", async () => {
    const compressor: GoalCompressor = async () => "x".repeat(MAX + 500);
    const g = new GoalAnchorState(6, compressor);
    await g.setGoal(longGoal);
    expect(g.snapshot().goal).toContain("中段已省略");
  });

  test("无压缩器时直接兜底截断", async () => {
    const g = new GoalAnchorState(7);
    await g.setGoal(longGoal);
    expect(g.snapshot().goal).toContain("中段已省略");
  });
});

describe("originalGoal 只存真实用户输入（目标净化）", () => {
  // 事故实证：conv25 真实输入仅「学习源码」，但落库的 originalGoal 是
  // 713 字符——画像被注入两遍 + buildFocusSection 的历史片段污染（seq45
  // goal_anchor.truncated「目标文本 713 字符超过上限 500」）。根因：setGoal 吃到
  // orchestrator 拼好的 enrichedContent 而非 titleSource。此处在唯一写入口封堵。
  test("setGoal 不得把「# 用户画像」块存进 originalGoal", async () => {
    const polluted =
      "# 用户画像\n## 当前项目\n# 项目指令（AGENTS.md）\n\n## 最近关注\n- 学习源码（9 小时前）\n\n---\n\n学习源码";
    const g = new GoalAnchorState();
    await g.setGoal(polluted);
    expect(g.snapshot().goal).not.toContain("# 用户画像");
    expect(g.snapshot().goal).not.toContain("最近关注");
    expect(g.snapshot().goal).toBe("学习源码");
  });

  test("无画像注入时，真实输入原样保留（不误伤）", async () => {
    const g = new GoalAnchorState();
    await g.setGoal("实现 LRU cache");
    expect(g.snapshot().goal).toBe("实现 LRU cache");
  });

  test("conv25 真实落库原文（直接取证 messages.id=85，713 字符）净化为「学习源码」", async () => {
    // 直接取证：dev/yanzhiti-desk.db messages id=85（conv25 第一条 user 消息），
    // 画像块重复注入三遍 + buildFocusSection 历史片段，末尾分隔符后才是真实输入。
    const real =
      "\n# 用户画像\n## 当前项目\n# 项目指令（AGENTS.md）  以下是项目里已有的 AGENTS.md 约定，是这个仓库的真实规则（怎么跑测试、用什么工具、哪些地方别动）。\n\n## 最近关注\n- 学习源代码（12 分钟前）：\n# 用户画像\n## 当前项目\n# 项目指令（AGENTS.md）  以下是项目里已有的 AGENTS.md 约定，是这个仓库的真实规则（怎么跑测试、用什么工具、哪些地方别动）。\n\n## 最近关注\n-\n- 学习源代码（9 小时前）：\n# 用户画像\n\n## 工作习惯\n- 常用工具：list_dir(13)\n\n\n---\n\n学习源码";
    const g = new GoalAnchorState();
    await g.setGoal(real);
    expect(g.snapshot().goal).toBe("学习源码");
    expect(g.snapshot().goal).not.toContain("# 用户画像");
  });
});
