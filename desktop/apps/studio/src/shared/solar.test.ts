import { describe, expect, test } from "bun:test";

import {
  SOLAR_FALLBACK,
  inferSystemLocation,
  isNightAt,
  localeRegion,
  solarDaylight,
  standardOffsetMinutes,
} from "./solar";

const SHANGHAI = { lat: 31.2304, lon: 121.4737 };
const atLocal = (year: number, month: number, day: number, hour = 12) =>
  new Date(year, month, day, hour, 0, 0).getTime();
/** 取上海当地钟点（UTC+8），与跑测试机器的时区无关。 */
const shanghaiHour = (ms: number) => new Date(ms + 8 * 3_600_000).getUTCHours();

describe("太阳位置 / 昼夜判定（岛用，与桌宠 TTS 22–08 解耦）", () => {
  test("真实日出/日落随季节变化：上海 11 月昼长比 6 月短 2 小时以上", () => {
    const nov = solarDaylight(atLocal(2026, 10, 12), SHANGHAI.lat, SHANGHAI.lon)!;
    const jun = solarDaylight(atLocal(2026, 5, 12), SHANGHAI.lat, SHANGHAI.lon)!;
    expect(nov).not.toBeNull();
    expect(jun).not.toBeNull();
    const novLength = nov.sunsetAt - nov.sunriseAt;
    const junLength = jun.sunsetAt - jun.sunriseAt;
    expect(junLength - novLength).toBeGreaterThan(2 * 3_600_000);
    // 比当日钟点，不比绝对 epoch（11 月的时间戳当然晚于 6 月）。
    expect(shanghaiHour(nov.sunriseAt)).toBeGreaterThan(shanghaiHour(jun.sunriseAt));
    expect(shanghaiHour(nov.sunsetAt)).toBeLessThan(shanghaiHour(jun.sunsetAt));
  });

  test("严格日出/日落：同一天 sunrise < sunset，昼长在合理区间", () => {
    const dl = solarDaylight(atLocal(2026, 10, 12), SHANGHAI.lat, SHANGHAI.lon)!;
    expect(dl.sunriseAt).toBeLessThan(dl.sunsetAt);
    expect(dl.sunsetAt - dl.sunriseAt).toBeGreaterThan(8 * 3_600_000);
    expect(dl.sunsetAt - dl.sunriseAt).toBeLessThan(16 * 3_600_000);
  });

  test("isNightAt：日出前 / 日落后为天黑，日出到日落之间为白天", () => {
    const NOW = 1_000_000_000;
    const daylight = { sunriseAt: NOW - 3_600_000, sunsetAt: NOW + 3_600_000 };
    expect(isNightAt(daylight.sunriseAt - 1, daylight)).toBe(true);
    expect(isNightAt(daylight.sunriseAt, daylight)).toBe(false);
    expect(isNightAt(NOW, daylight)).toBe(false);
    expect(isNightAt(daylight.sunsetAt, daylight)).toBe(true);
  });

  test("无位置信息：回退固定 6:00–18:00（6 点转白天，18 点转天黑）", () => {
    expect(SOLAR_FALLBACK.dayStartHour).toBe(6);
    expect(SOLAR_FALLBACK.dayEndHour).toBe(18);
    const at = (h: number) => atLocal(2026, 10, 12, h);
    expect(isNightAt(at(0), null)).toBe(true);
    expect(isNightAt(at(5), null)).toBe(true);
    expect(isNightAt(at(6), null)).toBe(false);
    expect(isNightAt(at(17), null)).toBe(false);
    expect(isNightAt(at(18), null)).toBe(true);
    expect(isNightAt(at(23), null)).toBe(true);
  });

  test("极昼 / 极夜：78°N 夏至太阳不落、冬至太阳不升", () => {
    const summer = solarDaylight(atLocal(2026, 5, 21), 78, 15)!;
    expect(summer.sunriseAt).toBe(Number.NEGATIVE_INFINITY);
    expect(summer.sunsetAt).toBe(Number.POSITIVE_INFINITY);
    expect(isNightAt(atLocal(2026, 5, 21), summer)).toBe(false);

    const winter = solarDaylight(atLocal(2026, 11, 21), 78, 15)!;
    expect(winter.sunriseAt).toBe(Number.POSITIVE_INFINITY);
    expect(winter.sunsetAt).toBe(Number.NEGATIVE_INFINITY);
    expect(isNightAt(atLocal(2026, 11, 21), winter)).toBe(true);
  });

  test("非法入参返回 null（交给 6–18 兜底），不抛出", () => {
    expect(solarDaylight(Number.NaN, 31, 121)).toBeNull();
    expect(solarDaylight(Date.now(), 91, 121)).toBeNull();
    expect(solarDaylight(Date.now(), 31, 999)).toBeNull();
    expect(solarDaylight(Date.now(), Number.NaN, 121)).toBeNull();
  });

  test("本机离线推断：已知时区用代表城市；未知时区用区域纬度 + 标准子午线", () => {
    expect(inferSystemLocation("Asia/Shanghai", -480, "CN")).toEqual({
      lat: 31.2304,
      lon: 121.4737,
      source: "timezone",
    });
    // UTC+8 的标准子午线 = 东经 120°；区域纬度取国家中心纬度。
    expect(inferSystemLocation("Mars/Olympus", -480, "CN")).toEqual({
      lat: 35.0,
      lon: 120,
      source: "region",
    });
    // UTC-5 → 西经 75°；半小时时区（UTC+5:30 → -330 分钟）也对。
    expect(inferSystemLocation("Mars/Olympus", 300, "US")).toEqual({
      lat: 39.8,
      lon: -75,
      source: "region",
    });
    expect(inferSystemLocation("Mars/Olympus", -330, "IN")!.lon).toBeCloseTo(82.5);
    expect(inferSystemLocation("Mars/Olympus", -480, "XX")).toBeNull();
  });

  test("localeRegion / standardOffsetMinutes：从本机 Intl 设置稳定取值", () => {
    expect(localeRegion("zh-Hans-CN")).toBe("CN");
    expect(localeRegion("en-US")).toBe("US");
    expect(localeRegion("zh")).toBe("");
    expect(Number.isFinite(standardOffsetMinutes())).toBe(true);
  });
});
