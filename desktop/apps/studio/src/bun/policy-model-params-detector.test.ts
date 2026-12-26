import { describe, expect, test } from "bun:test";

import { getPolicyModelParams } from "./policy-model-params-detector";

describe("getPolicyModelParams", () => {
  test("默认（中等页面）→ 基线值", () => {
    const p = getPolicyModelParams(25, 1);
    expect(p.candidateLimit).toBe(30);
    expect(p.targetFailExclusion).toBe(2);
  });

  test("页面元素多 → 提高候选上限", () => {
    const p = getPolicyModelParams(60, 1);
    expect(p.candidateLimit).toBe(40);
  });

  test("页面元素少 → 降低候选上限", () => {
    const p = getPolicyModelParams(5, 1);
    expect(p.candidateLimit).toBe(20);
  });

  test("失败目标多 → 提高排除阈值", () => {
    const p = getPolicyModelParams(25, 8);
    expect(p.targetFailExclusion).toBe(3);
  });

  test("空页面 → 降低候选上限", () => {
    const p = getPolicyModelParams(0, 0);
    expect(p.candidateLimit).toBe(20);
  });
});
