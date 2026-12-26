import { describe, expect, test } from "bun:test";

import {
  advanceWorkflow,
  evaluateMilestone,
  type Milestone,
} from "./workflow-milestone-gate";

type Ctx = { value: number; unit: string; converged: boolean };

const milestones: Milestone<Ctx>[] = [
  {
    id: "prepare",
    name: "准备数据",
    requiredChecks: [
      { id: "unit-check", description: "单位体系已设定", run: (c) => ({ ok: c.unit === "SI", reason: `单位=${c.unit}` }) },
    ],
  },
  {
    id: "configure",
    name: "配置参数",
    requiredChecks: [
      { id: "range-check", description: "参数在范围内", run: (c) => ({ ok: c.value >= 0 && c.value <= 100, reason: `值=${c.value}` }) },
    ],
  },
  {
    id: "run",
    name: "运行模型",
    requiredChecks: [
      { id: "converge-check", description: "数值收敛", run: (c) => ({ ok: c.converged, reason: `收敛=${c.converged}` }) },
    ],
  },
];

describe("evaluateMilestone", () => {
  test("全部必过检查通过 → passed", () => {
    const result = evaluateMilestone(milestones[1]!, { value: 50, unit: "SI", converged: false });
    expect(result.passed).toBe(true);
    expect(result.failedChecks).toEqual([]);
    expect(result.milestoneId).toBe("configure");
  });

  test("检查失败 → blocked，带失败 id 与诊断原因", () => {
    const result = evaluateMilestone(milestones[1]!, { value: 150, unit: "SI", converged: true });
    expect(result.passed).toBe(false);
    expect(result.failedChecks).toEqual(["range-check"]);
    expect(result.reasons[0]).toContain("值=150");
  });

  test("检查抛异常 → fail-closed 记为失败，不向外抛", () => {
    const milestone: Milestone<Ctx> = {
      id: "explode",
      name: "会抛错的检查",
      requiredChecks: [
        { id: "thrower", description: "抛异常", run: () => { throw new Error("boom"); } },
      ],
    };
    const result = evaluateMilestone(milestone, { value: 1, unit: "SI", converged: true });
    expect(result.passed).toBe(false);
    expect(result.failedChecks).toEqual(["thrower"]);
    expect(result.reasons[0]).toContain("boom");
  });

  test("多个检查里一个失败仍会被记录", () => {
    const milestone: Milestone<Ctx> = {
      id: "multi",
      name: "多检查",
      requiredChecks: [
        { id: "a", description: "过", run: () => ({ ok: true }) },
        { id: "b", description: "挂", run: () => ({ ok: false, reason: "b failed" }) },
      ],
    };
    const result = evaluateMilestone(milestone, { value: 1, unit: "SI", converged: true });
    expect(result.passed).toBe(false);
    expect(result.failedChecks).toEqual(["b"]);
    expect(result.reasons).toEqual(["b failed"]);
  });
});

describe("advanceWorkflow", () => {
  test("当前关通过 → 放行到下一关", () => {
    const decision = advanceWorkflow(milestones, "prepare", { value: 50, unit: "SI", converged: false });
    expect(decision.allow).toBe(true);
    expect(decision.nextMilestoneId).toBe("configure");
  });

  test("当前关未通过 → 阻塞，带 blockedBy", () => {
    const decision = advanceWorkflow(milestones, "prepare", { value: 50, unit: "IMPERIAL", converged: true });
    expect(decision.allow).toBe(false);
    expect(decision.nextMilestoneId).toBeNull();
    expect(decision.blockedBy?.failedChecks).toEqual(["unit-check"]);
  });

  test("最后一关通过 → allow=true 且 nextMilestoneId=null（完成）", () => {
    const decision = advanceWorkflow(milestones, "run", { value: 50, unit: "SI", converged: true });
    expect(decision.allow).toBe(true);
    expect(decision.nextMilestoneId).toBeNull();
  });

  test("未知里程碑 → fail-closed 阻塞", () => {
    const decision = advanceWorkflow(milestones, "does-not-exist", { value: 50, unit: "SI", converged: true });
    expect(decision.allow).toBe(false);
    expect(decision.blockedBy?.failedChecks).toEqual(["unknown-milestone"]);
  });

  test("中间关未过则不能跳到后续关（严格顺序）", () => {
    // 即使 run 关的 converged=true，configure 关的 range 不过，从 configure 推进仍被拦
    const decision = advanceWorkflow(milestones, "configure", { value: -5, unit: "SI", converged: true });
    expect(decision.allow).toBe(false);
    expect(decision.blockedBy?.milestoneId).toBe("configure");
  });

  test("KI 语义：每一关都必须过，前一关过了但后一关没过照样拦在后一关", () => {
    const atPrepare = advanceWorkflow(milestones, "prepare", { value: 50, unit: "SI", converged: false });
    expect(atPrepare.allow).toBe(true); // prepare 过
    const atConfigure = advanceWorkflow(milestones, "configure", { value: 200, unit: "SI", converged: false });
    expect(atConfigure.allow).toBe(false); // configure 挂
  });
});
