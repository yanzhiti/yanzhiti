import { describe, expect, it } from "bun:test";
import { detectVerifyTimeout } from "./verify-timeout-detector";

describe("detectVerifyTimeout", () => {
  it("默认场景（10句 12KB证据 本地）≈ 128s", () => {
    const t = detectVerifyTimeout({ sentenceCount: 10, evidenceChars: 12_000, isLocal: true });
    // 60000 + 10*2000 + (12000/1024)*4000 ≈ 60000 + 20000 + 46875 = 126875
    expect(t).toBeGreaterThanOrEqual(125_000);
    expect(t).toBeLessThanOrEqual(130_000);
  });

  it("默认场景云端 ×0.6 ≈ 76s，接近原 90s", () => {
    const t = detectVerifyTimeout({ sentenceCount: 10, evidenceChars: 12_000, isLocal: false });
    expect(t).toBeGreaterThanOrEqual(70_000);
    expect(t).toBeLessThanOrEqual(85_000);
  });

  it("少句少证据云端不低于下限 45s", () => {
    const t = detectVerifyTimeout({ sentenceCount: 2, evidenceChars: 1_000, isLocal: false });
    expect(t).toBeGreaterThanOrEqual(45_000);
    expect(t).toBeLessThanOrEqual(60_000);
  });

  it("多句多证据本地不超过上限 240s", () => {
    const t = detectVerifyTimeout({ sentenceCount: 40, evidenceChars: 50_000, isLocal: true });
    expect(t).toBe(240_000);
  });

  it("零句零证据仍给基础超时", () => {
    const t = detectVerifyTimeout({ sentenceCount: 0, evidenceChars: 0, isLocal: true });
    expect(t).toBe(60_000);
  });

  it("云端比本地快（同特征）", () => {
    const local = detectVerifyTimeout({ sentenceCount: 15, evidenceChars: 8_000, isLocal: true });
    const cloud = detectVerifyTimeout({ sentenceCount: 15, evidenceChars: 8_000, isLocal: false });
    expect(cloud).toBeLessThan(local);
  });
});
