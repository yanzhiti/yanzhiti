import { describe, expect, test } from "bun:test";

import {
  observeToolCall,
  evaluateCurrentMilestone,
  checkMilestoneAdvance,
  extractNumericArtifact,
} from "./agent-ki-hooks";
import type { Milestone } from "./workflow-milestone-gate";

describe("extractNumericArtifact（保守数值提取）", () => {
  test("纯数值字符串/数字 → 产出 artifact", () => {
    expect(extractNumericArtifact("42")).toEqual({ value: 42 });
    expect(extractNumericArtifact("-3.14")).toEqual({ value: -3.14 });
    expect(extractNumericArtifact(99)).toEqual({ value: 99 });
  });

  test("工具结果 content 形态的纯数值 → 产出", () => {
    expect(extractNumericArtifact({ content: [{ type: "text", text: "150" }] })).toEqual({ value: 150 });
  });

  test("非纯数值文本 → null（避免误报）", () => {
    expect(extractNumericArtifact("结果是 42 伏特")).toBeNull();
    expect(extractNumericArtifact("line1\n42\nline3")).toBeNull();
    expect(extractNumericArtifact({ content: [{ type: "text", text: "ok" }] })).toBeNull();
    expect(extractNumericArtifact(null)).toBeNull();
    expect(extractNumericArtifact(undefined)).toBeNull();
  });
});

describe("observeToolCall（点2 静默错误判据接线）", () => {
  test("off 模式：零评估、可疑=false（攒数据期默认行为）", () => {
    const result = observeToolCall({
      toolName: "run_model",
      artifact: { value: 999, unit: "WRONG" },
      params: { numericRange: { min: 0, max: 100 }, expectedUnit: "SI" },
      modeOverride: "off",
    });
    expect(result.mode).toBe("off");
    expect(result.evaluated).toBe(false);
    expect(result.suspicious).toBe(false);
  });

  test("artifact=null：无数值产物，判据跳过", () => {
    const result = observeToolCall({
      toolName: "read_file",
      artifact: null,
      modeOverride: "on",
    });
    expect(result.evaluated).toBe(false);
    expect(result.suspicious).toBe(false);
  });

  test("shadow/on + 领域参数：静默错误被识别为 suspicious", () => {
    const result = observeToolCall({
      toolName: "run_model",
      artifact: { value: 999, unit: "WRONG" },
      params: { numericRange: { min: 0, max: 100 }, expectedUnit: "SI" },
      modeOverride: "shadow",
    });
    expect(result.evaluated).toBe(true);
    expect(result.suspicious).toBe(true);
    expect(result.report?.symptoms.length).toBeGreaterThan(0);
  });

  test("无领域参数注入：内置判据全跳过，对现有工具链透明", () => {
    const result = observeToolCall({
      toolName: "anything",
      artifact: { value: 42 },
      modeOverride: "on",
    });
    expect(result.evaluated).toBe(true);
    expect(result.suspicious).toBe(false); // 无 params → 所有判据 ok
  });

  test("自定义判据（EDA 阻抗）注入生效", () => {
    const result = observeToolCall({
      toolName: "eda_check",
      artifact: { value: 1, impedanceOhm: 120 },
      params: { maxImpedanceOhm: 100 },
      checks: [{
        id: "eda-impedance",
        run: (a, p) => {
          const ok = (a.impedanceOhm as number) <= (p.maxImpedanceOhm as number);
          return ok
            ? { checkId: "eda-impedance", ok: true }
            : { checkId: "eda-impedance", ok: false, symptom: "阻抗超标" };
        },
      }],
      modeOverride: "on",
    });
    expect(result.suspicious).toBe(true);
    expect(result.report?.symptoms).toContain("阻抗超标");
  });
});

type Ctx = { ok: boolean };

const milestones: Milestone<Ctx>[] = [
  { id: "prepare", name: "准备", requiredChecks: [{ id: "ready", description: "就绪", run: (c) => ({ ok: c.ok }) }] },
  { id: "run", name: "运行", requiredChecks: [{ id: "done", description: "完成", run: (c) => ({ ok: c.ok }) }] },
];

describe("checkMilestoneAdvance（点1 执行期关口接线）", () => {
  test("off 模式：零评估、不阻塞", () => {
    const result = checkMilestoneAdvance({
      milestones,
      currentId: "prepare",
      context: { ok: false },
      modeOverride: "off",
    });
    expect(result.evaluated).toBe(false);
    expect(result.blocked).toBe(false);
  });

  test("当前关不过 → blocked=true（on 模式可据此拦截推进）", () => {
    const result = checkMilestoneAdvance({
      milestones,
      currentId: "prepare",
      context: { ok: false },
      modeOverride: "on",
    });
    expect(result.evaluated).toBe(true);
    expect(result.blocked).toBe(true);
    expect(result.advance?.allow).toBe(false);
  });

  test("当前关通过 → 放行到下一关", () => {
    const result = checkMilestoneAdvance({
      milestones,
      currentId: "prepare",
      context: { ok: true },
      modeOverride: "shadow",
    });
    expect(result.blocked).toBe(false);
    expect(result.advance?.nextMilestoneId).toBe("run");
  });
});

describe("evaluateCurrentMilestone（诊断视图）", () => {
  test("off 模式不评估", () => {
    const result = evaluateCurrentMilestone({
      milestones,
      currentId: "prepare",
      context: { ok: false },
      modeOverride: "off",
    });
    expect(result.evaluated).toBe(false);
  });

  test("当前关未过 → 返回诊断，含失败检查 id", () => {
    const result = evaluateCurrentMilestone({
      milestones,
      currentId: "prepare",
      context: { ok: false },
      modeOverride: "on",
    });
    expect(result.evaluated).toBe(true);
    expect(result.evaluation?.failedChecks).toEqual(["ready"]);
  });

  test("未知里程碑 → 不评估（fail-closed，由 advanceWorkflow 处理阻塞）", () => {
    const result = evaluateCurrentMilestone({
      milestones,
      currentId: "unknown",
      context: { ok: true },
      modeOverride: "on",
    });
    expect(result.evaluated).toBe(false);
  });
});
