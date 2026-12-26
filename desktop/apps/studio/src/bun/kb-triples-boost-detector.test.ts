import { describe, expect, it } from "bun:test";
import {
  DEFAULT_KB_GRAPH_BOOST_PER_WEIGHT,
  DEFAULT_KB_GRAPH_BOOST_CAP,
  DEFAULT_KB_GRAPH_EXPAND_MAX,
  getKbGraphBoostParams,
} from "./kb-triples-boost-detector";

describe("kb-triples-boost-detector", () => {
  it("默认值与原常量一致（向后兼容）", () => {
    expect(DEFAULT_KB_GRAPH_BOOST_PER_WEIGHT).toBe(0.06);
    expect(DEFAULT_KB_GRAPH_BOOST_CAP).toBe(0.18);
    expect(DEFAULT_KB_GRAPH_EXPAND_MAX).toBe(3);
  });

  it("中等图谱 + 中等命中 + 中等池 → 默认参数", () => {
    const p = getKbGraphBoostParams(200, 3, 30);
    expect(p.boostPerWeight).toBe(DEFAULT_KB_GRAPH_BOOST_PER_WEIGHT);
    expect(p.boostCap).toBe(DEFAULT_KB_GRAPH_BOOST_CAP);
    expect(p.expandMax).toBe(DEFAULT_KB_GRAPH_EXPAND_MAX);
  });

  it("三元组很多（>2000）→ 保守参数", () => {
    const p = getKbGraphBoostParams(3000, 3, 30);
    expect(p.boostPerWeight).toBe(0.04);
    expect(p.boostCap).toBe(0.12);
    expect(p.expandMax).toBe(4);
  });

  it("三元组多（>500）→ 适中参数", () => {
    const p = getKbGraphBoostParams(800, 3, 30);
    expect(p.boostPerWeight).toBe(0.05);
    expect(p.boostCap).toBe(0.15);
    expect(p.expandMax).toBe(3);
  });

  it("三元组少（<50）→ 激进参数", () => {
    const p = getKbGraphBoostParams(30, 3, 30);
    expect(p.boostPerWeight).toBe(0.1);
    expect(p.boostCap).toBe(0.25);
    expect(p.expandMax).toBe(2);
  });

  it("三元组极少（<10）→ 最激进参数", () => {
    const p = getKbGraphBoostParams(5, 3, 30);
    expect(p.boostPerWeight).toBe(0.12);
    expect(p.boostCap).toBe(0.3);
    expect(p.expandMax).toBe(1);
  });

  it("命中实体多（>5）→ cap 降低", () => {
    const base = getKbGraphBoostParams(200, 3, 30);
    const many = getKbGraphBoostParams(200, 8, 30);
    expect(many.boostCap).toBeCloseTo(base.boostCap * 0.8, 5);
    expect(many.boostPerWeight).toBe(base.boostPerWeight);
  });

  it("命中实体唯一（=1）→ cap 提高", () => {
    const base = getKbGraphBoostParams(200, 3, 30);
    const one = getKbGraphBoostParams(200, 1, 30);
    expect(one.boostCap).toBeCloseTo(base.boostCap * 1.15, 5);
  });

  it("候选池大（>50）→ 扩池上限提高", () => {
    const p = getKbGraphBoostParams(200, 3, 80);
    expect(p.expandMax).toBe(DEFAULT_KB_GRAPH_EXPAND_MAX + 1);
  });

  it("候选池小（<10）→ 扩池上限降低", () => {
    const p = getKbGraphBoostParams(200, 3, 5);
    expect(p.expandMax).toBe(Math.max(1, DEFAULT_KB_GRAPH_EXPAND_MAX - 1));
  });

  it("三元组极少 + 候选池小 → expandMax 钳位到 1", () => {
    const p = getKbGraphBoostParams(5, 3, 5);
    expect(p.expandMax).toBe(1);
  });

  it("所有参数在钳位区间内", () => {
    const cases: [number, number, number][] = [
      [0, 0, 0],
      [1, 1, 1],
      [10, 2, 5],
      [100, 5, 20],
      [1000, 10, 100],
      [5000, 20, 200],
    ];
    for (const [t, d, p] of cases) {
      const r = getKbGraphBoostParams(t, d, p);
      expect(r.boostPerWeight).toBeGreaterThanOrEqual(0.02);
      expect(r.boostPerWeight).toBeLessThanOrEqual(0.2);
      expect(r.boostCap).toBeGreaterThanOrEqual(0.05);
      expect(r.boostCap).toBeLessThanOrEqual(0.4);
      expect(r.expandMax).toBeGreaterThanOrEqual(1);
      expect(r.expandMax).toBeLessThanOrEqual(8);
      expect(Number.isInteger(r.expandMax)).toBe(true);
    }
  });
});
