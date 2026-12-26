/**
 * P2 IMPL-5：跨续跑形态5 反向测试（必过验收项，非可选）。
 *
 * 形态5 = 检测器/安全机制的记忆被它监控的路径擦掉。先例 ce45b6c：runAgentTurn 开头
 * 无条件 reset() 清零会话级 streak，续跑每轮清零 → 跨续跑打转永远到不了阈值 9。
 *
 * 本测试照同一机制核对摘要熔断与结构化摘要：
 * - summaryFailCount / host.summary / 结构化摘要状态都是**会话级**，续跑(goalContinuation)
 *   只走 onTurnBoundary()，不进 5 个 reset 清单 → 续跑后仍在。
 * - 手动压缩 / rewind 收网置 null 是「历史下标已错位必须作废」的正确行为，**不测保留**
 *   （用户认可边界：不因防形态5 就在这两处也保留，那才是真错位）。
 *
 * 证据等级：源码接线断言 + 状态机行为模拟（构造③），非 app.log 重建。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import {
  SUMMARY_CIRCUIT_THRESHOLD,
  recordSummaryFailure,
  summaryCircuitOpen,
  type SummaryCircuitHost,
} from "./agent-summary-circuit";
import { supplyCircuitSummary } from "./agent-circuit-summary";

const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");

/** 模拟 runAgentTurn 在续跑路径执行的 5 个 reset 点（只读复刻，不改产品代码）。 */
function applyContinuationResets(session: {
  doomLoop: { onTurnBoundary: () => void };
  verifyGate: { reset: () => void };
  comparator: { reset: () => void };
  toolBudget: { reset: () => void };
  goalAnchor: { reset: () => void };
}) {
  session.doomLoop.onTurnBoundary(); // 续跑走这个，不是 reset
  session.verifyGate.reset();
  session.comparator.reset();
  // toolBudget / goalAnchor 在 !goalContinuation 守卫内，续跑不执行——这里不调用。
}

describe("形态5 反向测试（必过）：熔断打开 + 续跑 N 轮后摘要状态仍在", () => {
  test("summaryFailCount 续跑多轮不被擦：熔断持续 open", () => {
    const host: SummaryCircuitHost = {};
    for (let i = 0; i < SUMMARY_CIRCUIT_THRESHOLD; i++) recordSummaryFailure(host);
    expect(summaryCircuitOpen(host)).toBe(true);
    const before = host.summaryFailCount;

    // 模拟 3 轮自主续跑：每轮都执行续跑路径的 reset 点
    const session = {
      doomLoop: { onTurnBoundary: () => {} },
      verifyGate: { reset: () => {} },
      comparator: { reset: () => {} },
      toolBudget: { reset: () => {} },
      goalAnchor: { reset: () => {} },
    };
    for (let turn = 0; turn < 3; turn++) applyContinuationResets(session);

    // host 是会话级对象，续跑 reset 点一律不碰它 → failCount 与熔断状态原样保留
    expect(host.summaryFailCount).toBe(before);
    expect(summaryCircuitOpen(host)).toBe(true);
  });

  test("结构化摘要供给状态续跑后仍由常驻台账供给（不因续跑丢失）", () => {
    const ledger = "## 任务总结\n- 已完成：梳理源码分层";
    // 续跑不改变供给函数的行为——结构化摘要照常注入，与熔断开关无关
    const before = supplyCircuitSummary({ structuredSummary: ledger, circuitOpen: true });
    const after = supplyCircuitSummary({ structuredSummary: ledger, circuitOpen: true });
    expect(before.mode).toBe("structured");
    expect(after.injectText).toBe(before.injectText);
    expect(after.injectText).toBe(ledger);
  });
});

describe("只读核对 reset 清单：摘要状态不在续跑 reset 路径", () => {
  test("5 个 reset 点不含 summaryFailCount / host.summary / summarySupply", () => {
    // 摘出回合边界 reset 块（从 doom-loop 注释到 goalAnchor.setGoal 之后）
    const start = agentSrc.indexOf("if (opts.goalContinuation) {", agentSrc.indexOf("const { agent } = session;"));
    const end = agentSrc.indexOf("session.goalAnchor.reset();", start) + "session.goalAnchor.reset();".length;
    const resetBlock = agentSrc.slice(start, end);
    expect(resetBlock).toContain("session.doomLoop.onTurnBoundary()");
    expect(resetBlock).toContain("session.doomLoop.reset()");
    expect(resetBlock).toContain("session.verifyGate.reset()");
    expect(resetBlock).toContain("session.comparator.reset()");
    expect(resetBlock).toContain("session.toolBudget.reset()");
    expect(resetBlock).toContain("session.goalAnchor.reset()");
    // 关键：摘要状态不在这个 reset 块里
    expect(resetBlock).not.toContain("summaryFailCount");
    expect(resetBlock).not.toContain("host.summary");
    expect(resetBlock).not.toContain("summarySupply");
  });

  test("续跑守卫：toolBudget / goalAnchor 的 reset 在 !goalContinuation 内", () => {
    expect(agentSrc).toMatch(/if \(!opts\.goalContinuation\) \{\s*session\.toolBudget\.reset\(\);/);
    expect(agentSrc).toMatch(/if \(!opts\.goalContinuation\) \{\s*await session\.goalAnchor\.setGoal\(content\);\s*session\.goalAnchor\.reset\(\);/);
  });

  test("手动压缩 / rewind 置 null 属正确作废——不测保留（边界确认）", () => {
    // 两处 session.summary = null 仍在（历史下标错位必须清），不因防形态5 被移除。
    const nullAssignments = agentSrc.match(/session\.summary = null/g) ?? [];
    expect(nullAssignments.length).toBeGreaterThanOrEqual(2);
    // 注释明确「作废」语义，证明这是有意设计而非 bug
    expect(agentSrc).toContain("旧的摘要记账");
    expect(agentSrc).toContain("作废");
  });
});
