import { describe, expect, test } from "bun:test";

import { wwoCategory, WEATHER_TTL_MS } from "./weather";

describe("WWO weather code → 天象分类（wwoCategory：wttr.in 的 weatherCode）", () => {
  test("晴 / 局部多云 / 多云 / 阴", () => {
    expect(wwoCategory(113)).toBe("clear");
    expect(wwoCategory(116)).toBe("partly");
    expect(wwoCategory(119)).toBe("overcast");
    expect(wwoCategory(122)).toBe("overcast");
  });

  test("雾 / 薄雾 / 冻雾", () => {
    expect(wwoCategory(143)).toBe("fog");
    expect(wwoCategory(248)).toBe("fog");
    expect(wwoCategory(260)).toBe("fog");
  });

  test("雨系：零星小雨 / 毛毛雨 / 雨 / 冻雨 / 阵雨 / 雨夹雪 / 冰粒", () => {
    for (const code of [
      176, 182, 185, 263, 266, 281, 283, 284, 293, 296, 302, 305, 308, 311, 314, 317, 320, 350, 353,
      356, 359, 362, 365, 374, 377,
    ]) {
      expect(wwoCategory(code)).toBe("rain");
    }
  });

  test("雪系：雪 / 吹雪 / 阵雪", () => {
    for (const code of [179, 227, 230, 323, 326, 329, 332, 335, 338, 368, 371]) {
      expect(wwoCategory(code)).toBe("snow");
    }
  });

  test("雷暴", () => {
    for (const code of [200, 386, 392, 393, 396, 399]) {
      expect(wwoCategory(code)).toBe("storm");
    }
  });

  test("表外 / 非法值 → null（无事件不渲染）", () => {
    expect(wwoCategory(114)).toBeNull(); // WWO 表空洞
    expect(wwoCategory(150)).toBeNull();
    expect(wwoCategory(-1)).toBeNull();
    expect(wwoCategory(400)).toBeNull();
    expect(wwoCategory(Number.NaN)).toBeNull();
    expect(wwoCategory(113.5)).toBeNull();
  });

  test("有效期常量：拉取 30min，失效阈值 2h", () => {
    expect(WEATHER_TTL_MS).toBe(2 * 60 * 60_000);
  });
});
