/**
 * 自愈置信度参数自适应单测。
 */
import { describe, expect, test } from "bun:test";

import { DEFAULT_BASE, DEFAULT_STEP, getSelfHealParams } from "./self-heal-params-detector";

describe("getSelfHealParams：默认参数", () => {
  test("不传类别时返回默认参数", () => {
    const p = getSelfHealParams();
    expect(p.base).toBe(DEFAULT_BASE);
    expect(p.step).toBe(DEFAULT_STEP);
  });

  test("unknown 类别返回默认参数", () => {
    const p = getSelfHealParams("unknown");
    expect(p.base).toBe(DEFAULT_BASE);
    expect(p.step).toBe(DEFAULT_STEP);
  });
});

describe("getSelfHealParams：确定性高的错误类别", () => {
  test("command_not_found → base=0.70, step=0.20", () => {
    const p = getSelfHealParams("command_not_found");
    expect(p.base).toBe(0.7);
    expect(p.step).toBe(0.2);
  });

  test("sandbox_blocked → base=0.70, step=0.20", () => {
    const p = getSelfHealParams("sandbox_blocked");
    expect(p.base).toBe(0.7);
    expect(p.step).toBe(0.2);
  });
});

describe("getSelfHealParams：可能是偶发的错误类别", () => {
  test("timeout → base=0.30, step=0.10", () => {
    const p = getSelfHealParams("timeout");
    expect(p.base).toBe(0.3);
    expect(p.step).toBe(0.1);
  });

  test("network → base=0.30, step=0.10", () => {
    const p = getSelfHealParams("network");
    expect(p.base).toBe(0.3);
    expect(p.step).toBe(0.1);
  });
});

describe("getSelfHealParams：中间态错误类别", () => {
  test("permission_denied → base=0.60", () => {
    const p = getSelfHealParams("permission_denied");
    expect(p.base).toBe(0.6);
  });

  test("file_not_found → base=0.50（默认）", () => {
    const p = getSelfHealParams("file_not_found");
    expect(p.base).toBe(0.5);
  });
});
