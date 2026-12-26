/**
 * 技能验证集把关人单测（对齐 WikiSkill 论文的"把关人"角色）。
 *
 * 覆盖：步骤覆盖率评分、新旧对比、退步拒绝、首次采纳放行、空验证集不阻断。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentTrajectories } from "./db/schema";
import {
  evaluateSkillBody,
  gateSkillChange,
  type SkillValidationResult,
} from "./agent-skill-validation";

beforeEach(() => {
  db.delete(agentTrajectories).run();
});

function seedTrace(intent: string, steps: string[], ok: boolean): void {
  db.insert(agentTrajectories)
    .values({
      intent,
      intentText: intent,
      steps: JSON.stringify(steps),
      ok: ok ? 1 : 0,
    })
    .run();
}

describe("evaluateSkillBody：步骤覆盖率", () => {
  test("body 覆盖验证集所有步骤 → 满分", () => {
    seedTrace("search", ["grep", "read_file"], true);
    seedTrace("search", ["grep", "read_file"], true);
    const r: SkillValidationResult = evaluateSkillBody("search", "先 grep 再 read_file 看结果");
    expect(r.coveredSteps).toBe(2);
    expect(r.score).toBe(1);
  });

  test("body 只覆盖部分步骤 → 部分分", () => {
    seedTrace("search", ["grep", "read_file", "edit_file"], true);
    const r = evaluateSkillBody("search", "用 grep 搜一下");
    expect(r.coveredSteps).toBe(1);
    expect(r.totalSteps).toBe(3);
    expect(r.score).toBeCloseTo(1 / 3, 2);
  });

  test("body 不覆盖任何步骤 → 0 分", () => {
    seedTrace("search", ["grep", "read_file"], true);
    const r = evaluateSkillBody("search", "完全无关的内容");
    expect(r.coveredSteps).toBe(0);
    expect(r.score).toBe(0);
  });

  test("验证集为空 → 0 分且不阻断", () => {
    const r = evaluateSkillBody("不存在", "随便什么");
    expect(r.score).toBe(0);
    expect(r.totalSteps).toBe(0);
  });

  test("body 为空 → 0 分", () => {
    seedTrace("search", ["grep"], true);
    const r = evaluateSkillBody("search", "");
    expect(r.score).toBe(0);
  });

  test("大小写不敏感匹配", () => {
    seedTrace("search", ["GREP"], true);
    const r = evaluateSkillBody("search", "用 grep 搜");
    expect(r.coveredSteps).toBe(1);
  });
});

describe("gateSkillChange：把关人对比", () => {
  test("新版本没退步 → accept", () => {
    seedTrace("search", ["grep", "read_file"], true);
    const oldBody = "用 grep";
    const newBody = "用 grep 然后 read_file";
    const gate = gateSkillChange("search", oldBody, newBody);
    expect(gate.accept).toBe(true);
    expect(gate.newScore).toBeGreaterThanOrEqual(gate.oldScore);
  });

  test("新版本明显退步 → reject", () => {
    seedTrace("search", ["grep", "read_file", "edit_file"], true);
    const oldBody = "grep read_file edit_file 全覆盖";
    const newBody = "只用 grep";
    const gate = gateSkillChange("search", oldBody, newBody);
    expect(gate.accept).toBe(false);
    expect(gate.reason).toContain("退步");
  });

  test("首次采纳（oldBody 为空）且覆盖到步骤 → accept", () => {
    seedTrace("search", ["grep", "read_file"], true);
    const gate = gateSkillChange("search", "", "用 grep 然后 read_file");
    expect(gate.accept).toBe(true);
  });

  test("首次采纳（oldBody 为空）但未覆盖任何步骤 → reject", () => {
    seedTrace("search", ["grep", "read_file"], true);
    const gate = gateSkillChange("search", "", "完全无关的内容");
    expect(gate.accept).toBe(false);
    expect(gate.reason).toContain("未覆盖");
  });

  test("验证集为空 → 不阻断（accept）", () => {
    const gate = gateSkillChange("不存在", "旧", "新");
    expect(gate.accept).toBe(true);
  });

  test("微小退步在 margin 内 → accept", () => {
    // 验证集 20 步，旧覆盖 10（0.5），新覆盖 9（0.45），退步 0.05 = margin，放行
    const steps = Array.from({ length: 20 }, (_, i) => `step_${i}`);
    seedTrace("search", steps, true);
    const oldBody = steps.slice(0, 10).join(" ");
    const newBody = steps.slice(0, 9).join(" ");
    const gate = gateSkillChange("search", oldBody, newBody);
    expect(gate.accept).toBe(true);
  });
});
describe("验证集只取成功轨迹（ok=1）", () => {
  test("失败轨迹的步骤不进验证集", () => {
    // 一条成功轨迹含 grep，一条失败轨迹含 dangerous_rm
    // 若 BUG 复现（未过滤 ok），dangerous_rm 会被当 ground truth，body 不覆盖它就扣分
    seedTrace("search", ["grep", "read_file"], true);
    seedTrace("search", ["dangerous_rm", "force_delete"], false);
    const r = evaluateSkillBody("search", "用 grep 然后 read_file");
    // 验证集应只有 grep/read_file 2 步，全覆盖 → 满分
    expect(r.totalSteps).toBe(2);
    expect(r.coveredSteps).toBe(2);
    expect(r.score).toBe(1);
  });

  test("只有失败轨迹时验证集为空 → 不阻断", () => {
    seedTrace("search", ["dangerous_rm"], false);
    const gate = gateSkillChange("search", "", "用 grep");
    expect(gate.accept).toBe(true);
  });

  test("setSize 只数成功轨迹", () => {
    seedTrace("search", ["grep"], true);
    seedTrace("search", ["grep"], true);
    seedTrace("search", ["bad_step"], false);
    const r = evaluateSkillBody("search", "grep");
    expect(r.setSize).toBe(2);
  });
});
