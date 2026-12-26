/**
 * 空回合 nudge 上限的两条边界（形态 3「守卫永不命中」变体）——纯补证据，不做策略改动。
 *
 * 边界①：钳位下限在任何输入下保底 1（含 NaN 输入）——cap / budget 恒为有限数且 ≥1。
 * 边界②：retryLimit 为 undefined / 非数值时不得让上限静默失效（nudges >= NaN 恒 false → nudge 无限）。
 *
 * 先取证来源（已确认）：budget = Math.min(getMaxEmptyTurnNudges(), retryLimit)（agent.ts:5505）；
 * retryLimit 来自 retryAttempts()（agent.ts:1266，返回 [0,5] 整数，isFinite 守卫 + try/catch 兜底 3）；
 * cap 来自 getMaxEmptyTurnNudges()（empty-turn-nudge-detector.ts，初值 2 + 钳位 [1,3] + try/catch）。
 * 两侧都有限 → budget 恒有限；NaN 静默失效路径在当前实现里不可达，本文件把该不变量钉死。
 *
 * 证据等级：行为断言（真实临时 db 状态）+ 源码接线断言（与 2c-② observability 测试同风格）。
 */
import { beforeEach, describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { db } from "./db";
import { agentFeedback, agentTrajectories } from "./db/schema";
import {
  DEFAULT_MAX_EMPTY_TURN_NUDGES,
  getMaxEmptyTurnNudges,
  invalidateEmptyTurnNudgeCache,
} from "./empty-turn-nudge-detector";

const detectorSrc = readFileSync(new URL("./empty-turn-nudge-detector.ts", import.meta.url), "utf-8");
const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");

beforeEach(() => {
  db.delete(agentFeedback).run();
  db.delete(agentTrajectories).run();
  invalidateEmptyTurnNudgeCache();
});

describe("边界①：钳位下限保底 1（含 NaN 输入），budget 恒为有限数且 ≥1", () => {
  test("各种 db 输入下 getMaxEmptyTurnNudges 恒为有限整数 ∈[1,3]；源码初值+短路+钳位+try/catch 挡住 NaN", () => {
    // 行为：空库 / 全负反馈 / 全正反馈 / 大量反馈，四种输入下 cap 都有限且 ≥1。
    const scenarios: Array<() => void> = [
      () => {},
      () => {
        for (let i = 0; i < 60; i++) db.insert(agentFeedback).values({ kind: "tool", isNegative: 1, comment: null }).run();
      },
      () => {
        for (let i = 0; i < 60; i++) db.insert(agentFeedback).values({ kind: "tool", isNegative: 0, comment: null }).run();
      },
      () => {
        for (let i = 0; i < 30; i++) db.insert(agentFeedback).values({ kind: "tool", isNegative: i % 2, comment: null }).run();
      },
    ];
    for (const setup of scenarios) {
      setup();
      invalidateEmptyTurnNudgeCache();
      const cap = getMaxEmptyTurnNudges();
      expect(Number.isFinite(cap), `cap 必须有限，实际 ${cap}`).toBe(true);
      expect(Number.isInteger(cap), `cap 必须整数，实际 ${cap}`).toBe(true);
      expect(cap).toBeGreaterThanOrEqual(1);
      expect(cap).toBeLessThanOrEqual(3);
    }

    // 数学事实：Math.max(1, Math.min(3, NaN)) 仍是 NaN —— 钳位本身挡不住 NaN。
    expect(Math.max(1, Math.min(3, NaN))).toBeNaN();
    // 真正的防线在 computeNudgeThreshold：初值有限 + NaN 比较恒 false（不触发赋值）+ 钳位 + try/catch。
    expect(detectorSrc).toContain("let threshold = DEFAULT_MAX_EMPTY_TURN_NUDGES;");
    expect(detectorSrc).toContain("Math.max(1, Math.min(3, Math.round(threshold)))");
    expect(detectorSrc).toContain("} catch {");
    expect(detectorSrc).toContain("return DEFAULT_MAX_EMPTY_TURN_NUDGES;");
    expect(DEFAULT_MAX_EMPTY_TURN_NUDGES).toBeGreaterThanOrEqual(1);
  });
});

describe("边界②：retryLimit 为 undefined / 非数值时上限不静默失效", () => {
  test("retryAttempts 有 isFinite 守卫+floor+clamp[0,5]+兜底，budget 两侧恒有限（0 仅显式全关）", () => {
    // 反例数学：Math.min(cap, undefined)=NaN → nudges >= NaN 恒 false → nudge 无限。
    // 用 as unknown as number 仅为让 TS 接受"模拟异常入参"，运行期值仍是 undefined/NaN。
    expect(Math.min(2, undefined as unknown as number)).toBeNaN();
    expect(Math.min(2, NaN)).toBeNaN();

    // 防线在 retryAttempts 来源：Number(getSetting()) + isFinite 守卫 + floor + clamp[0,5] + 兜底。
    const fn = agentSrc.slice(
      agentSrc.indexOf("function retryAttempts()"),
      agentSrc.indexOf("function retryAttempts()") + 400,
    );
    expect(fn).toContain('Number(getSetting("AGENT_RETRY_MAX"))');
    expect(fn).toContain("Number.isFinite(raw)");
    expect(fn).toContain("Math.min(5, Math.max(0, Math.floor(raw)))");
    expect(fn).toContain("return DEFAULT_RETRY_ATTEMPTS;");
    // 调用方还有 try/catch 兜底 3。
    expect(agentSrc).toContain("retryLimit = retryAttempts();");
    expect(agentSrc).toContain("retryLimit = 3;");

    // budget 组合：cap∈[1,3] + retryLimit∈[0,5] → 恒有限；自愈开启（retryLimit>0）时 ≥1。
    expect(agentSrc).toContain("budget: Math.min(getMaxEmptyTurnNudges(), retryLimit),");
    for (const cap of [1, 2, 3]) {
      for (const rl of [0, 2, 3, 5]) {
        const budget = Math.min(cap, rl);
        expect(Number.isFinite(budget), `budget 必须有限，cap=${cap} rl=${rl}`).toBe(true);
        if (rl > 0) expect(budget).toBeGreaterThanOrEqual(1);
      }
    }
  });
});
