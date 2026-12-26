// scripts/branding-gate.mjs
//
// 发布打包品牌门禁的共享实现，被两处共用、单一来源：
//   1. build-installer.mjs         —— 打包流程内置 fail-closed 门禁
//   2. verify-release-branding.mjs  —— 独立、显式的 CI 发布前门禁步骤
// 避免「两份逻辑」漂移导致漏标安装包漏网（这正是「反复显示 Bun」的结构性根因之一）。
//
// 为什么用 powershell 读 PE 版本资源，而不是手写 PE 解析器：
//   Windows 构建机必有 powershell，且对 launcher.exe（窗口拥有者，决定任务栏名）读取可靠；
//   手写解析器在 Zig 编译的 bun.exe 上导航资源树会出错，不可靠（已实测证伪）。

import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const studioRoot = join(dirname(fileURLToPath(import.meta.url)), "..");

/**
 * 从 src/shared/publisher.ts 提取发布者常量（单一来源，杜绝漂移）。
 * .mjs 用 node 运行不能直接 import .ts，用 readFileSync + 正则提取。
 * @param {string} [studioDir]
 * @returns {{ REGISTERED_PUBLISHER: string, PRODUCT_DISPLAY_NAME: string, LEGAL_COPYRIGHT: string }}
 */
export function loadPublisher(studioDir = studioRoot) {
  const src = readFileSync(join(studioDir, "src", "shared", "publisher.ts"), "utf8");
  const extract = (name) => {
    // 支持双引号字符串字面量：export const X = "..."
    let m = src.match(new RegExp(`export\\s+const\\s+${name}\\s*=\\s*"([^"]+)"`));
    if (m) return m[1];
    // 支持模板字符串：export const X = `...${OTHER}...`（OTHER 须为同文件 const）
    m = src.match(new RegExp(`export\\s+const\\s+${name}\\s*=\\s*\`([^\`]+)\``));
    if (m) return m[1].replace(/\$\{(\w+)\}/g, (_, k) => extract(k));
    throw new Error(`publisher.ts 缺少常量 ${name}`);
  };
  return {
    REGISTERED_PUBLISHER: extract("REGISTERED_PUBLISHER"),
    PRODUCT_DISPLAY_NAME: extract("PRODUCT_DISPLAY_NAME"),
    LEGAL_COPYRIGHT: extract("LEGAL_COPYRIGHT"),
  };
}

/**
 * 确认打标后的 bin/bun.exe / bin/launcher.exe 真的写进了品牌版本资源。
 * fail-closed：找不到 exe / 读不到版本 / 不匹配 / powershell 不可用 一律抛错。
 * @param {string} payloadDir 解包后的载荷根目录（其下有 bin/bun.exe、bin/launcher.exe）
 * @param {{ REGISTERED_PUBLISHER: string, PRODUCT_DISPLAY_NAME: string }} publisher
 */
export function verifyBrandedExes(payloadDir, publisher) {
  const targets = ["bun.exe", "launcher.exe"]
    .map((n) => join(payloadDir, "bin", n))
    .filter(existsSync);
  if (targets.length === 0) {
    throw new Error(
      `载荷目录未找到 bin/bun.exe 或 bin/launcher.exe（${payloadDir}），无法校验品牌，中止。`,
    );
  }
  // 探测可用的 powershell（Windows PowerShell 5 / pwsh 7）
  let pwsh = null;
  for (const c of [
    "powershell.exe",
    join(process.env.ProgramFiles || "", "PowerShell", "7", "pwsh.exe"),
  ]) {
    try {
      const r = spawnSync(c, ["-NoProfile", "-NonInteractive", "-Command", "exit 0"], {
        timeout: 10000,
      });
      if (r.status === 0) {
        pwsh = c;
        break;
      }
    } catch {}
  }
  if (!pwsh) {
    throw new Error(
      "找不到 powershell，无法校验 exe 品牌资源，中止打包（防止漏标安装包让用户在任务管理器看到 Bun）。",
    );
  }
  for (const p of targets) {
    const script = `(Get-Item '${p.replace(/'/g, "''")}').VersionInfo | ForEach-Object { $_.CompanyName + '|' + $_.FileDescription }`;
    const r = spawnSync(pwsh, ["-NoProfile", "-NonInteractive", "-Command", script], {
      encoding: "utf8",
      timeout: 20000,
    });
    if (r.status !== 0) {
      throw new Error(`读取 ${p} 版本资源失败（powershell 退出 ${r.status}），中止打包。`);
    }
    const out = (r.stdout || "").trim();
    const [company, desc] = out.split("|");
    if (company !== publisher.REGISTERED_PUBLISHER) {
      throw new Error(
        `品牌校验失败：${p} 的 CompanyName="${company}" ≠ 期望 "${publisher.REGISTERED_PUBLISHER}"。` +
          `rcedit 打标未生效，中止打包（否则用户会在任务管理器/防火墙看到 Bun）。`,
      );
    }
    if (desc !== publisher.PRODUCT_DISPLAY_NAME) {
      throw new Error(
        `品牌校验失败：${p} 的 FileDescription="${desc}" ≠ 期望 "${publisher.PRODUCT_DISPLAY_NAME}"。` +
          `rcedit 打标未生效，中止打包（否则用户会在任务管理器/防火墙看到 Bun）。`,
      );
    }
    console.log(
      `[brand-gate] ✓ 品牌校验通过 ${p.split(/[\\/]/).pop()} (CompanyName=${company}, FileDescription=${desc})`,
    );
  }
}
