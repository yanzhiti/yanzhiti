#!/usr/bin/env node
// defender-fp-submit.mjs — Windows Defender 误报申诉一键准备脚本
//
// 每次发版后运行：自动计算新版本 exe 的 SHA256 哈希 → 生成英文申诉报告 →
// 复制到剪贴板 → 打开 Microsoft 提交页面。用户只需登录 + 粘贴 + 上传文件。
//
// 用法：
//   node scripts/defender-fp-submit.mjs              # 自动读 package.json 版本号
//   node scripts/defender-fp-submit.mjs 0.1.9        # 指定版本号
//   node scripts/defender-fp-submit.mjs --no-open    # 不自动打开浏览器
//
// 背景：YANZHITI 未签名 exe 被 Defender ML 引擎（Wacatac.B!ml）误报为木马并隔离。
// 申诉入口：https://www.microsoft.com/en-us/wdsi/filesubmission
// 处理时间：1-3 个工作日。每个新版本需重新提交（文件哈希变化）。

import { execSync } from "node:child_process";
import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

const ROOT = join(import.meta.dirname, "..");
const RELEASES_DIR = join(ROOT, "releases");
const APP_ID = "com.xze.yanzhitidesk";
const GITEE_DL = "https://gitee.com/minglinli/yanzhiti/releases/download";
const SUBMIT_URL = "https://www.microsoft.com/en-us/wdsi/filesubmission";
const PUBLISHER = "Shenzhen Xingzier Technology Co., Ltd.";

// ---------- 参数 ----------
const args = process.argv.slice(2);
const noOpen = args.includes("--no-open");
const versionArg = args.find((a) => !a.startsWith("--"));

// ---------- 版本号 ----------
let version = versionArg;
if (!version) {
  try {
    const pkg = JSON.parse(readFileSync(join(ROOT, "package.json"), "utf8"));
    version = pkg.version;
  } catch {
    console.error("❌ 无法读取版本号，请显式传入：node scripts/defender-fp-submit.mjs 0.1.9");
    process.exit(1);
  }
}

console.log(`\n🛡️  Windows Defender 误报申诉准备 — v${version}\n`);

// ---------- 哈希计算 ----------
function sha256(filePath) {
  const out = execSync(`certutil -hashfile "${filePath}" SHA256`, { encoding: "utf8" });
  const lines = out
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  // certutil 输出格式：第 1 行标题，第 2 行哈希，第 3 行成功消息
  const hash = lines.find((l) => /^[0-9a-f]{64}$/i.test(l));
  if (!hash) throw new Error(`无法从 certutil 输出中提取哈希: ${filePath}`);
  return hash.toLowerCase();
}

// ---------- 收集文件 ----------
const installerExe = join(RELEASES_DIR, "YANZHITI-Setup.exe");
const localAppData =
  process.env.LOCALAPPDATA || join(process.env.USERPROFILE || "", "AppData", "Local");
const installedLauncher = join(localAppData, APP_ID, "stable", "app", "bin", "launcher.exe");

const files = [];
if (existsSync(installerExe)) {
  files.push({
    path: installerExe,
    label: "安装包 YANZHITI-Setup.exe",
    size: statSync(installerExe).size,
  });
} else {
  console.warn(`⚠️  安装包不存在: ${installerExe}`);
}
if (existsSync(installedLauncher)) {
  files.push({
    path: installedLauncher,
    label: "launcher.exe（被隔离的主程序）",
    size: statSync(installedLauncher).size,
  });
} else {
  console.warn(`⚠️  已安装的 launcher.exe 不存在: ${installedLauncher}`);
  console.warn(`   （如果应用未安装在本机，可从安装包解压获取）`);
}

if (files.length === 0) {
  console.error("❌ 没有找到任何可提交的文件");
  process.exit(1);
}

console.log("📄 文件清单与哈希：\n");
for (const f of files) {
  f.sha256 = sha256(f.path);
  const sizeMB = (f.size / 1024 / 1024).toFixed(1);
  console.log(`   ${f.label}`);
  console.log(`   路径: ${f.path}`);
  console.log(`   大小: ${sizeMB} MB`);
  console.log(`   SHA256: ${f.sha256}\n`);
}

// ---------- 生成申诉报告 ----------
const launcherHash = files.find((f) => f.label.includes("launcher"))?.sha256 || files[0].sha256;
const installerHash = files.find((f) => f.label.includes("安装包"))?.sha256 || "";

const report = `False positive report for our desktop application "YANZHITI" by ${PUBLISHER}

File: launcher.exe, the main launcher of our Electrobun-based desktop app (v${version}).
SHA256 (launcher.exe): ${launcherHash}
SHA256 (installer): ${installerHash}
Download: ${GITEE_DL}/v${version}/YANZHITI-Setup.exe

Why this is a false positive:
1. launcher.exe is the legitimate entry point of our application. It starts the UI process - no malicious behavior.
2. The app is unsigned (no code signing certificate yet), which likely triggers heuristic ML detection (Wacatac.B!ml).
3. The app has an auto-update feature that downloads updates from our Gitee release page - this normal behavior may trigger ML-based detection.

Business impact: Windows Defender quarantines launcher.exe immediately after installation or auto-update, blocking all users. Please review and whitelist this file.`;

// ---------- 复制到剪贴板（经临时文件中转，避免命令行多行转义问题） ----------
import { writeFileSync, unlinkSync } from "node:fs";
import { tmpdir } from "node:os";
const tmpReport = join(tmpdir(), `defender-fp-report-${version}.txt`);
try {
  writeFileSync(tmpReport, report, "utf8");
  execSync(`powershell -NoProfile -Command "Get-Content -Raw '${tmpReport}' | Set-Clipboard"`, {
    stdio: "ignore",
  });
  unlinkSync(tmpReport);
  console.log("📋 申诉报告已复制到剪贴板（Ctrl+V 即可粘贴）\n");
} catch {
  console.log("⚠️  剪贴板复制失败，报告已存到临时文件：");
  console.log(`   ${tmpReport}\n`);
}

// ---------- 打开提交页面 ----------
if (!noOpen) {
  try {
    execSync(`start ${SUBMIT_URL}`, { stdio: "ignore" });
    console.log("🌐 Microsoft 提交页面已在浏览器中打开\n");
  } catch {
    console.log(`⚠️  无法自动打开浏览器，请手动访问: ${SUBMIT_URL}\n`);
  }
}

// ---------- 操作指引 ----------
console.log("══════════════════════════════════════════════════");
console.log("  提交步骤（约 2 分钟）：");
console.log("══════════════════════════════════════════════════");
console.log(`
  1. 用 Microsoft 账户登录（Outlook/Hotmail/Live）
  2. 选择身份: "Software developer"
  3. 上传文件（选小的那个 launcher.exe，<1MB）:
     ${installedLauncher}
  4. 填写软件信息:
     Software name: YANZHITI
     Publisher: ${PUBLISHER}
     Version: ${version}
  5. 在说明框中 Ctrl+V 粘贴申诉报告（已复制到剪贴板）
  6. 提交，等待 1-3 个工作日审核
`);
console.log("💡 提示：安装包（~98MB）超上传限制，报告中已附下载链接");
console.log(`🔗 提交页面: ${SUBMIT_URL}\n`);
