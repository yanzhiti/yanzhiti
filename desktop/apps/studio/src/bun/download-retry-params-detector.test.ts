import { describe, expect, it } from "bun:test";
import { getDownloadRetryParams } from "./download-retry-params-detector";

describe("download-retry-params-detector", () => {
  it("未知大小→默认", () => {
    const p = getDownloadRetryParams(null);
    expect(p.partAttempts).toBe(3);
    expect(p.rounds).toBe(2);
  });

  it("极小文件(<10MB)→快速失败", () => {
    const p = getDownloadRetryParams(5 * 1024 * 1024);
    expect(p.partAttempts).toBe(2);
    expect(p.rounds).toBe(1);
  });

  it("小文件(10MB)→默认", () => {
    const p = getDownloadRetryParams(10 * 1024 * 1024);
    expect(p.partAttempts).toBe(3);
    expect(p.rounds).toBe(2);
  });

  it("中文件(100MB)→默认", () => {
    const p = getDownloadRetryParams(100 * 1024 * 1024);
    expect(p.partAttempts).toBe(3);
    expect(p.rounds).toBe(2);
  });

  it("大文件(1GB)→默认（边界）", () => {
    const p = getDownloadRetryParams(1024 * 1024 * 1024);
    expect(p.partAttempts).toBe(3);
    expect(p.rounds).toBe(2);
  });

  it("大文件(>1GB)→更多重试", () => {
    const p = getDownloadRetryParams(2 * 1024 * 1024 * 1024);
    expect(p.partAttempts).toBe(5);
    expect(p.rounds).toBe(3);
  });
});
