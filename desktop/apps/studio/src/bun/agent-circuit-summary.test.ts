/**
 * P2 IMPL-4 测试（构造数据③ + 源码接线断言）。
 * 验收 D6=(a) 结构化摘要供给 + 约束⑤（输出只供模型消费不进判据）+ 约束⑥（空串回退仅裁剪）。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { supplyCircuitSummary } from "./agent-circuit-summary";
import { renderDeterministicTaskSummary } from "./agent-task-summary";

const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");

describe("D6=(a) 熔断打开时结构化摘要供给", () => {
  test("结构化摘要非空 → structured，注入文本原样（熔断开关不改变文本）", () => {
    const text = "## 任务总结\n- 目标：梳理源码";
    const s = supplyCircuitSummary({ structuredSummary: text, circuitOpen: true });
    expect(s.mode).toBe("structured");
    expect(s.injectText).toBe(text);
    expect(s.circuitOpen).toBe(true);
    // 熔断关闭时同样注入——常驻台账与熔断开关无关
    expect(supplyCircuitSummary({ structuredSummary: text, circuitOpen: false }).injectText).toBe(text);
  });

  test("空串 / 全空白 / null → trim_only，不注入空摘要", () => {
    for (const v of ["", "   \n\t", null, undefined]) {
      const s = supplyCircuitSummary({ structuredSummary: v, circuitOpen: true });
      expect(s.mode).toBe("trim_only");
      expect(s.injectText).toBe("");
    }
  });
});

describe("约束⑥：结构化摘要空串回退仅裁剪（与真实渲染器集成）", () => {
  test("空台账 renderDeterministicTaskSummary 返回空串 → 供给决策 trim_only", () => {
    const rendered = renderDeterministicTaskSummary({});
    expect(rendered).toBe("");
    const s = supplyCircuitSummary({ structuredSummary: rendered, circuitOpen: true });
    expect(s.mode).toBe("trim_only");
    expect(s.injectText).toBe("");
  });

  test("有实质台账 → 渲染非空 → structured", () => {
    const rendered = renderDeterministicTaskSummary({ objective: "梳理 apps/studio 源码分层" });
    expect(rendered.length).toBeGreaterThan(0);
    const s = supplyCircuitSummary({ structuredSummary: rendered, circuitOpen: true });
    expect(s.mode).toBe("structured");
    expect(s.injectText).toBe(rendered);
  });
});

describe("约束⑤：结构化摘要输出只供模型消费，不进判据/守卫", () => {
  test("injectText 只用于 ledgerText（prompt 注入），不传给任何 check/判据函数", () => {
    expect(agentSrc).toContain("const summarySupply = supplyCircuitSummary({");
    expect(agentSrc).toContain("const ledgerText = [workingState, summarySupply.injectText]");
    // ledgerText 只进 assembly 的 content 文本注入
    expect(agentSrc).toContain("content: [{ type: \"text\", text: ledgerText }]");
    // 不得把摘要输出塞进判据/守卫（doom check / toolBudget.check / summaryCircuit 判定参数）
    expect(agentSrc).not.toMatch(/check\([^)]*stickySummary/s);
    expect(agentSrc).not.toMatch(/summaryCircuitOpen\([^)]*stickySummary/s);
    expect(agentSrc).not.toMatch(/supplyCircuitSummary\([^)]*check/s);
  });

  test("不改熔断阈值/冷却：agent-summary-circuit.ts 常量与策略模块解耦", () => {
    // 策略模块不 import 也不引用阈值/冷却常量——纯供给决策，不碰熔断策略。
    const src = readFileSync(new URL("./agent-circuit-summary.ts", import.meta.url), "utf-8");
    expect(src).not.toContain("SUMMARY_CIRCUIT_THRESHOLD");
    expect(src).not.toContain("SUMMARY_CIRCUIT_COOLDOWN");
    expect(src).not.toContain("recordSummaryFailure");
  });
});
