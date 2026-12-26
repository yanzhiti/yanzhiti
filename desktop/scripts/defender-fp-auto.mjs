#!/usr/bin/env node
// defender-fp-auto.mjs — Playwright 自动化 Windows Defender 误报申诉提交
//
// 流程：打开页面 → 关闭弹窗 → 选 Software developer → Continue →
// 等待登录 → 填写表单 → 上传 launcher.exe → 提交。
//
// 用法：
//   node scripts/defender-fp-auto.mjs              # 自动读 package.json 版本号
//   node scripts/defender-fp-auto.mjs 0.1.9        # 指定版本号

import { chromium } from "playwright";
import { existsSync, readFileSync, mkdtempSync } from "node:fs";
import { execSync } from "node:child_process";
import { join } from "node:path";
import { tmpdir } from "node:os";

const ROOT = import.meta.dirname ? join(import.meta.dirname, "..") : process.cwd();
const APP_ID = "com.xze.yanzhitidesk";
const GITEE_DL = "https://gitee.com/minglinli/yanzhiti/releases/download";
const SUBMIT_URL = "https://www.microsoft.com/en-us/wdsi/filesubmission";
const PUBLISHER = "Shenzhen Xingzier Technology Co., Ltd.";
const DETECTION_NAME = "Wacatac.B!ml";

// ---------- 参数 ----------
const args = process.argv.slice(2);
const versionArg = args.find((a) => !a.startsWith("--"));
let version = versionArg;
if (!version) {
  const pkg = JSON.parse(readFileSync(join(ROOT, "package.json"), "utf8"));
  version = pkg.version;
}

// ---------- 文件路径 ----------
const localAppData =
  process.env.LOCALAPPDATA || join(process.env.USERPROFILE || "", "AppData", "Local");
const launcherPath = join(localAppData, APP_ID, "stable", "app", "bin", "launcher.exe");
if (!existsSync(launcherPath)) {
  console.error(`❌ launcher.exe 不存在: ${launcherPath}`);
  process.exit(1);
}

// ---------- 哈希 ----------
function sha256(filePath) {
  const out = execSync(`certutil -hashfile "${filePath}" SHA256`, { encoding: "utf8" });
  const hash = out
    .split("\n")
    .map((l) => l.trim())
    .find((l) => /^[0-9a-f]{64}$/i.test(l));
  return hash ? hash.toLowerCase() : "unknown";
}
const launcherHash = sha256(launcherPath);

// ---------- 申诉说明（≤1900 字符） ----------
const report = `False positive report for "YANZHITI" desktop app by ${PUBLISHER}, v${version}.

File: launcher.exe (${launcherPath})
SHA256: ${launcherHash}
Download: ${GITEE_DL}/v${version}/YANZHITI-Setup.exe

This is a false positive:
1. launcher.exe is the legitimate entry point of our Electrobun-based desktop app. It starts the UI process - no malicious behavior.
2. The app is unsigned (no code signing certificate yet), which likely triggers heuristic ML detection (Wacatac.B!ml).
3. The app has an auto-update feature that downloads updates from our Gitee release page - this normal behavior may trigger ML-based detection.

Business impact: Windows Defender quarantines launcher.exe immediately after installation or auto-update, blocking all users. Please review and whitelist this file.`;

console.log(`\n🛡️  Defender 误报申诉自动提交 — v${version}`);
console.log(`   launcher.exe SHA256: ${launcherHash}`);
console.log(`   报告长度: ${report.length} 字符 (限制 1900)\n`);

// ---------- Playwright ----------
const userDataDir = mkdtempSync(join(tmpdir(), "pw-edge-fp-"));
const browser = await chromium.launchPersistentContext(userDataDir, {
  channel: "msedge",
  headless: false,
  viewport: { width: 1280, height: 900 },
});
const page = browser.pages()[0] || (await browser.newPage());

try {
  // ===== Step 1: 打开页面 =====
  console.log("🌐 打开提交页面...");
  await page.goto(SUBMIT_URL, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(2000);

  // ===== Step 2: 关闭弹窗 =====
  try {
    const accept = page.getByRole("button", { name: "Accept" }).first();
    if (await accept.isVisible({ timeout: 3000 })) {
      await accept.click();
      console.log("✅ 关闭 cookie 弹窗");
    }
  } catch {}
  await page.waitForTimeout(500);
  try {
    const noThanks = page.getByRole("button", { name: "No, thanks" }).first();
    if (await noThanks.isVisible({ timeout: 2000 })) {
      await noThanks.click();
      console.log("✅ 关闭通知弹窗");
    }
  } catch {}
  await page.waitForTimeout(1000);

  // ===== Step 3: 选择 Software developer =====
  console.log("📝 选择身份: Software developer...");
  const devCard = page.getByRole("button", { name: /Software providers wanting to validate/i });
  await devCard.click({ timeout: 5000 });
  console.log("✅ 已选择 Software developer");

  await page.waitForTimeout(500);
  const continueBtn1 = page.locator("#btnTypeSelectedContinue");
  await continueBtn1.click({ timeout: 5000 });
  console.log("✅ 已点击 Continue");

  // ===== Step 4: 等待登录 =====
  await page.waitForTimeout(3000);
  if (page.url().includes("login") || page.url().includes("microsoftonline")) {
    console.log("\n⚠️  需要登录 Microsoft 账号");
    console.log("   请在弹出的浏览器窗口中完成登录");
    console.log("   登录后脚本自动继续...\n");
    for (let i = 0; i < 60; i++) {
      await page.waitForTimeout(5000);
      if (page.url().includes("wdsi/filesubmission")) {
        console.log("✅ 登录完成");
        break;
      }
      if (i % 6 === 0) console.log(`   等待登录... (${i * 5}s)`);
    }
  }
  await page.waitForTimeout(3000);

  // 确保在表单页面
  if (!page.url().includes("wdsi/filesubmission")) {
    await page.goto(SUBMIT_URL, { waitUntil: "domcontentloaded", timeout: 30000 });
    await page.waitForTimeout(3000);
  }

  // ===== Step 5: 填写表单 =====
  console.log("\n📝 填写表单...");

  // 5a: Company Name
  try {
    const companyField = page.getByLabel(/Company Name/i).first();
    await companyField.fill(PUBLISHER, { timeout: 5000 });
    console.log("✅ Company Name 已填写");
  } catch (e) {
    console.log("⚠️ Company Name 填写失败:", e.message.slice(0, 100));
  }

  // 5b: What do you believe this file is? → "Incorrectly detected as malware/malicious"
  try {
    const falsePositiveOption = page.getByText("Incorrectly detected as malware/malicious").first();
    await falsePositiveOption.click({ timeout: 5000 });
    console.log("✅ 已选择 'Incorrectly detected as malware/malicious'");
  } catch (e) {
    console.log("⚠️ 误报选项点击失败:", e.message.slice(0, 100));
  }
  await page.waitForTimeout(500);

  // 5c: Detection name
  try {
    const detectionField = page.getByLabel(/Detection name/i).first();
    await detectionField.fill(DETECTION_NAME, { timeout: 5000 });
    console.log(`✅ Detection name 已填写: ${DETECTION_NAME}`);
  } catch (e) {
    console.log("⚠️ Detection name 填写失败:", e.message.slice(0, 100));
  }

  // 5d: Additional information
  try {
    const commentsField = page.locator("#textareaAddComments");
    await commentsField.fill(report, { timeout: 5000 });
    console.log("✅ Additional information 已填写");
  } catch (e) {
    console.log("⚠️ Additional information 填写失败:", e.message.slice(0, 100));
  }

  // 5e: Select the file（文件上传）
  console.log("📤 上传 launcher.exe...");
  try {
    // 尝试方式1: 直接找 input[type=file]
    const fileInput = page.locator('input[type="file"]').first();
    if (await fileInput.count()) {
      await fileInput.setInputFiles(launcherPath, { timeout: 10000 });
      console.log("✅ 文件已上传（直接 input）");
    } else {
      throw new Error("no file input");
    }
  } catch {
    // 尝试方式2: 点击 Select 按钮触发 filechooser
    try {
      const [fileChooser] = await Promise.all([
        page.waitForEvent("filechooser", { timeout: 10000 }),
        // 文件上传区域的 Select 按钮（在 "Select the file" 附近）
        page.locator('button:has-text("Select")').last().click(),
      ]);
      await fileChooser.setFiles(launcherPath);
      console.log("✅ 文件已上传（filechooser）");
    } catch (e2) {
      console.log("⚠️ 文件上传失败:", e2.message.slice(0, 100));
      await page.screenshot({ path: join(ROOT, "tmp-fp-upload-fail.png") });
    }
  }

  // 等待上传完成
  await page.waitForTimeout(5000);

  // ===== Step 6: 截图预览 =====
  await page.screenshot({ path: join(ROOT, "tmp-fp-before-submit.png"), fullPage: true });
  console.log("\n📸 表单截图: tmp-fp-before-submit.png");

  // ===== Step 7: 点击 Continue/Submit =====
  console.log("⏳ 5 秒后点击提交...");
  await page.waitForTimeout(5000);

  // 找最后一个可见的 Continue 或 Submit 按钮
  const submitBtn = page
    .locator(
      'button[type="submit"]:visible:has-text("Continue"), button[type="submit"]:visible:has-text("Submit")',
    )
    .last();
  try {
    await submitBtn.click({ timeout: 5000 });
    console.log("✅ 已点击提交按钮");
  } catch (e) {
    console.log("⚠️ 提交按钮点击失败:", e.message.slice(0, 100));
    await page.screenshot({ path: join(ROOT, "tmp-fp-submit-fail.png") });
  }

  // ===== Step 8: 等待结果 =====
  await page.waitForTimeout(8000);
  await page.screenshot({ path: join(ROOT, "tmp-fp-after-submit.png"), fullPage: true });
  const bodyText = await page.locator("body").innerText();

  if (/thank you|submitted|received|confirmation|successfully|tracking/i.test(bodyText)) {
    console.log("\n🎉 提交成功！");
  } else {
    console.log("\n⚠️  无法确认提交状态，请查看: tmp-fp-after-submit.png");
  }

  console.log("\n浏览器保持打开 120 秒供检查...");
  await page.waitForTimeout(120000);
} catch (e) {
  console.error(`\n❌ 自动化失败: ${e.message}`);
  await page.screenshot({ path: join(ROOT, "tmp-fp-error.png") }).catch(() => {});
  console.log("截图: tmp-fp-error.png — 浏览器保持打开，可手动完成");
  await page.waitForTimeout(180000);
} finally {
  await browser.close().catch(() => {});
}
