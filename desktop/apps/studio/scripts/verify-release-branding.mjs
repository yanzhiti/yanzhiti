#!/usr/bin/env bun
// scripts/verify-release-branding.mjs
//
// 发布前品牌门禁（独立、显式的 CI 步骤）。
// 校验已构建的安装包载荷里 bin/bun.exe / bin/launcher.exe 的版本资源
// CompanyName / FileDescription 已打上品牌（XINGZIER / YANZHITI DESK）。
//
// 这是 build-installer.mjs 内置 fail-closed 门禁的「独立显式版」：即便打包脚本被重构、
// 或某次提交误删了内置校验，这条 CI 步骤仍会拦下漏标安装包，杜绝「用户装完是 Bun」。
//
// 触发：非 Windows / 找不到已构建载荷 / 读不到版本资源 / 不匹配 → 一律 exit 1（fail-closed）。
//
// 用法：
//   bun scripts/verify-release-branding.mjs [payloadDir]
//   YANZHITI_CHANNEL=stable bun run verify:release-branding
import { existsSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { loadPublisher, verifyBrandedExes } from "./branding-gate.mjs";

const studioRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const channel = process.env.YANZHITI_CHANNEL ?? "stable";
const buildFolder = process.env.YANZHITI_BUILD_FOLDER ?? "build";
const payloadDir =
  process.argv[2] ??
  join(studioRoot, buildFolder, `${channel}-win-x64`, "payload-extract", "YANZHITI");

if (process.platform !== "win32") {
  console.error(
    "[brand-gate] 此门禁需要 Windows（powershell 读取 PE 版本资源）。非 Windows 环境无意义，直接失败。",
  );
  process.exit(1);
}
if (!existsSync(payloadDir)) {
  console.error(
    `[brand-gate] 找不到已构建的载荷目录：${payloadDir}\n` +
      `请先运行 \`bun run build:${channel}\` 并完成安装器打包步骤（build-installer.mjs）。`,
  );
  process.exit(1);
}

const publisher = loadPublisher(studioRoot);
console.log(`[brand-gate] 校验载荷：${payloadDir}`);
console.log(
  `[brand-gate] 期望 CompanyName=${publisher.REGISTERED_PUBLISHER} / FileDescription=${publisher.PRODUCT_DISPLAY_NAME}`,
);
try {
  verifyBrandedExes(payloadDir, publisher);
  console.log("[brand-gate] ✓ .exe 品牌校验全部通过 —— 安装包不会显示 Bun");
} catch (e) {
  console.error(`[brand-gate] ✗ ${e.message}`);
  process.exit(1);
}
