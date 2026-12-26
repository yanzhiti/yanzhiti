import { describe, expect, it } from "bun:test";
import { detectUsageScanLimit } from "./usage-scan-limit-detector";

describe("detectUsageScanLimit", () => {
  it("0 轮返回 20000（匹配原默认值）", () => {
    expect(detectUsageScanLimit(0)).toBe(20_000);
  });

  it("10 轮返回 30000", () => {
    expect(detectUsageScanLimit(10)).toBe(30_000);
  });

  it("30 轮封顶 50000", () => {
    expect(detectUsageScanLimit(30)).toBe(50_000);
  });

  it("100 轮封顶 50000", () => {
    expect(detectUsageScanLimit(100)).toBe(50_000);
  });

  it("5 轮返回 25000", () => {
    expect(detectUsageScanLimit(5)).toBe(25_000);
  });
});
