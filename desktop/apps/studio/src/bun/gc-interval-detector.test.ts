import { describe, expect, it } from "bun:test";
import { detectGcMinIntervalMs } from "./gc-interval-detector";

const MB = 1024 * 1024;

describe("detectGcMinIntervalMs", () => {
  it("默认场景返回 10min", () => {
    expect(
      detectGcMinIntervalMs({
        bytes: 256 * MB,
        bytesThreshold: 256 * MB,
        turns: 100,
        turnsThreshold: 200,
      }),
    ).toBe(10 * 60_000);
  });

  it("仓库远超阈值缩短到 5min", () => {
    expect(
      detectGcMinIntervalMs({
        bytes: 400 * MB,
        bytesThreshold: 256 * MB,
        turns: 100,
        turnsThreshold: 200,
      }),
    ).toBe(5 * 60_000);
  });

  it("快照接近上限缩短到 5min", () => {
    expect(
      detectGcMinIntervalMs({
        bytes: 100 * MB,
        bytesThreshold: 256 * MB,
        turns: 190,
        turnsThreshold: 200,
      }),
    ).toBe(5 * 60_000);
  });

  it("仓库小且快照少拉长到 20min", () => {
    expect(
      detectGcMinIntervalMs({
        bytes: 50 * MB,
        bytesThreshold: 256 * MB,
        turns: 20,
        turnsThreshold: 200,
      }),
    ).toBe(20 * 60_000);
  });

  it("仓库小但快照多保持默认", () => {
    expect(
      detectGcMinIntervalMs({
        bytes: 50 * MB,
        bytesThreshold: 256 * MB,
        turns: 150,
        turnsThreshold: 200,
      }),
    ).toBe(10 * 60_000);
  });

  it("零值安全处理", () => {
    expect(
      detectGcMinIntervalMs({
        bytes: 0,
        bytesThreshold: 256 * MB,
        turns: 0,
        turnsThreshold: 200,
      }),
    ).toBe(20 * 60_000);
  });
});
