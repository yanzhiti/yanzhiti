import { describe, expect, it } from "bun:test";
import { DEFAULT_MUTATION_COOLDOWN_MS, getMutationCooldownMs } from "./mutation-cooldown-detector";

const DAY = 24 * 60 * 60 * 1000;

describe("mutation-cooldown-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getMutationCooldownMs(5)).toBe(DEFAULT_MUTATION_COOLDOWN_MS);
  });

  it("变异多时缩短冷却", () => {
    expect(getMutationCooldownMs(15)).toBeLessThanOrEqual(3 * DAY);
    expect(getMutationCooldownMs(25)).toBeLessThanOrEqual(2 * DAY);
  });

  it("变异少时拉长冷却", () => {
    expect(getMutationCooldownMs(2)).toBeGreaterThanOrEqual(14 * DAY);
  });

  it("钳位到 [1天, 30天]", () => {
    expect(getMutationCooldownMs(0)).toBeGreaterThanOrEqual(DAY);
    expect(getMutationCooldownMs(0)).toBeLessThanOrEqual(30 * DAY);
    expect(getMutationCooldownMs(1000)).toBeLessThanOrEqual(30 * DAY);
  });
});
