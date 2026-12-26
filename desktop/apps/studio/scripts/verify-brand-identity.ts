#!/usr/bin/env bun
/**
 * 品牌身份一致性门禁 —— 让「任务栏/托盘又显示 Bun 或默认图标」在**提交前**就失败。
 *
 * 这个 bug 反复出现，除了源头产物本身没写 AUMID，还有一个隐蔽原因：
 * 身份常量散落在配置 / 主进程 / 安装器 / 构建脚本四处，改一处忘一处就漂移；
 * 而 CI 只跑 typecheck / lint / 通用测试，没有任何一条断言管这件事。
 *
 * 本门禁检查两条线：
 *   A. **静态一致性**：单一事实来源、安装期盖章、启动期/运行期调用点、
 *      构建脚本打包 helper、纠偏注释、托盘图标格式是否都还在且彼此对得上。
 *   B. **行为 smoke**：用同一份 `shortcut-aumid.ts` 现场注入一次合成 .lnk，
 *      确认字节实现没被改坏（完整回归在 src/bun/shortcut-aumid.test.ts）；
 *      另外校验 icon.ico 是合法 ICO 且含托盘需要的小尺寸。
 *
 * 用法：`bun scripts/verify-brand-identity.ts`（或 `bun run verify:identity`）
 * 任一检查失败即 exit 1。CI 的 check job 与 release-preflight 都会跑它。
 */
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { APP_AUMID, APP_BUNDLE_NAME, APP_ID } from "../src/shared/app-identity";
import { injectShortcutAumid, readShortcutAumid } from "../src/bun/shortcut-aumid";

const STUDIO = join(import.meta.dir, "..");

interface Check {
  name: string;
  ok: boolean;
  detail: string;
}
const checks: Check[] = [];

function check(name: string, ok: boolean, detail = ""): void {
  checks.push({ name, ok, detail });
  console.log(`  ${ok ? "✓" : "✗"} ${name}${!ok && detail ? ` — ${detail}` : ""}`);
}

function read(rel: string): string {
  const path = join(STUDIO, rel);
  return existsSync(path) ? readFileSync(path, "utf8") : "";
}

const config = read("electrobun.config.ts");
const identity = read("src/bun/windows-identity.ts");
const index = read("src/bun/index.ts");
const nsi = read("scripts/installer/windows.nsi");
const installer = read("scripts/build-installer.mjs");
const releaseWf = read("../../.github/workflows/release.yml");
const tray = read("src/bun/tray.ts");
const appIcon = read("src/bun/app-icon.ts");

console.log("=".repeat(72));
console.log("YANZHITI DESK 品牌身份一致性门禁");
console.log("=".repeat(72));
console.log(`  APP_ID = ${APP_ID} / AUMID = ${APP_AUMID} / 短名 = ${APP_BUNDLE_NAME}`);
console.log("-".repeat(72));

// ── A. 静态一致性 ────────────────────────────────────────────────────────
check("AUMID 与 APP_ID 同源", APP_AUMID === APP_ID, "app-identity.ts 里两个常量不一致");

check(
  "electrobun.config.ts 用 APP_ID 而不是字面量",
  /identifier:\s*APP_ID\s*,/.test(config) && !/identifier:\s*"/.test(config),
  "identifier 必须 import APP_ID；写字面量会与任务栏 AUMID 漂移",
);

check(
  "windows-identity.ts 引用单一来源并设置进程 AUMID",
  identity.includes("APP_AUMID") && identity.includes("SetCurrentProcessExplicitAppUserModelID"),
  '缺失会把窗口归到默认 exe 身份（bin/bun.exe → "Bun"）',
);

const atEnsure = index.indexOf("ensureTaskbarShortcutIdentity()");
const atWatch = index.indexOf("startTaskbarIdentityWatch()");
// 不能用 indexOf("new BrowserWindow")：文件开头注释里就写着这几个字，
// 会把「建窗位置」算到注释上，产生假阴性。只认真正的赋值构造语句。
const atWindow = index.search(/\n\s*(?:const|let|var)\s+\w+\s*=\s*new BrowserWindow\s*\(/);
check(
  "启动自愈在第一个窗口创建之前调用",
  atEnsure > 0 && atWindow > 0 && atEnsure < atWindow,
  "shell 在窗口诞生那一刻就解析任务栏分组，晚于建窗就无效",
);
check(
  "运行期定时复检已挂载",
  atWatch > 0 && atWindow > 0 && atWatch < atWindow,
  "缺了它，应用运行期间快捷方式被重建就不会自愈",
);

check(
  "NSIS 安装期盖章调用存在",
  nsi.includes("stamp-shortcuts.js") && nsi.includes("nsExec::ExecToLog"),
  "NSIS CreateShortcut 写不了 AUMID；没有安装期盖章，装完先显示 Bun",
);
check(
  "NSIS 短名与 APP_BUNDLE_NAME 一致",
  new RegExp(`!define\\s+SHORT_NAME\\s+"${APP_BUNDLE_NAME}"`).test(nsi),
  "短名漂移会让 Electrobun 更新器重建出一个没有 AUMID 的重复快捷方式",
);

check(
  "build-installer.mjs 从 app-identity.ts 取 identifier",
  installer.includes("app-identity.ts") && installer.includes("APP_ID"),
  "别再从 config 文本里抠字面量（现在那里是 import，抠不到）",
);
check(
  "build-installer.mjs 会打包安装期盖章 helper",
  installer.includes("stamp-shortcuts.ts") && installer.includes("stamp-shortcuts.js"),
  "缺了它，NSIS 里那个 nsExec 调用会找不到文件",
);
check(
  "已证伪的因果说明仍被标注（防止有人改回 VERSIONINFO 方向）",
  installer.includes("任务栏按钮的名字不在这里决定"),
  "VERSIONINFO/ProductName 不决定任务栏名字，别再把注释改回错误说法",
);
check(
  "build-installer.mjs 仍调用 verifyBrandedExes 品牌门禁",
  installer.includes("verifyBrandedExes(payload, PUBLISHER)"),
  "删掉这条 fail-closed 门禁会让漏标安装包（用户装完是 Bun）流出而不被拦下",
);
check(
  "release.yml 含显式品牌门禁步骤（verify:release-branding）",
  releaseWf.includes("verify:release-branding"),
  "删掉发布前的 exe 品牌门禁会让漏标安装包流出而不被 CI 拦下",
);
check(
  "回归测试文件存在",
  existsSync(join(STUDIO, "src/bun/shortcut-aumid.test.ts")),
  "CI 的 bun test 靠它拦住属性块写坏 / 幂等失效",
);

// ── A2. 托盘图标（Windows 必须 .ico）──────────────────────────────────────
// 2026-11-12 实测：native 用 LoadImageW 从文件造 HICON，PNG 解码不了，
// 只打两行日志就静默「Using default application icon」→ 灰白小窗口占位图。
check(
  "tray.ts 在 Windows 传 .ico（LoadImageW 不解码 PNG）",
  tray.includes("resolveAppIconPath") &&
    /process\.platform\s*!==\s*"win32"/.test(tray) &&
    /image:\s*trayImage\(\)/.test(tray),
  "Windows 托盘传 PNG 会被 native 静默降级成默认应用图标；详见 tray.ts 的 trayImage 注释",
);
check(
  "tray.ts 不 import Windows-only 的 windows-identity",
  !/from\s+"\.\/windows-identity"/.test(tray),
  "windows-identity.ts 顶层 dlopen shell32.dll，非 Windows 平台间接加载会崩",
);
check(
  "app-icon.ts 覆盖打包后的 Resources/app/icon.ico",
  appIcon.includes('join(here, "..", ICON_FILE)') &&
    /export\s*\{\s*resolveAppIconPath as resolveIconPath\s*\}/.test(identity),
  "漏掉这一级候选，打包后取不到图标；两个消费者必须共用同一个定位器",
);
check(
  "config 仍把唯一 icon.ico 打进 Resources/app",
  /"icon\.ico"\s*:\s*"icon\.ico"/.test(config),
  "托盘与窗口图标都靠这一份文件，别改成只复制到 views 或换文件名",
);

// ── B. 行为 smoke（调用生产实现 / 读真实资源，不复制一份逻辑）─────────────
const minimal = Buffer.concat([Buffer.alloc(0x4c), Buffer.alloc(4)]); // header + ChainTerminal
const injected = injectShortcutAumid(minimal, APP_AUMID);
check(
  "字节注入产物可被同一实现读回",
  injected !== null && readShortcutAumid(injected) === APP_AUMID,
  "属性块结构被改坏了",
);
check(
  "重复注入保持字节不变（幂等）",
  injected !== null && injectShortcutAumid(injected, APP_AUMID)?.equals(injected) === true,
  "每次启动都重写会让 shell 反复刷新关联，也可能写坏快捷方式",
);

const icoPath = join(STUDIO, "icon.ico");
let icoOk = false;
let icoDetail = "icon.ico 缺失或不是合法 ICO";
if (existsSync(icoPath)) {
  const ico = readFileSync(icoPath);
  const type = ico.length >= 6 ? ico.readUInt16LE(2) : -1;
  const count = ico.length >= 6 ? ico.readUInt16LE(4) : 0;
  const sizes: number[] = [];
  for (let i = 0; i < count && 6 + i * 16 + 1 < ico.length; i++) {
    sizes.push(ico[6 + i * 16] || 256);
  }
  icoOk = type === 1 && sizes.includes(16) && sizes.includes(32);
  icoDetail = `type=${type} 尺寸=[${sizes.join(",")}]`;
}
check("icon.ico 是合法 ICO 且含托盘所需 16/32 档", icoOk, icoDetail);

// ── 汇总 ─────────────────────────────────────────────────────────────────
const failed = checks.filter((c) => !c.ok);
console.log("-".repeat(72));
console.log(`  ${checks.length - failed.length}/${checks.length} 通过`);
if (failed.length > 0) {
  console.error(`  品牌身份门禁失败（${failed.length} 项）：`);
  for (const c of failed) console.error(`    ✗ ${c.name}${c.detail ? ` — ${c.detail}` : ""}`);
  process.exit(1);
}
console.log("  ✓ 全部通过");
