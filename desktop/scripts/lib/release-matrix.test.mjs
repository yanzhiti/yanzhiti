// fixedInstallerName — stable 固定最新版安装包链接的行为规范测试。
// 规范见 ./release-stable-installer.spec.md。
import { describe, it, expect } from "bun:test";
import { fixedInstallerName } from "./release-matrix.mjs";

const WIN = { os: "win", arch: "x64" };
const MAC = { os: "macos", arch: "arm64" };
const LINUX = { os: "linux", arch: "x64" };

describe("fixedInstallerName", () => {
  it("stable + win-x64 返回历史名 YANZHITI-Setup.exe（既有链接不能变）", () => {
    expect(fixedInstallerName("stable", WIN)).toBe("YANZHITI-Setup.exe");
  });

  it("stable + macos-arm64 返回带 suffix 的 dmg 名", () => {
    expect(fixedInstallerName("stable", MAC)).toBe("stable-macos-arm64-YANZHITI.dmg");
  });

  it("stable + linux-x64 返回带 suffix 的 Setup.tar.gz 名", () => {
    expect(fixedInstallerName("stable", LINUX)).toBe("stable-linux-x64-YANZHITI-Setup.tar.gz");
  });

  it("非 stable 通道一律返回 null（固定链接不服务 beta/canary/dev）", () => {
    for (const channel of ["beta", "canary", "dev"]) {
      expect(fixedInstallerName(channel, WIN)).toBe(null);
      expect(fixedInstallerName(channel, MAC)).toBe(null);
      expect(fixedInstallerName(channel, LINUX)).toBe(null);
    }
  });

  it("文件名与收集步骤产出的 releases/ 目标名一致", async () => {
    const { selfExtractorNames, installerExeName } = await import("./release-matrix.mjs");
    // win 的固定名来自 NSIS 安装包（installerExeName），mac/linux 来自自解压格式
    expect(fixedInstallerName("stable", WIN)).toBe(installerExeName("stable"));
    for (const platform of [MAC, LINUX]) {
      const fixed = fixedInstallerName("stable", platform);
      const dests = selfExtractorNames("stable", platform).map(([, dest]) => dest);
      expect(dests).toContain(fixed);
    }
  });
});
