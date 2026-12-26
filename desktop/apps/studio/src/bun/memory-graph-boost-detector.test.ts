import { describe, expect, test } from "bun:test";

import { getMemoryGraphBoostParams } from "./memory-graph-boost-detector";

describe("getMemoryGraphBoostParams", () => {
  test("默认（中等图谱 50-100）→ 基线值", () => {
    const p = getMemoryGraphBoostParams(80);
    expect(p.boostPerHit).toBe(0.08);
    expect(p.boostCap).toBe(0.24);
    expect(p.expandMax).toBe(5);
  });

  test("图谱大（>500）→ 每次命中加分小", () => {
    const p = getMemoryGraphBoostParams(600);
    expect(p.boostPerHit).toBe(0.05);
    expect(p.boostCap).toBe(0.15);
  });

  test("图谱很大（>2000）→ 更保守 + 扩池上限高", () => {
    const p = getMemoryGraphBoostParams(3000);
    expect(p.boostPerHit).toBe(0.03);
    expect(p.boostCap).toBe(0.1);
    expect(p.expandMax).toBe(8);
  });

  test("图谱小（<50）→ 每次命中加分大", () => {
    const p = getMemoryGraphBoostParams(30);
    expect(p.boostPerHit).toBe(0.12);
    expect(p.boostCap).toBe(0.3);
  });

  test("图谱极小（<10）→ 更激进 + 扩池上限低", () => {
    const p = getMemoryGraphBoostParams(5);
    expect(p.boostPerHit).toBe(0.15);
    expect(p.boostCap).toBe(0.36);
    expect(p.expandMax).toBe(3);
  });

  test("图谱中等偏大（100-500）→ 扩池上限提高", () => {
    const p = getMemoryGraphBoostParams(200);
    expect(p.expandMax).toBe(7);
  });

  test("空图谱 → 最激进", () => {
    const p = getMemoryGraphBoostParams(0);
    expect(p.boostPerHit).toBe(0.15);
    expect(p.boostCap).toBe(0.36);
    expect(p.expandMax).toBe(3);
  });
});
