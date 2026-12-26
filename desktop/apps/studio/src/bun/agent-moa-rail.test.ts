/**
 * MoA 进度验证器：量表期望值 / 间隔调度 / 停滞判定 / 参考咨询 / steering 注入 / 预算。
 *
 * 这里钉的行为如果不守，验证器会从「护栏」变「累赘」：评分不归一 → 停滞误报，
 * 每次都打扰主模型；建议注入两次 → 同一条提案反复出现；预算失守 → 弱本地模型
 * 被后台评分无限烧推理。
 */
import { beforeEach, describe, expect, mock, test } from "bun:test";

import { updateSettings } from "./db/settings";
import {
  moaEnabled,
  moaIntervalSteps,
  moaOnTurnEnd,
  resetMoaSession,
  type MoaSteerMessage,
} from "./agent-moa-rail";

// ---------------------------------------------------------------------------
// mock：只覆盖验证器消费的函数，其余保持真实实现
// ---------------------------------------------------------------------------

const realEvaluator = await import("./agent-jev-evaluator");
const realEvolve = await import("./agent-evolve-llm");
const realLog = await import("./app-log");

type EvalOutcome =
  | {
      ok: true;
      evaluation: {
        probs: Record<string, number>;
        topId: string;
        confidence: number;
        seconds: number;
      };
    }
  | { ok: false; code: string; error: string };
let evalOutcome: EvalOutcome = {
  ok: true,
  evaluation: { probs: { A: 1 }, topId: "A", confidence: 1, seconds: 0.1 },
};
let evaluatorEnabled = true;
const evaluateMock = mock(async () => evalOutcome);

let referenceReply: { ok: true; text: string } | { ok: false; reason: string } = {
  ok: true,
  text: "Stop retrying the same selector. Read the page text first, then target the search input directly.",
};
const referenceMock = mock(async () => referenceReply);

const logEvents: {
  level?: string;
  source?: string;
  event?: string;
  message?: string;
  detail?: Record<string, unknown>;
}[] = [];

mock.module("./agent-jev-evaluator", () => ({
  ...realEvaluator,
  evaluateChoices: () => evaluateMock(),
  jevEnabled: () => evaluatorEnabled,
}));
mock.module("./agent-evolve-llm", () => ({
  ...realEvolve,
  completeWithLocalModel: () => referenceMock(),
}));
mock.module("./app-log", () => ({
  ...realLog,
  logEvent: (e: {
    level?: string;
    source?: string;
    event?: string;
    message?: string;
    detail?: Record<string, unknown>;
  }) => {
    logEvents.push(e);
  },
}));

// ---------------------------------------------------------------------------
// fixtures：模拟 turn_end 时点的 agent.messages（user + assistant toolCall + toolResult）
// ---------------------------------------------------------------------------

const turnMessages = (step: number, opts: { isError?: boolean; userText?: string } = {}) =>
  [
    { role: "user", content: opts.userText ?? "完成搜索页并保存结果" },
    {
      role: "assistant",
      content: [
        ...(step === 2 ? [{ type: "text", text: "先看看页面结构" }] : []),
        { type: "toolCall", toolCallId: `t${step}`, name: "browser_control", arguments: {} },
      ],
    },
    {
      role: "toolResult",
      toolCallId: `t${step}`,
      toolName: "browser_control",
      isError: opts.isError === true,
      content: [{ type: "text", text: opts.isError ? "timeout" : "ok" }],
    },
  ] as unknown as { role?: string; content?: unknown }[];

const CID = "moa-test";

/** steer 收集器：模拟 agent.steer() 的注入通道。 */
const steered: MoaSteerMessage[] = [];

async function runTurns(n: number, opts: { isError?: boolean; userText?: string } = {}) {
  for (let s = 1; s <= n; s++) {
    await moaOnTurnEnd(CID, turnMessages(s, opts), { steer: (m) => steered.push(m) });
  }
}

beforeEach(() => {
  resetMoaSession(CID);
  steered.length = 0;
  // 被测设置全部回到默认：任何用例改过的键都会污染后续用例的调度 / 预算行为。
  updateSettings({
    MOA_ENABLED: "1",
    MOA_INTERVAL_STEPS: "3",
    MOA_MAX_VERIFIER_CALLS: "20",
    MOA_MAX_REFERENCE_CALLS: "3",
  });
  evaluatorEnabled = true;
  evalOutcome = {
    ok: true,
    evaluation: { probs: { A: 1 }, topId: "A", confidence: 1, seconds: 0.1 },
  };
  referenceReply = { ok: true, text: "Stop retrying. Read the page first." };
  evaluateMock.mockClear();
  referenceMock.mockClear();
  logEvents.length = 0;
});

describe("moaEnabled / moaIntervalSteps", () => {
  test("默认关；JEV 未启用时也关（评分器是前置条件）", () => {
    updateSettings({ MOA_ENABLED: "0" });
    expect(moaEnabled()).toBe(false);
    updateSettings({ MOA_ENABLED: "1" });
    expect(moaEnabled()).toBe(true);
    evaluatorEnabled = false;
    expect(moaEnabled()).toBe(false);
  });

  test("间隔钳制到 [1,20]，非法值回 3", () => {
    updateSettings({ MOA_INTERVAL_STEPS: "0" });
    expect(moaIntervalSteps()).toBe(3);
    updateSettings({ MOA_INTERVAL_STEPS: "99" });
    expect(moaIntervalSteps()).toBe(20);
    updateSettings({ MOA_INTERVAL_STEPS: "5" });
    expect(moaIntervalSteps()).toBe(5);
  });
});

describe("评分调度与期望值", () => {
  test("每 3 步评一次（默认间隔）：2 步不评、3 步评 1 次", async () => {
    await runTurns(2);
    expect(evaluateMock).not.toHaveBeenCalled();
    await runTurns(1); // 第 3 步
    expect(evaluateMock).toHaveBeenCalledTimes(1);
  });

  test("评分 = 量表期望值：全押 A → 1.0，全押 T → 0.0，对半 → 0.5", async () => {
    await runTurns(3);
    const ev = logEvents.find((e) => e.event === "jev.moa.progress");
    expect(ev?.detail?.score).toBeCloseTo(1.0, 5);

    resetMoaSession(CID);
    logEvents.length = 0;
    evalOutcome = {
      ok: true,
      evaluation: { probs: { T: 1 }, topId: "T", confidence: 1, seconds: 0.1 },
    };
    await runTurns(3);
    expect(logEvents.find((e) => e.event === "jev.moa.progress")?.detail?.score).toBeCloseTo(0, 5);

    resetMoaSession(CID);
    logEvents.length = 0;
    evalOutcome = {
      ok: true,
      evaluation: { probs: { A: 0.5, T: 0.5 }, topId: "A", confidence: 0.5, seconds: 0.1 },
    };
    await runTurns(3);
    expect(logEvents.find((e) => e.event === "jev.moa.progress")?.detail?.score).toBeCloseTo(
      0.5,
      5,
    );
  });
});

describe("停滞判定与参考咨询", () => {
  test("首次评分（无基线）不咨询；进步也不咨询", async () => {
    evalOutcome = {
      ok: true,
      evaluation: { probs: { A: 0.5, T: 0.5 }, topId: "A", confidence: 0.5, seconds: 0.1 },
    };
    await runTurns(3); // 首次：0.5，无 prev
    expect(referenceMock).not.toHaveBeenCalled();

    evalOutcome = {
      ok: true,
      evaluation: { probs: { A: 0.8, T: 0.2 }, topId: "A", confidence: 0.8, seconds: 0.1 },
    };
    await runTurns(3); // 0.9 > 0.5：进步
    expect(referenceMock).not.toHaveBeenCalled();
  });

  test("停滞（score ≤ prev）→ 咨询参考模型并经 steer 注入建议", async () => {
    evalOutcome = {
      ok: true,
      evaluation: { probs: { A: 0.5, T: 0.5 }, topId: "A", confidence: 0.5, seconds: 0.1 },
    };
    await runTurns(3); // 0.5
    evalOutcome = {
      ok: true,
      evaluation: { probs: { A: 0.42, T: 0.58 }, topId: "T", confidence: 0.58, seconds: 0.1 },
    };
    await runTurns(3); // 0.42 ≤ 0.5：停滞
    expect(referenceMock).toHaveBeenCalledTimes(1);

    expect(steered).toHaveLength(1);
    expect(steered[0]!.role).toBe("user");
    const text = (steered[0]!.content as { type: string; text: string }[])[0]!.text;
    expect(text).toContain("Stop retrying");
    expect(text).toContain("停滞");
    expect(text).toContain("0.50");
  });

  test("咨询预算（MOA_MAX_REFERENCE_CALLS）耗尽后不再咨询", async () => {
    updateSettings({ MOA_MAX_REFERENCE_CALLS: "1" });
    const half = {
      ok: true as const,
      evaluation: { probs: { A: 0.5, T: 0.5 }, topId: "A", confidence: 0.5, seconds: 0.1 },
    };
    evalOutcome = half;
    await runTurns(3); // 首次 0.5（基线）
    await runTurns(3); // 停滞① → 咨询 1 次（预算用完）
    await runTurns(3); // 停滞② → 预算耗尽，不再咨询
    expect(referenceMock).toHaveBeenCalledTimes(1);
    const budgetEvent = logEvents.find((e) => e.event === "jev.moa.reference_budget");
    expect(budgetEvent).toBeTruthy();
  });

  test("参考模型不可用 → 不注入，不影响流程", async () => {
    evalOutcome = {
      ok: true,
      evaluation: { probs: { A: 0.5, T: 0.5 }, topId: "A", confidence: 0.5, seconds: 0.1 },
    };
    await runTurns(3);
    referenceReply = { ok: false, reason: "本地模型未运行" };
    await runTurns(3); // 停滞但参考不可用
    expect(steered).toHaveLength(0);
    expect(logEvents.some((e) => e.event === "jev.moa.reference_unavailable")).toBe(true);
  });
});

describe("预算与目标切换", () => {
  test("验证器预算（MOA_MAX_VERIFIER_CALLS）耗尽后不再评分", async () => {
    updateSettings({ MOA_MAX_VERIFIER_CALLS: "1" });
    await runTurns(3); // 评分 1 次（预算用完）
    await runTurns(3); // 到间隔但预算耗尽
    expect(evaluateMock).toHaveBeenCalledTimes(1);
    expect(logEvents.some((e) => e.event === "jev.moa.verifier_budget")).toBe(true);
  });

  test("新指令（goal 变化）→ 轨迹与进度基线归零，预算保留", async () => {
    updateSettings({ MOA_MAX_VERIFIER_CALLS: "1" });
    evalOutcome = {
      ok: true,
      evaluation: { probs: { A: 0.5, T: 0.5 }, topId: "A", confidence: 0.5, seconds: 0.1 },
    };
    await runTurns(3, { userText: "任务一" }); // 评分 1 次（预算用完）
    await runTurns(3, { userText: "任务二" }); // 新目标但预算耗尽 → 不再评分
    expect(evaluateMock).toHaveBeenCalledTimes(1);
  });
});

describe("no_raise", () => {
  test("评估器抛异常 → 吞掉记警告，不向调用方传播", async () => {
    evaluateMock.mockImplementationOnce(() => {
      throw new Error("worker exploded");
    });
    await runTurns(3);
    expect(logEvents.some((e) => e.event === "jev.moa.error")).toBe(true);
  });

  test("评估失败（ok:false）→ 只记 debug，不咨询不注入", async () => {
    evalOutcome = { ok: false, code: "jev_timeout", error: "JEV 评分超时（3000ms）" };
    await runTurns(3);
    expect(referenceMock).not.toHaveBeenCalled();
    expect(steered).toHaveLength(0);
    expect(logEvents.some((e) => e.event === "jev.moa.eval_failed")).toBe(true);
  });
});
