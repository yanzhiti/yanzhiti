import { describe, expect, it } from "bun:test";
import { getArtifactScanLimits } from "./artifact-scan-limits-detector";

describe("artifact-scan-limits-detector", () => {
  it("空工作区→小项目", () => {
    const l = getArtifactScanLimits(0);
    expect(l.maxScanFiles).toBe(10000);
    expect(l.maxRegister).toBe(30);
  });

  it("少条目(<5)→小项目", () => {
    const l = getArtifactScanLimits(3);
    expect(l.maxScanFiles).toBe(10000);
    expect(l.maxRegister).toBe(30);
  });

  it("中等条目(5-20)→默认", () => {
    const l = getArtifactScanLimits(10);
    expect(l.maxScanFiles).toBe(20000);
    expect(l.maxRegister).toBe(50);
  });

  it("多条目(>20)→大项目", () => {
    const l = getArtifactScanLimits(25);
    expect(l.maxScanFiles).toBe(30000);
    expect(l.maxRegister).toBe(80);
  });

  it("边界: 5→默认", () => {
    const l = getArtifactScanLimits(5);
    expect(l.maxScanFiles).toBe(20000);
    expect(l.maxRegister).toBe(50);
  });

  it("边界: 20→默认", () => {
    const l = getArtifactScanLimits(20);
    expect(l.maxScanFiles).toBe(20000);
    expect(l.maxRegister).toBe(50);
  });

  it("边界: 21→大项目", () => {
    const l = getArtifactScanLimits(21);
    expect(l.maxScanFiles).toBe(30000);
    expect(l.maxRegister).toBe(80);
  });
});
