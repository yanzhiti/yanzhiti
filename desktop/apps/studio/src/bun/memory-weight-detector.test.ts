import { test, expect, describe } from "bun:test";
import { scoreMemoryML } from "./memory-weight-detector";

describe("memory-weight-detector", () => {
  test("preference高相关→选中", () => {
    const result = scoreMemoryML(0.9, 0.3, 0.1, "preference");
    expect(result.selected).toBe(true);
    expect(result.score).toBeGreaterThan(0.8);
  });

  test("preference低相关→不选中", () => {
    const result = scoreMemoryML(0.2, 0.3, 0.1, "preference");
    expect(result.selected).toBe(false);
  });

  test("skill高相关高重要→选中", () => {
    const result = scoreMemoryML(0.8, 0.9, 0.1, "skill");
    expect(result.selected).toBe(true);
    expect(result.score).toBeGreaterThan(0.9);
  });

  test("skill低相关→不选中", () => {
    const result = scoreMemoryML(0.2, 0.5, 0.5, "skill");
    expect(result.selected).toBe(false);
  });

  test("experience高新鲜→选中", () => {
    const result = scoreMemoryML(0.5, 0.3, 0.9, "experience");
    expect(result.selected).toBe(true);
  });

  test("experience低新鲜→不选中", () => {
    const result = scoreMemoryML(0.5, 0.3, 0.1, "experience");
    expect(result.selected).toBe(false);
  });

  test("fact高相关→选中", () => {
    const result = scoreMemoryML(0.9, 0.3, 0.2, "fact");
    expect(result.selected).toBe(true);
  });

  test("fact低相关→不选中", () => {
    const result = scoreMemoryML(0.2, 0.3, 0.9, "fact");
    expect(result.selected).toBe(false);
  });

  test("other全低→不选中", () => {
    const result = scoreMemoryML(0.1, 0.1, 0.1, "other");
    expect(result.selected).toBe(false);
    expect(result.score).toBeLessThan(0.05);
  });

  test("未知类别用中间值", () => {
    const result = scoreMemoryML(0.5, 0.5, 0.5, "unknown");
    expect(result.score).toBeGreaterThanOrEqual(0);
    expect(result.score).toBeLessThanOrEqual(1);
  });

  test("概率值在 [0,1] 范围内", () => {
    for (const cat of ["preference", "skill", "fact", "experience", "other"]) {
      for (let r = 0; r <= 1; r += 0.25) {
        for (let i = 0; i <= 1; i += 0.25) {
          for (let rc = 0; rc <= 1; rc += 0.25) {
            const result = scoreMemoryML(r, i, rc, cat);
            expect(result.score).toBeGreaterThanOrEqual(0);
            expect(result.score).toBeLessThanOrEqual(1);
          }
        }
      }
    }
  });
});
