import { describe, expect, test } from "bun:test";

import { predictConflictFactors } from "./conflict-factor-detector";

describe("predictConflictFactors", () => {
  test("偏好冲突→低old高new", () => {
    const r = predictConflictFactors("preference", 2, 30);
    expect(r.oldFactor).toBeLessThan(0.4);
    expect(r.newFactor).toBeGreaterThan(0.8);
  });

  test("事实冲突→中old高new", () => {
    const r = predictConflictFactors("fact", 3, 7);
    expect(r.oldFactor).toBeGreaterThan(0.4);
    expect(r.oldFactor).toBeLessThan(0.6);
    expect(r.newFactor).toBeGreaterThan(0.7);
  });

  test("经验冲突→高old中new", () => {
    const r = predictConflictFactors("experience", 2, 90);
    expect(r.oldFactor).toBeGreaterThan(0.55);
    expect(r.newFactor).toBeLessThan(0.75);
  });

  test("技能冲突→低old高new", () => {
    const r = predictConflictFactors("skill", 3, 30);
    expect(r.oldFactor).toBeLessThan(0.45);
    expect(r.newFactor).toBeGreaterThan(0.8);
  });

  test("高权重偏好→old提高", () => {
    const r = predictConflictFactors("preference", 8, 30);
    const low = predictConflictFactors("preference", 2, 30);
    expect(r.oldFactor).toBeGreaterThan(low.oldFactor);
  });

  test("久远经验→old降低", () => {
    const r = predictConflictFactors("experience", 2, 365);
    const recent = predictConflictFactors("experience", 2, 1);
    expect(r.oldFactor).toBeLessThan(recent.oldFactor);
  });

  test("因子在合理范围内", () => {
    for (const cat of ["preference", "fact", "experience", "skill", "other"] as const) {
      const r = predictConflictFactors(cat, 5, 30);
      expect(r.oldFactor).toBeGreaterThanOrEqual(0.1);
      expect(r.oldFactor).toBeLessThanOrEqual(0.9);
      expect(r.newFactor).toBeGreaterThanOrEqual(0.3);
      expect(r.newFactor).toBeLessThanOrEqual(0.95);
    }
  });
});
