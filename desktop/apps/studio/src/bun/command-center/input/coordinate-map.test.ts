/**
 * 测试：坐标映射。
 */
import { describe, test, expect } from "bun:test";
import { mapCoordinates, reverseMap, type ScreenMapping } from "./coordinate-map";

describe("coordinate-map", () => {
  const mapping: ScreenMapping = {
    viewWidth: 800,
    viewHeight: 600,
    screenWidth: 1920,
    screenHeight: 1080,
  };

  test("mapCoordinates: 等比放大", () => {
    const result = mapCoordinates(400, 300, mapping);
    expect(result.x).toBe(960);
    expect(result.y).toBe(540);
  });

  test("mapCoordinates: 原点不变", () => {
    const result = mapCoordinates(0, 0, mapping);
    expect(result.x).toBe(0);
    expect(result.y).toBe(0);
  });

  test("mapCoordinates: 右下角", () => {
    const result = mapCoordinates(800, 600, mapping);
    expect(result.x).toBe(1920);
    expect(result.y).toBe(1080);
  });

  test("reverseMap: 反向映射", () => {
    const result = reverseMap(960, 540, mapping);
    expect(result.x).toBe(400);
    expect(result.y).toBe(300);
  });

  test("map ∘ reverseMap = identity", () => {
    const x = 123,
      y = 456;
    const mapped = mapCoordinates(x, y, mapping);
    const reversed = reverseMap(mapped.x, mapped.y, mapping);
    expect(Math.abs(reversed.x - x)).toBeLessThanOrEqual(1);
    expect(Math.abs(reversed.y - y)).toBeLessThanOrEqual(1);
  });
});
