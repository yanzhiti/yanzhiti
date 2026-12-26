import { describe, expect, it } from "bun:test";
import { DEFAULT_ARCHIVE_AFTER_DAYS, getArchiveAfterDays } from "./archive-after-days-detector";

describe("archive-after-days-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getArchiveAfterDays(100)).toBe(DEFAULT_ARCHIVE_AFTER_DAYS);
  });

  it("记忆多时缩短归档天数", () => {
    expect(getArchiveAfterDays(300)).toBeLessThanOrEqual(90);
    expect(getArchiveAfterDays(600)).toBeLessThanOrEqual(60);
  });

  it("记忆少时延长归档天数", () => {
    expect(getArchiveAfterDays(30)).toBeGreaterThanOrEqual(180);
    expect(getArchiveAfterDays(10)).toBeGreaterThanOrEqual(365);
  });

  it("钳位到 [30, 365]", () => {
    expect(getArchiveAfterDays(0)).toBeGreaterThanOrEqual(30);
    expect(getArchiveAfterDays(0)).toBeLessThanOrEqual(365);
    expect(getArchiveAfterDays(100000)).toBeGreaterThanOrEqual(30);
    expect(getArchiveAfterDays(100000)).toBeLessThanOrEqual(365);
  });
});
