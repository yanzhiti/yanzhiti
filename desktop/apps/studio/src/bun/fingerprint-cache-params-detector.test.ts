import { describe, it, expect } from "bun:test";
import { detectFingerprintTtl, detectFingerprintMax } from "./fingerprint-cache-params-detector";

describe("detectFingerprintTtl", () => {
  it("returns 60s for small cache", () => {
    expect(detectFingerprintTtl(0)).toBe(60_000);
    expect(detectFingerprintTtl(19)).toBe(60_000);
  });

  it("returns 80s for cacheSize >= 20", () => {
    expect(detectFingerprintTtl(20)).toBe(80_000);
    expect(detectFingerprintTtl(49)).toBe(80_000);
  });

  it("returns 100s for cacheSize >= 50", () => {
    expect(detectFingerprintTtl(50)).toBe(100_000);
    expect(detectFingerprintTtl(99)).toBe(100_000);
  });

  it("returns 120s cap for cacheSize >= 100", () => {
    expect(detectFingerprintTtl(100)).toBe(120_000);
    expect(detectFingerprintTtl(500)).toBe(120_000);
  });
});

describe("detectFingerprintMax", () => {
  it("returns default for small cache", () => {
    expect(detectFingerprintMax(0, 128)).toBe(128);
    expect(detectFingerprintMax(127, 128)).toBe(128);
  });

  it("returns 2x default when cacheSize >= default", () => {
    expect(detectFingerprintMax(128, 128)).toBe(256);
    expect(detectFingerprintMax(255, 128)).toBe(256);
  });

  it("returns 3x default when cacheSize >= 2x default", () => {
    expect(detectFingerprintMax(256, 128)).toBe(384);
    expect(detectFingerprintMax(383, 128)).toBe(384);
  });

  it("returns 4x default cap when cacheSize >= 3x default", () => {
    expect(detectFingerprintMax(384, 128)).toBe(512);
    expect(detectFingerprintMax(1000, 128)).toBe(512);
  });

  it("works with defaultMax=256", () => {
    expect(detectFingerprintMax(0, 256)).toBe(256);
    expect(detectFingerprintMax(256, 256)).toBe(512);
    expect(detectFingerprintMax(512, 256)).toBe(768);
    expect(detectFingerprintMax(768, 256)).toBe(1024);
  });
});
