/**
 * 进化健康停滞检测 + 自动暂停自愈的回归。
 *
 * 背景（2026-11 客户现场）：健康 26-40(critical)、停滞 35 轮、暂停=false ——
 * detectStagnation 只记日志不执行动作，进化循环带着 critical 健康度持续
 * 空转烧本地模型推理。现在：critical 且停滞 ≥20 轮自动暂停闲时进化
 * （手动触发不受影响），暂停时重置计数 —— 手动恢复后要再积累满阈值才会
 * 再次触发，不会「刚恢复就被摁回去」。
 *
 * 2026-11-27 对齐（选项 A）：critical 以 ML 分类器的 level 为准 —— 实测
 * 40 分也判 critical，旧硬条件 score < 30 让这类机器永远够不到暂停线。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { detectStagnation, evaluateEvolutionHealth } from "./agent-evolution-health";
import { isEvolutionPaused, resumeEvolution } from "./agent-evolution-governance";

beforeEach(() => {
  // 每个用例从干净状态开始：恢复（清暂停标记）+ 首次调用 ≥50 分重置计数。
  resumeEvolution();
  detectStagnation(80);
});

describe("detectStagnation 自动暂停自愈", () => {
  test("critical 分数连续 ≥20 轮 → 触发自动暂停", () => {
    let rounds = 0;
    for (let i = 0; i < 20; i++) rounds = detectStagnation(26);
    expect(isEvolutionPaused()).toBe(true);
    // 暂停时计数重置：返回 0 表示从暂停点重新观察。
    expect(rounds).toBe(0);
  });

  test("停滞但分数未到 critical（30-49）→ 不暂停，只累计", () => {
    let rounds = 0;
    for (let i = 0; i < 30; i++) rounds = detectStagnation(45);
    expect(rounds).toBe(30);
    expect(isEvolutionPaused()).toBe(false);
  });

  test("ML 判 critical（40 分也判 critical）→ 同样触发自动暂停（2026-11-27 对齐）", () => {
    // 本机现场：健康=40(critical)、旧条件 score<30 永远不满足，空转 418 轮。
    let rounds = 0;
    for (let i = 0; i < 20; i++) rounds = detectStagnation(40, "critical");
    expect(isEvolutionPaused()).toBe(true);
    expect(rounds).toBe(0);
  });

  test("同分数但 level 未透传（unknown）→ 行为不变，不误暂停", () => {
    let rounds = 0;
    for (let i = 0; i < 25; i++) rounds = detectStagnation(40);
    expect(isEvolutionPaused()).toBe(false);
    expect(rounds).toBe(25);
  });

  test("健康分回升 → 计数重置、恢复事件", () => {
    for (let i = 0; i < 10; i++) detectStagnation(40);
    expect(detectStagnation(80)).toBe(0);
    // 再从头累计
    expect(detectStagnation(45)).toBe(1);
    expect(isEvolutionPaused()).toBe(false);
  });

  test("手动恢复后不会立刻再次自动暂停（计数已重置，需重新积累）", () => {
    for (let i = 0; i < 20; i++) detectStagnation(26);
    expect(isEvolutionPaused()).toBe(true);

    // 用户手动恢复
    resumeEvolution();
    expect(isEvolutionPaused()).toBe(false);

    // 恢复后仍 critical：要重新积累满 20 轮才再次暂停，第 19 轮时还没有。
    let rounds = 0;
    for (let i = 0; i < 19; i++) rounds = detectStagnation(26);
    expect(isEvolutionPaused()).toBe(false);
    expect(rounds).toBe(19);
    detectStagnation(26);
    expect(isEvolutionPaused()).toBe(true);
  });
});

describe("停滞轮次只随「真的跑完一轮」上涨", () => {
  test("反复查询健康度（看板 / RPC / 启动自检）不增加停滞轮次", () => {
    // 先跑 3 轮真实进化（advanceRound）
    for (let i = 0; i < 3; i++) evaluateEvolutionHealth({ advanceRound: true });
    const baseline = evaluateEvolutionHealth().stagnantRounds;
    expect(baseline).toBeGreaterThan(0);

    // 模拟看板刷新 / RPC 轮询：查询 20 次，计数不能变
    for (let i = 0; i < 20; i++) evaluateEvolutionHealth();
    expect(evaluateEvolutionHealth().stagnantRounds).toBe(baseline);
  });
});
