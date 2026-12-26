import { describe, expect, it } from "bun:test";
import { DEFAULT_MAX_RECORDS, getSnapshotMaxRecords } from "./snapshot-max-records-detector";

describe("snapshot-max-records-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getSnapshotMaxRecords(10)).toBe(DEFAULT_MAX_RECORDS);
  });

  it("记录多时提高上限", () => {
    expect(getSnapshotMaxRecords(160)).toBeGreaterThanOrEqual(300);
    expect(getSnapshotMaxRecords(260)).toBeGreaterThanOrEqual(400);
  });

  it("钳位到 [50, 500]", () => {
    expect(getSnapshotMaxRecords(0)).toBeGreaterThanOrEqual(50);
    expect(getSnapshotMaxRecords(0)).toBeLessThanOrEqual(500);
    expect(getSnapshotMaxRecords(10000)).toBeLessThanOrEqual(500);
  });
});
