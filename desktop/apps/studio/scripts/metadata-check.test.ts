// @ts-nocheck — 测试文件，.mjs/.ts import 由 bun 运行时正确解析
import { describe, expect, it } from "bun:test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { verifyMetadataConsistency } from "./metadata-check.mjs";

describe("verifyMetadataConsistency", () => {
  const baseDir = join(import.meta.dirname, "..", "build", "_test-metadata-check");
  // 每个用例独立子目录，避免共享目录在 Windows 上的文件锁争用。
  const emptyDir = join(baseDir, "empty");
  const peDir = join(baseDir, "with-pe");

  it("目录不存在时返回 ok + warning", () => {
    const r = verifyMetadataConsistency(join(baseDir, "nonexistent"), "XINGZIER");
    expect(r.ok).toBe(true);
    expect(r.violations.length).toBe(0);
    expect(r.warning).toBeTruthy();
  });

  it("空目录时返回 ok + warning", () => {
    mkdirSync(emptyDir, { recursive: true });
    const r = verifyMetadataConsistency(emptyDir, "XINGZIER");
    expect(r.ok).toBe(true);
    expect(r.warning).toBeTruthy();
  });

  it("有 PE 文件时执行校验（powershell 不可用时 fail-closed）", () => {
    mkdirSync(peDir, { recursive: true });
    // 写一个假 .exe（不是真 PE，powershell 会返回空 CompanyName）
    writeFileSync(join(peDir, "fake.exe"), Buffer.alloc(2048, 0));
    const r = verifyMetadataConsistency(peDir, "XINGZIER");
    // 断言修正：实现已改为 fail-closed —— powershell 不可用就读不到 PE 版本资源，
    // 漏标的安装包会静默流出，不能再「降级告警放行」。macOS/Linux 上无 powershell，
    // 预期 ok:false 且带 warning（提示改在 Windows 环境校验）。
    expect(r.ok).toBe(false);
    expect(r.warning).toBeTruthy();
  });
});

describe("publisher.ts 常量", () => {
  it("REGISTERED_PUBLISHER = XINGZIER", async () => {
    const mod = await import("../src/shared/publisher.ts");
    expect(mod.REGISTERED_PUBLISHER).toBe("XINGZIER");
  });

  it("LEGAL_ENTITY_CN = 深圳市行自迩科技有限公司", async () => {
    const mod = await import("../src/shared/publisher.ts");
    expect(mod.LEGAL_ENTITY_CN).toBe("深圳市行自迩科技有限公司");
  });

  it("LEGAL_COPYRIGHT 包含 XINGZIER", async () => {
    const mod = await import("../src/shared/publisher.ts");
    expect(mod.LEGAL_COPYRIGHT).toContain("XINGZIER");
  });
});
