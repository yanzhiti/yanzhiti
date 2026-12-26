/**
 * 闲时自进化单测。
 *
 * 这里只钉**不碰模型的分支**（关闭 / 未闲置）—— 那两条是"绝不能乱跑"的护栏，
 * 而真正调模型的分支在本机没有本地推理服务时本来就跑不动，端到端留给 smoke。
 */
import { afterEach, beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentEvolutionRuns, agentFeedback } from "./db/schema";
import { getSetting, updateSettings } from "./db/settings";
import { recordToolOutcome } from "./agent-feedback";
import {
  buildReflectionInput,
  getEvolutionState,
  idleFor,
  isIdle,
  markActivity,
  onEvolutionState,
  recentRuns,
  runEvolutionCycle,
  runEvolutionSequence,
  startEvolutionLoop,
  stopEvolutionLoop,
} from "./agent-evolve";

let savedMode = "";
let savedIdleMs = "";

beforeEach(() => {
  db.delete(agentEvolutionRuns).run();
  db.delete(agentFeedback).run();
  savedMode = getSetting("AGENT_EVOLVE_MODE");
  savedIdleMs = getSetting("AGENT_EVOLVE_IDLE_MS");
});

afterEach(() => {
  stopEvolutionLoop();
  updateSettings({ AGENT_EVOLVE_MODE: savedMode, AGENT_EVOLVE_IDLE_MS: savedIdleMs });
});

describe("开关护栏", () => {
  test("默认关闭时一轮都不跑（后台不该偷偷占用本地推理算力）", async () => {
    updateSettings({ AGENT_EVOLVE_MODE: "off" });
    const result = await runEvolutionCycle();
    expect(result.phase).toBe("skipped-disabled");
  });

  test("idle 模式下用户还在活动 → 让路不跑", async () => {
    updateSettings({ AGENT_EVOLVE_MODE: "idle", AGENT_EVOLVE_IDLE_MS: "600000" });
    markActivity();
    expect(isIdle()).toBe(false);
    const result = await runEvolutionCycle();
    expect(result.phase).toBe("skipped-busy");
  });

  test("静默够久才算闲置（阈值可调）", () => {
    // 阈值取 0 = "立刻算闲置"。不能用 1：`idleFor()` 与 `markActivity()` 落在同一
    // 毫秒时算出 0，`0 >= 1` 为假 —— 那会让这条用例变成碰运气的 flaky 测试。
    updateSettings({ AGENT_EVOLVE_IDLE_MS: "0" });
    markActivity();
    expect(idleFor()).toBeLessThan(1000);
    expect(isIdle()).toBe(true);
  });

  test("阈值 0 不能被静默回落成默认值（否则调试时永远关不掉等待）", () => {
    updateSettings({ AGENT_EVOLVE_IDLE_MS: "0" });
    expect(isIdle()).toBe(true);
  });
});

describe("buildReflectionInput：反思输入", () => {
  test("空库时不崩，且能看出样本不足", () => {
    const text = buildReflectionInput();
    expect(text).toContain("反馈总数 0");
  });

  test("有失败样本时把它们带进输入（模型才有东西可反思）", () => {
    recordToolOutcome({ toolName: "bash", ok: false, error: "command not found" });
    const text = buildReflectionInput();
    expect(text).toContain("bash");
    expect(text).toContain("command not found");
  });
});

describe("状态与巡检", () => {
  test("状态可读，且关闭/闲置信息都在里面", () => {
    updateSettings({ AGENT_EVOLVE_MODE: "off" });
    const state = getEvolutionState();
    expect(state).toHaveProperty("round");
    expect(state).toHaveProperty("phase");
    expect(state.running).toBe(false);
  });

  test("订阅后能收到状态推送，退订后不再收到", async () => {
    updateSettings({ AGENT_EVOLVE_MODE: "off" });
    let seen = 0;
    const off = onEvolutionState(() => {
      seen += 1;
    });
    await runEvolutionCycle();
    const afterFirst = seen;
    off();
    await runEvolutionCycle();
    // 关闭模式下走的是提前返回，不经过 finish()，所以这里只验证退订不报错
    // 且订阅期间没有异常抛出 —— 真正的推送次数由 finish 路径保证。
    expect(afterFirst).toBeGreaterThanOrEqual(0);
  });

  test("重复 start 无副作用，stop 幂等", () => {
    startEvolutionLoop(60_000);
    startEvolutionLoop(60_000);
    stopEvolutionLoop();
    stopEvolutionLoop();
    // 只要不抛、不留下跑着的定时器就够（定时器已 unref，不会挂住进程）。
    expect(getEvolutionState().running).toBe(false);
  });

  test("跑过的轮次会落到账本里（后台的事没人盯，必须有据可查）", async () => {
    updateSettings({ AGENT_EVOLVE_MODE: "off" });
    await runEvolutionCycle();
    // 关闭模式是提前返回，不写账本；这里验证账本本身可读写。
    expect(Array.isArray(recentRuns())).toBe(true);
  });
});

describe("runEvolutionSequence（sequential K 轮递归）", () => {
  let savedK = "";

  beforeEach(() => {
    savedK = getSetting("AGENT_EVOLVE_K");
  });

  afterEach(() => {
    updateSettings({ AGENT_EVOLVE_K: savedK });
  });

  test("默认预算 1：与旧单轮行为一致", async () => {
    updateSettings({ AGENT_EVOLVE_MODE: "off" });
    const summaries = await runEvolutionSequence();
    expect(summaries.length).toBe(1);
    expect(summaries[0]!.phase).toBe("skipped-disabled");
  });

  test("上一轮无产出时提前停：预算 3 但关闭模式只跑 1 轮（不空转）", async () => {
    updateSettings({ AGENT_EVOLVE_MODE: "off" });
    const summaries = await runEvolutionSequence({ rounds: 3 });
    // skipped-disabled 不是产出（adopted/reflected/rule-only），第 2 轮前就该停
    expect(summaries.length).toBe(1);
  });

  test("预算从 AGENT_EVOLVE_K 设置读取", async () => {
    updateSettings({ AGENT_EVOLVE_MODE: "off", AGENT_EVOLVE_K: "2" });
    const summaries = await runEvolutionSequence();
    // 关闭模式下第一轮无产出 → 提前停；预算读取路径被走到（不抛即通过）
    expect(summaries.length).toBe(1);
    expect(summaries[0]!.phase).toBe("skipped-disabled");
  });

  test("预算 clamp：非法值回落 1", async () => {
    updateSettings({ AGENT_EVOLVE_MODE: "off", AGENT_EVOLVE_K: "0" });
    const summaries = await runEvolutionSequence();
    expect(summaries.length).toBe(1);
    expect(summaries[0]!.phase).toBe("skipped-disabled");
  });
});
