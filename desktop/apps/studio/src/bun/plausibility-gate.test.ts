import { describe, expect, test } from "bun:test";

import {
  DEFAULT_PLAUSIBILITY_CHECKS,
  runPlausibilityChecks,
  validateDomainParams,
  type DomainParams,
  type PlausibilityCheck,
} from "./plausibility-gate";

describe("validateDomainParams", () => {
  test("合法参数 → null", () => {
    expect(validateDomainParams({
      numericRange: { min: 0, max: 100 },
      conservationTolerance: 0.01,
      outputBounds: { min: -10, max: 10 },
    })).toBeNull();
  });

  test("倒置边界 / 负容差 → 拒绝（fail-closed）", () => {
    expect(validateDomainParams({ numericRange: { min: 100, max: 0 } })).toContain("numericRange");
    expect(validateDomainParams({ conservationTolerance: -1 })).toContain("conservationTolerance");
    expect(validateDomainParams({ outputBounds: { min: 10, max: -10 } })).toContain("outputBounds");
  });

  test("空参数合法", () => {
    expect(validateDomainParams({})).toBeNull();
  });
});

describe("runPlausibilityChecks", () => {
  test("全部通过 → ok=true, symptoms 为空", () => {
    const report = runPlausibilityChecks(
      { value: 50, unit: "SI", inputs: [10, 20], outputs: [30] },
      {
        numericRange: { min: 0, max: 100 },
        expectedUnit: "SI",
        conservationTolerance: 0.001,
        outputBounds: { min: 0, max: 100 },
      },
    );
    expect(report.ok).toBe(true);
    expect(report.paramError).toBeNull();
    expect(report.symptoms).toEqual([]);
    expect(report.results.length).toBe(DEFAULT_PLAUSIBILITY_CHECKS.length);
  });

  test("参数越界 → 症状指出区间（KI 参数范围关口）", () => {
    const report = runPlausibilityChecks(
      { value: 150, unit: "SI" },
      { numericRange: { min: 0, max: 100 } },
    );
    expect(report.ok).toBe(false);
    expect(report.symptoms.some((s) => s.includes("150"))).toBe(true);
  });

  test("单位错配被拦（KI 55% 诊断类别）", () => {
    const report = runPlausibilityChecks(
      { value: 1, unit: "imperial" },
      { expectedUnit: "SI" },
    );
    expect(report.ok).toBe(false);
    expect(report.symptoms.some((s) => s.includes("单位"))).toBe(true);
  });

  test("守恒残差超限 → 拦住（KI 守恒关口）", () => {
    const report = runPlausibilityChecks(
      { value: 1, inputs: [10, 20], outputs: [25] },
      { conservationTolerance: 0.01 },
    );
    expect(report.ok).toBe(false);
    expect(report.symptoms.some((s) => s.includes("守恒残差"))).toBe(true);
  });

  test("缺输入/输出或容差时守恒判据跳过，不误报", () => {
    const report = runPlausibilityChecks({ value: 1 }, { conservationTolerance: 0.01 });
    const conservation = report.results.find((r) => r.checkId === "conservation-residual");
    expect(conservation?.ok).toBe(true);
    expect(report.ok).toBe(true);
  });

  test("领域参数非法 → 直接拒绝，不跑判据（fail-closed）", () => {
    const report = runPlausibilityChecks(
      { value: 50, unit: "SI" },
      { numericRange: { min: 100, max: 0 } },
    );
    expect(report.ok).toBe(false);
    expect(report.paramError).toContain("numericRange");
    expect(report.results).toEqual([]);
  });

  test("自定义判据 + 领域字段注入（EDA/BMS 场景扩展）", () => {
    const edaCheck: PlausibilityCheck = {
      id: "eda-impedance",
      run: (artifact, params) => {
        const max = params.maxImpedanceOhm as number;
        const ok = (artifact.impedanceOhm as number) <= max;
        return ok
          ? { checkId: "eda-impedance", ok: true }
          : { checkId: "eda-impedance", ok: false, symptom: `阻抗超标`, diagnosis: "EDA 电气约束" };
      },
    };
    const report = runPlausibilityChecks(
      { value: 1, impedanceOhm: 120 },
      { maxImpedanceOhm: 100 },
      [edaCheck],
    );
    expect(report.ok).toBe(false);
    expect(report.symptoms).toContain("阻抗超标");
    expect(report.results[0]?.diagnosis).toBe("EDA 电气约束");
  });

  test("判据抛异常 → 记为失败，不向外抛", () => {
    const exploding: PlausibilityCheck = {
      id: "boom",
      run: () => { throw new Error("kaboom"); },
    };
    const report = runPlausibilityChecks({ value: 1 }, {}, [exploding]);
    expect(report.ok).toBe(false);
    expect(report.results[0]?.diagnosis).toContain("kaboom");
  });

  test("KI 语义：平滑但无意义的产物被领域判据拦下", () => {
    // 曲线平滑（value 合法、单位对），但守恒残差巨大 → 物理上无意义
    const report = runPlausibilityChecks(
      { value: 42, unit: "SI", inputs: [100], outputs: [5] },
      { expectedUnit: "SI", conservationTolerance: 0.1, numericRange: { min: 0, max: 100 } },
    );
    expect(report.ok).toBe(false);
    expect(report.symptoms.some((s) => s.includes("守恒"))).toBe(true);
    // 其他关口全过——证明拦住它的正是领域判据，而非通用测试
    const nonConservation = report.results.filter((r) => r.checkId !== "conservation-residual");
    expect(nonConservation.every((r) => r.ok)).toBe(true);
  });
});
