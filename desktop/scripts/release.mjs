#!/usr/bin/env node
// release.mjs — YANZHITI DESK 单机发布脚本（构建当前平台 → 收集产物 → 推 Gitee + GitCode 过渡）
//
// ⚠️ 铁律：源码不开源。源码只允许推内部 origin（GitLab xze-ser:8080）；
// Gitee（minglinli/yanzhiti，公开仓库）是发布产物唯一真源（自动更新 + 人工下载）：
//   - 更新器两件套（update.json + tar.zst）挂在**固定 tag `stable` 的 Release 附件**上，
//     每次发布删旧同名附件 → 传新附件。不走 raw 直链 —— Gitee raw 对大文件
//     （实测 >50MB）强制登录，匿名 403；Release 附件匿名可下
//     （releases/download/{tag}/{file}，302 到签名 CDN 地址），且与客户端
//     Updater 的 baseUrl（electrobun.config.ts，编译期打进安装包）同源。
//   - 安装包（exe / zip / dmg / tar.gz）挂在版本 Release（tag v{version}）附件上。
// GitCode（liminglin/YANZHITIDESK，公开仓库）在过渡期同步更新器两件套（update.json +
// tar.zst，走 git 通道写 releases/）——已发布的 ≤0.1.4 客户端把 GitCode raw 当更新
// 真源（baseUrl 编译期打进安装包），0.1.5+（baseUrl 已切 Gitee）铺开之前，老用户
// 只有从 GitCode 才能看见新版本。全量迁移完成后可删除 GitCode 过渡步骤。
// 严禁向两个公开仓库提交任何源码文件。
// 自动化从版本号升级到远程验证的完整发布流程。Electrobun 只为宿主平台打包，
// 所以一个平台一台构建机：多平台矩阵由 CI（.github/workflows/release.yml）跑，
// 各平台产出的更新器产物（{channel}-{os}-{arch}-*.tar.zst / update.json）汇聚进
// releases/ 后由 CI 推送；本脚本是"手动 / 单平台补发"的同构入口。
//
// 用法：
//   node scripts/release.mjs 0.0.15                    # 发布 stable v0.0.15（当前平台）
//   node scripts/release.mjs 0.0.16 --channel canary   # 发布 canary 通道
//   node scripts/release.mjs 0.0.15 --dry-run          # 干跑（不执行 git push）
//   node scripts/release.mjs 0.0.15 --skip-build       # 跳过构建（仅复制+提交+推送）
//
// 前置条件：
//   - bun 在 PATH 中可用
//   - Windows 发布 additionally 需要：NSIS (makensis) + python + zstandard
//     （macOS / Linux 发布只有 tar.zst 载荷，无 NSIS 安装包步骤）
//   - GITEE_TOKEN（Gitee 私人令牌：创建 Release / 挂附件，API 通道）
//   - GITCODE_TOKEN（过渡期同步 update.json/tar.zst 给旧客户端用，可暂缺）

import { execSync, spawnSync } from "node:child_process";
import {
  existsSync,
  readFileSync,
  writeFileSync,
  copyFileSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  rmSync,
  statSync,
  chmodSync,
} from "node:fs";
import { join, dirname, basename } from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import {
  CHANNELS,
  PUBLISHABLE_CHANNELS,
  assertChannel,
  hostPlatform,
  updaterJsonName,
  payloadName,
  installerExeName,
  selfExtractorNames,
  fixedInstallerName,
  buildDirSuffix,
} from "./lib/release-matrix.mjs";
import { archiveUnreleased } from "./lib/changelog-archive.mjs";

const __filename = fileURLToPath(import.meta.url);
const SCRIPTS_DIR = dirname(__filename);
const MONO_ROOT = join(SCRIPTS_DIR, "..");
const STUDIO_DIR = join(MONO_ROOT, "apps", "studio");
const RELEASES_DIR = join(MONO_ROOT, "releases");

// ---------- 参数解析 ----------
const args = process.argv.slice(2);
const version = args.find((a) => !a.startsWith("--"));
const channelArg = args.find((a) => a.startsWith("--channel="))?.slice("--channel=".length);
const dryRun = args.includes("--dry-run");
const skipBuild = args.includes("--skip-build");
const force = args.includes("--force");
const verbose = args.includes("--verbose");

const CHANNEL = assertChannel(channelArg ?? "stable");
// dev 通道只在本地构建验证（release-matrix 的 PUBLISHABLE_CHANNELS），
// 误跑会把它推上 Gitee 公开仓库 —— 在入口直接拦下。
if (!PUBLISHABLE_CHANNELS.includes(CHANNEL)) {
  console.error(
    `通道 "${CHANNEL}" 不对外发布（可发布通道：${PUBLISHABLE_CHANNELS.join(" / ")}）。` +
      `dev 构建请用 bun run build:dev 本地验证。`,
  );
  process.exit(1);
}
// 跟随构建机平台（Electrobun 只为宿主平台打包），矩阵与命名来自 release-matrix。
const PLATFORM = hostPlatform();
const SUFFIX = buildDirSuffix(CHANNEL, PLATFORM);
const IS_WIN = process.platform === "win32";
// 发布产物唯一真源（自动更新 + 人工下载），与 src/shared/release.ts 的 RELEASE_REPO 同源
const GITEE_OWNER = "minglinli";
const GITEE_REPO = "yanzhiti";
const GITEE_API = `https://gitee.com/api/v5/repos/${GITEE_OWNER}/${GITEE_REPO}`;
const GITEE_DL_BASE = `https://gitee.com/${GITEE_OWNER}/${GITEE_REPO}/releases/download`;
// 更新器产物流所在的固定 Release tag（与 src/shared/release.ts 的 UPDATER_RELEASE_TAG
// 同源）：Updater 的 baseUrl（electrobun.config.ts）就指向这个 Release 的附件目录。
const GITEE_UPDATER_TAG = "stable";
const GITEE_UPDATER_BASE = `${GITEE_DL_BASE}/${GITEE_UPDATER_TAG}`;
// 过渡期旧客户端（≤0.1.4，baseUrl 指向 GitCode）的更新真源；全量迁移后删除
const GITCODE_OWNER = "liminglin";
const GITCODE_REPO = "YANZHITIDESK";
const GITCODE_RAW_BASE = `https://gitcode.com/api/v5/repos/${GITCODE_OWNER}/${GITCODE_REPO}/raw/releases`;

// 预发布通道允许 x.y.z-canary.N / x.y.z-rc.1 这类后缀；stable 收纯语义化版本，
// 末段允许补一个 build 号（x.y.z.w，Windows FileVersion 四段式，如 0.1.9.1）——
// 全链路（stamp-brand 补段 / 客户端逐段比较 / NSIS 版本戳 / update.json 透传）均按
// 数字逐段处理，四段与三段等价兼容。
const versionRe =
  CHANNEL === "stable" ? /^\d+\.\d+\.\d+(\.\d+)?$/ : /^\d+\.\d+\.\d+(\.\d+)?(-[a-z]+(\.\d+)?)?$/i;

if (!version || !versionRe.test(version)) {
  console.error(
    `用法: node scripts/release.mjs <version> [--channel=${CHANNELS.join("|")}] [--dry-run] [--skip-build] [--force] [--verbose]`,
  );
  console.error(
    `  version: 语义化版本号${CHANNEL === "stable" ? "，如 0.0.15" : "（预发布通道允许 -canary.N 等后缀），如 0.0.16-canary.1"}`,
  );
  process.exit(1);
}

function log(tag, msg) {
  console.log(`[${tag}] ${msg}`);
}

function run(cmd, opts = {}) {
  // quiet：命令里可能嵌 token（Gitee push URL），既不回显也不透传 stdio；
  // 失败时把捕获的输出抛给调用方（由调用方脱敏后上报）。
  if (verbose && !opts.quiet) log("cmd", cmd);
  const r = spawnSync(cmd, [], { shell: true, stdio: opts.quiet ? "pipe" : "inherit", ...opts });
  if (r.status !== 0 && !opts.allowFail) {
    if (opts.quiet) {
      const out =
        `${(r.stdout ?? "").toString().trim()}\n${(r.stderr ?? "").toString().trim()}`.trim();
      throw new Error(`命令失败 (exit ${r.status}): ${out || "(无输出)"}`);
    }
    throw new Error(`命令失败 (exit ${r.status}): ${cmd}`);
  }
  return r;
}

function runCapture(cmd, cwd) {
  return execSync(cmd, { encoding: "utf8", ...(cwd ? { cwd } : {}) }).trim();
}

// Windows 上 git pack 文件带只读属性，node 的 rmSync 对它们报 EPERM
// （2026-10-27 发 0.1.3 时 uploadViaGit 的临时克隆目录清理被它坑死）。
// 先递归 chmod 清只读再删即可；清理是收尾动作，失败绝不影响发布结果。
function rmRfBestEffort(dir) {
  if (!existsSync(dir)) return;
  try {
    const clearReadOnly = (d) => {
      for (const entry of readdirSync(d, { withFileTypes: true })) {
        const p = join(d, entry.name);
        if (entry.isDirectory()) clearReadOnly(p);
        else chmodSync(p, 0o666);
      }
    };
    clearReadOnly(dir);
  } catch {
    // 清属性失败不致命，rmSync 可能照样成功
  }
  try {
    rmSync(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 });
  } catch (e) {
    log("warn", `临时目录清理失败（不影响发布结果，可手动删除）: ${dir} — ${e.code ?? e.message}`);
  }
}

// ---------- Step 0: 远端版本预检 ----------
// 客户端的降级保护（src/bun/updates.ts）只在 本地版本 < 远端版本 时才会行动：
// 目标版本 <= 远端已发布版本时，发布出去也不会有任何客户端更新（v0.1.1 < 已装
// 0.1.2 正是这样静默失效的）。平台首发时远端 404，直接放行。同版本重发产物
// （比如 update.json 内容修正）用 --force。
function compareVersionCore(a, b) {
  const pa = a.split(".").map((n) => parseInt(n, 10) || 0);
  const pb = b.split(".").map((n) => parseInt(n, 10) || 0);
  // 比到最长段数：与客户端降级保护（src/bun/updates.ts compareVersions）同逻辑，
  // 否则 x.y.z.w 四段号与 x.y.z 三段号会被误判为同版本，预检拦不住真降级。
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    if ((pa[i] ?? 0) !== (pb[i] ?? 0)) return (pa[i] ?? 0) < (pb[i] ?? 0) ? -1 : 1;
  }
  return 0;
}

async function fetchRemoteVersion(url) {
  // 不用 AbortSignal.timeout：它的定时器在进程提前退出（比如本预检抛错）时
  // 仍挂 15s，触发 libuv 断言崩溃（src\win\async.c），exit code 被 0xC0000409
  // 掩盖。手动 controller + finally clearTimeout 才能干净退出。
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), 15000);
  try {
    // Gitee Release 附件与 GitCode raw 对公开仓库均匿名可读，均 302 fetch 默认跟随
    const res = await fetch(`${url}?preflight=${Date.now()}`, { signal: ac.signal });
    if (res.ok) return (await res.json()).version ?? null;
  } catch {
    log("warn", `远端 manifest 预检失败（网络？），继续发布: ${url}`);
  } finally {
    clearTimeout(timer);
  }
  return null;
}

async function stepPreflightRemoteVersion() {
  // 预检双端：Gitee（固定 stable Release 附件）是新真源，GitCode 是旧客户端
  // （≤0.1.4）的更新真源；任一端已有不低于目标版本者都视为降级（--force 覆盖）。
  const jsonName = updaterJsonName(CHANNEL, PLATFORM);
  const versions = [
    await fetchRemoteVersion(`${GITEE_UPDATER_BASE}/${jsonName}`),
    await fetchRemoteVersion(`${GITCODE_RAW_BASE}/${jsonName}`),
  ].filter(Boolean);
  const remote = versions.length > 0 ? versions.sort(compareVersionCore).at(-1) : null;
  if (!remote) {
    log("ok", `远端尚无 ${jsonName}，本平台首发`);
    return;
  }
  if (compareVersionCore(version, remote) <= 0 && !force) {
    throw new Error(
      `目标版本 ${version} 不高于远端已发布版本 ${remote}（${jsonName}）。` +
        `客户端降级保护会静默跳过这种"更新"。确要覆盖同版本产物请加 --force。`,
    );
  }
  log("ok", `远端版本预检通过: ${remote} → ${version}`);
}

// ---------- Step 1: 更新版本号 ----------
function stepBumpVersion() {
  log("step", `① 更新版本号 → ${version}`);

  // 根 package.json 是 electrobun.config.ts（app.version → 更新器 manifest）的版本源；
  // studio package.json 是 build-installer.mjs 打 NSIS exe 版本戳的版本源
  // （build-installer.mjs 优先读 studio，fallback 才是根）。两处必须一起 bump，
  // 否则 update.json 报 0.1.3 而 exe 文件属性还停留在旧版。
  const pkgPaths = [join(MONO_ROOT, "package.json"), join(STUDIO_DIR, "package.json")];
  for (const pkgPath of pkgPaths) {
    const pkg = JSON.parse(readFileSync(pkgPath, "utf8"));
    const oldVersion = pkg.version;

    if (oldVersion === version) {
      log("skip", `${basename(pkgPath)} 版本号已是 ${version}，跳过`);
      continue;
    }

    pkg.version = version;
    writeFileSync(pkgPath, JSON.stringify(pkg, null, 2) + "\n", "utf8");
    log("ok", `${basename(dirname(pkgPath))}/${basename(pkgPath)}: ${oldVersion} → ${version}`);
  }
}

// ---------- Step 1.5: 归档 CHANGELOG ----------
/**
 * 把 CHANGELOG 顶部的 `[Unreleased]` 归档成 `[版本] - 日期`。
 *
 * 客户端「更新完点开看改了什么」读的是安装包里与当前版本号**完全匹配**的段落
 * （apps/studio/src/bun/changelog.ts）。归档漏了不会报错，只会让所有用户更新完
 * 看到一个空弹窗 —— 正是这个功能要解决的问题本身，所以放在构建之前自动做。
 * 内容为空只告警不阻断：允许发一个「纯修复构建」的版本，但要让人看见。
 */
function stepArchiveChangelog() {
  log("step", `①·5 归档 CHANGELOG [Unreleased] → [${version}]`);
  const changelogPath = join(MONO_ROOT, "CHANGELOG.md");
  const before = readFileSync(changelogPath, "utf8");
  const date = new Date().toISOString().slice(0, 10);
  const result = archiveUnreleased(before, { version, date });

  if (!result.archived) {
    if (result.reason === "already-archived") {
      log("skip", `CHANGELOG 里已有 [${version}] 段落，跳过归档`);
    } else if (result.reason === "no-unreleased") {
      log("warn", 'CHANGELOG 没有 [Unreleased] 段落：本次发布没有更新说明，用户更新后弹窗会显示「该版本未提供更新说明」');
    } else {
      log("warn", 'CHANGELOG 的 [Unreleased] 是空的：本次发布没有更新说明，用户更新后弹窗会显示「该版本未提供更新说明」');
    }
    return;
  }

  if (dryRun) {
    log("ok", `CHANGELOG 已归档（dry-run，未写盘）: [${version}] - ${date}`);
    return;
  }
  writeFileSync(changelogPath, result.text, "utf8");
  log("ok", `CHANGELOG 已归档: [${version}] - ${date}`);
}

// ---------- Step 2: 构建 ----------
// 构建幂等，可安全重试。已知瞬态故障：Windows Defender 首次拦截刚落地/刚校验的
// hutch.exe 时，electrobun 前门报 AccessDenied（0.1.2→0.1.3 发布两次撞上，均
// 第二次执行即恢复）——不值得为它引入机器特定的 hutch 直调路径（会破坏 CI）。
function runBuildStep(label, cmd, opts = {}) {
  try {
    run(cmd, opts);
  } catch (e) {
    log("warn", `${label} 失败，重试一次: ${String(e.message).split("\n")[0].slice(0, 160)}`);
    run(cmd, opts);
  }
}

function stepBuild() {
  if (skipBuild) {
    log("skip", "② 跳过构建（--skip-build）");
    return;
  }

  log("step", `② 构建 build:${CHANNEL}（${SUFFIX}）`);
  runBuildStep(`build:${CHANNEL}`, `bun run build:${CHANNEL}`, { cwd: STUDIO_DIR });

  if (IS_WIN) {
    log("step", "③ 构建 NSIS 安装包 build:installer");
    runBuildStep("build:installer", "node scripts/build-installer.mjs", {
      cwd: STUDIO_DIR,
      env: { ...process.env, YANZHITI_CHANNEL: CHANNEL },
    });
  } else {
    log("skip", "③ 非 Windows 平台无 NSIS 安装包，跳过 build:installer");
  }
}

// ---------- Step 3: 复制产物到 releases/ ----------
function stepCopyArtifacts() {
  log("step", "④ 收集产物到 releases/");

  const buildDir = process.env.YANZHITI_BUILD_FOLDER || "build";
  const buildChannelDir = join(STUDIO_DIR, buildDir, SUFFIX);
  // Electrobun 的最终产物目录：更新器载荷 / update.json 已经按
  // {channel}-{os}-{arch}-* 命名好，直接收。NSIS exe 另在 build/ 下。
  const artifactsDir = join(STUDIO_DIR, "artifacts");

  const wantJson = updaterJsonName(CHANNEL, PLATFORM);
  const wantPayload = payloadName(CHANNEL, PLATFORM);

  // 更新器产物：优先 artifacts/（Electrobun 官方命名），旧布局 build/ 兜底。
  let jsonSrc = join(artifactsDir, wantJson);
  if (!existsSync(jsonSrc)) jsonSrc = join(buildChannelDir, `${SUFFIX}-update.json`);
  let payloadSrc = join(artifactsDir, wantPayload);
  if (!existsSync(payloadSrc) && existsSync(buildChannelDir)) {
    const found = readdirSync(buildChannelDir).find((f) => f.endsWith(".tar.zst"));
    if (found) payloadSrc = join(buildChannelDir, found);
  }

  if (!existsSync(payloadSrc)) throw new Error(`tar.zst 不存在: ${payloadSrc}`);

  // NSIS 安装包：仅 Windows；命名按通道区分（stable 用历史名，见 release-matrix）。
  const exe = join(buildChannelDir, "YANZHITI-Setup.exe");

  mkdirSync(RELEASES_DIR, { recursive: true });

  // 更新器 URL 规则（baseUrl + 文件名）决定 releases/ 里的命名，由 release-matrix 统一。
  const payloadDest = join(RELEASES_DIR, wantPayload);
  const jsonDest = join(RELEASES_DIR, wantJson);
  const exeName = installerExeName(CHANNEL);
  const exeDest = join(RELEASES_DIR, exeName);

  // node:fs 的 copyFileSync/statSync 跨平台，且和 PowerShell Copy-Item 一样
  // 支持含空格/尾部空格的路径 —— 不必再为复制一个文件拉起 powershell。
  copyFileSync(payloadSrc, payloadDest);
  log("ok", `tar.zst → ${basename(payloadDest)}`);

  if (IS_WIN && existsSync(exe)) {
    copyFileSync(exe, exeDest);
    const exeSizeMb = (statSync(exeDest).size / 1024 / 1024).toFixed(1);
    log("ok", `EXE → ${exeName} (${exeSizeMb} MB)`);
  }

  // Electrobun 自解压安装包（人类下载入口）：Windows zip / macOS dmg / Linux Setup.tar.gz。
  // 原始名不带通道（且平台称谓不统一），按模式匹配，复制时统一改带 {suffix}- 前缀。
  for (const [pattern, destName] of selfExtractorNames(CHANNEL, PLATFORM)) {
    const searchDirs = [artifactsDir, buildChannelDir];
    for (const dir of searchDirs) {
      if (!existsSync(dir)) continue;
      const hit = readdirSync(dir).find((f) => {
        // 模式里的平台段（win-x64 / macos-arm64 / …）不确定，按首尾两段匹配
        if (!f.endsWith(pattern.slice(1))) return false;
        const head = pattern.slice(1, pattern.indexOf("-YANZHITI"));
        return head === "*" || f.startsWith(head);
      });
      if (hit) {
        copyFileSync(join(dir, hit), join(RELEASES_DIR, destName));
        const sizeMb = (statSync(join(RELEASES_DIR, destName)).size / 1024 / 1024).toFixed(1);
        log("ok", `安装包 → ${destName} (${sizeMb} MB)`);
        break;
      }
    }
  }

  if (existsSync(jsonSrc)) {
    copyFileSync(jsonSrc, jsonDest);
    const updateContent = JSON.parse(readFileSync(jsonDest, "utf8"));
    log("ok", `update.json: version=${updateContent.version}, hash=${updateContent.hash}`);
  } else {
    log("warn", "update.json 不存在，跳过复制（自动更新将不可用）");
  }
}

// ---------- Step 4: 验证产物 ----------
function stepVerify() {
  log("step", "⑤ 验证产物");

  // 验证 tar.zst 载荷：Electrobun stub 只有几 MB，正常载荷远大于此。
  const tarballPath = join(RELEASES_DIR, payloadName(CHANNEL, PLATFORM));
  const tarSize = statSync(tarballPath).size;
  if (tarSize < 10 * 1024 * 1024) {
    throw new Error(
      `tar.zst 仅 ${Math.round(tarSize / 1024)} KB，可能是 Electrobun stub 而非完整载荷！`,
    );
  }
  log("ok", `tar.zst 大小正常: ${Math.round(tarSize / 1024 / 1024)} MB`);

  if (IS_WIN) {
    const exePath = join(RELEASES_DIR, installerExeName(CHANNEL));
    const exeSize = statSync(exePath).size;
    if (exeSize < 10 * 1024 * 1024) {
      throw new Error(
        `EXE 仅 ${Math.round(exeSize / 1024)} KB，可能是 Electrobun stub 而非 NSIS 安装包！`,
      );
    }
    log("ok", `EXE 大小正常: ${Math.round(exeSize / 1024 / 1024)} MB`);
  }

  const updateJsonPath = join(RELEASES_DIR, updaterJsonName(CHANNEL, PLATFORM));
  if (existsSync(updateJsonPath)) {
    const updateContent = JSON.parse(readFileSync(updateJsonPath, "utf8"));
    if (updateContent.version !== version) {
      log(
        "warn",
        `update.json 版本 ${updateContent.version} ≠ 目标版本 ${version}，可能需要手动更新`,
      );
    } else {
      log("ok", `update.json 版本匹配: ${version}`);
    }
  }
}

// ---------- Step 5: 上传发布产物到 Gitee（Release 附件 API 通道） ----------
// releases/ 在 .gitignore 里（几十 MB 的二进制不进 git，仓库会膨胀）。Gitee 的产物
// 上传不走 git：Gitee raw 对大文件强制登录（匿名 403），一律挂 Release 附件
// （匿名可下，releases/download/{tag}/{file}）：
//   - 更新器两件套（update.json + tar.zst）→ 固定 tag `stable` 的 Release，
//     每次发布删旧同名附件 → 传新附件；客户端 baseUrl（electrobun.config.ts）
//     编译期指向这个 Release 的附件目录，首次发布前需手动建好该 Release
//     （或让 ensureRelease 自动创建）。
//   - 安装包（exe / zip / dmg / tar.gz）→ 版本 Release（tag v{version}），不存在则创建。
// 没有 GITEE_TOKEN 时打印补传命令，发布不中断（源码仍可提交）。

/** 大文件 git 通道（仅剩 GitCode 过渡同步在用）：全新浅克隆目标仓库 → 复制产物到
 * releases/ → 提交推送 → 清理。为什么不用主仓库 fetch+worktree：主仓库（内部
 * GitLab 完整克隆）上浅 fetch 实测拿到过期 tip（push 被拒 non-fast-forward）甚至
 * 超时；全新浅克隆必然是最新 tip，代价 ~2 分钟，发布频率低可接受。gitUrl 含 token，
 * 全程 quiet：不回显命令、不透传 stdio、异常消息统一脱敏。
 * 推送用 `origin HEAD`：HEAD 即克隆到的默认分支，空仓库也能在首次提交后建分支。 */
async function uploadGitFiles(gitUrl, redacted, files, commitMsg) {
  const workDir = mkdtempSync(join(tmpdir(), "yanzhiti-release-"));
  const attempt = async (n) => {
    try {
      rmRfBestEffort(workDir);
      run(`git clone --depth=1 --quiet "${gitUrl}" "${workDir}"`, { quiet: true });
      mkdirSync(join(workDir, "releases"), { recursive: true });
      for (const f of files) copyFileSync(join(RELEASES_DIR, f), join(workDir, "releases", f));
      // releases/ 在 .gitignore 里（源码树不带产物），新文件是 ignored，porcelain
      // 不显示 ignored —— 必须先 add -f 再看 staged diff，否则新产物被误判 unchanged。
      run(`git add -f releases/`, { cwd: workDir, quiet: true });
      if (runCapture(`git diff --cached --name-only`, workDir) === "") {
        log("skip", "releases/ 无变更（远端已是同内容），跳过提交");
        return "unchanged";
      }
      run(`git commit -q -m "${commitMsg}"`, { cwd: workDir, quiet: true });
      run(`git push --quiet origin HEAD`, { cwd: workDir, quiet: true });
      return "pushed";
    } catch (e) {
      if (n < 2) {
        // 多平台机器并发发布时远端可能刚被推过 → 非快进被拒。重新克隆一次再试。
        log(
          "warn",
          `git 推送失败，重试（远端可能刚被更新）：${String(e.message).replaceAll(gitUrl, redacted)}`,
        );
        return attempt(n + 1);
      }
      throw new Error(String(e.message).replaceAll(gitUrl, redacted), { cause: e });
    }
  };
  try {
    return await attempt(1);
  } finally {
    rmRfBestEffort(workDir);
  }
}

/** Gitee API 请求。不用 AbortSignal.timeout：其定时器在进程提前退出时仍挂着，
 * 会触发 libuv 断言崩溃（见 fetchRemoteVersion 注释）；手动 controller + clearTimeout。
 * 大附件上传给足超时（90MB 弱网可能要几分钟）。 */
async function giteeFetch(path, init = {}, timeoutMs = 30000) {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const res = await fetch(`${GITEE_API}${path}?access_token=${process.env.GITEE_TOKEN}`, {
      ...init,
      signal: ac.signal,
    });
    return res;
  } finally {
    clearTimeout(timer);
  }
}

/** 按 tag 找 Release，不存在则创建（target_commitish=main，Gitee 会顺带建 tag）。
 * ⚠️ Gitee 对不存在的 tag 返回 200 + 响应体 null（而不是 404），必须把
 * "ok 但 body 为 null" 视作未找到，否则 null.id 崩溃且永远走不到创建分支。 */
async function ensureRelease(tag, name, bodyText) {
  const found = await giteeFetch(`/releases/tags/${encodeURIComponent(tag)}`);
  if (found.ok) {
    const release = await found.json().catch(() => null);
    if (release?.id) return release.id;
  }
  const created = await giteeFetch(
    "/releases",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tag_name: tag, name, body: bodyText, target_commitish: "main" }),
    },
    60000,
  );
  if (!created.ok) {
    throw new Error(
      `创建 Release ${tag} 失败 HTTP ${created.status}: ${(await created.text()).slice(0, 200)}`,
    );
  }
  log("ok", `创建 Release ${tag}`);
  // Gitee 实测 POST /releases 可能 201 但响应体为 null —— 不信响应体，
  // 创建后按 tag 重查拿 id（重查失败也照实抛错，别让 null 再往下传）。
  const confirmed = await giteeFetch(`/releases/tags/${encodeURIComponent(tag)}`);
  if (!confirmed.ok) {
    throw new Error(`Release ${tag} 已创建但按 tag 查询失败 HTTP ${confirmed.status}`);
  }
  const release = await confirmed.json();
  if (!release?.id) {
    throw new Error(`Release ${tag} 查询响应缺少 id: ${JSON.stringify(release).slice(0, 200)}`);
  }
  return release.id;
}

/** 在 Release 上以"同名覆盖"语义挂附件：先删同名旧附件再上传（幂等，可安全重跑）。 */
async function attachFiles(releaseId, files, label) {
  const listed = await giteeFetch(`/releases/${releaseId}/attach_files`);
  const existing = listed.ok ? await listed.json() : [];
  for (const f of files) {
    const localPath = join(RELEASES_DIR, f);
    for (const old of existing.filter((a) => a.name === f)) {
      const del = await giteeFetch(`/releases/${releaseId}/attach_files/${old.id}`, {
        method: "DELETE",
      });
      log(del.ok ? "ok" : "warn", `${label}: 删除旧附件 ${f}（id=${old.id}）→ HTTP ${del.status}`);
    }
    // Blob 一次性读进内存（最大 ~90MB，发布机可承受）；Gitee 的"恶意文件检测"
    // 会拦几 KB 的合成小文件（实测 .txt/.json 占位内容 403），真实产物无碍。
    const body = new FormData();
    body.append("file", new Blob([readFileSync(localPath)]), f);
    const res = await giteeFetch(
      `/releases/${releaseId}/attach_files`,
      { method: "POST", body },
      600000,
    );
    if (!res.ok) {
      throw new Error(
        `${label}: 上传附件 ${f} 失败 HTTP ${res.status}: ${(await res.text()).slice(0, 200)}`,
      );
    }
    const sizeMb = (statSync(localPath).size / 1024 / 1024).toFixed(1);
    log("ok", `${f} → ${label} 附件 (${sizeMb} MB)`);
  }
}

async function stepUploadArtifacts() {
  const token = process.env.GITEE_TOKEN;
  // selfExtractorNames 对所有平台返回 zip/dmg/tar.gz 全套模式名，本平台不产出的
  // 自解压格式本地不会有文件 —— 上传前按存在性过滤（收集步骤就是这样静默跳过的）。
  const updaterFiles = [updaterJsonName(CHANNEL, PLATFORM), payloadName(CHANNEL, PLATFORM)];
  const installerFiles = [
    ...(IS_WIN ? [installerExeName(CHANNEL)] : []),
    ...selfExtractorNames(CHANNEL, PLATFORM).map(([, dest]) => dest),
  ];
  const have = (f) => {
    if (existsSync(join(RELEASES_DIR, f))) return true;
    log("warn", `本地没有 ${f}，跳过上传`);
    return false;
  };
  const up = updaterFiles.filter(have);
  const inst = installerFiles.filter(have);
  if (up.length + inst.length === 0) {
    log("warn", "releases/ 没有可上传的产物，跳过 Gitee 上传");
    return;
  }
  if (dryRun) {
    log("skip", `⑥ 跳过 Gitee 上传（--dry-run），待传清单: ${[...up, ...inst].join(", ")}`);
    return;
  }
  if (!token) {
    log("warn", "未设置 GITEE_TOKEN，跳过产物上传。补传命令（同版本重跑需 --force 过预检）：");
    console.log(
      `  GITEE_TOKEN=<token> node scripts/release.mjs ${version} --channel=${CHANNEL} --skip-build --force`,
    );
    return;
  }

  log("step", "⑥ 上传发布产物到 Gitee（Release 附件通道）");
  // stable 通道把"固定最新版链接"安装包也传到 stable Release（删旧传新）→
  // 官网/README 引用的固定 URL（releases/download/stable/<文件名>）始终指向最新版：
  //   - Windows: https://gitee.com/minglinli/yanzhiti/releases/download/stable/YANZHITI-Setup.exe
  //   - macOS:   …/download/stable/stable-macos-arm64-YANZHITI.dmg
  //   - Linux:   …/download/stable/stable-linux-x64-YANZHITI-Setup.tar.gz
  // 非 stable 通道返回 null，不进固定 Release（避免双通道互相覆盖固定链接）。
  const fixedInstName = fixedInstallerName(CHANNEL, PLATFORM);
  const stableFixedInst =
    fixedInstName && existsSync(join(RELEASES_DIR, fixedInstName)) ? [fixedInstName] : [];
  if (fixedInstName && stableFixedInst.length === 0) {
    log("warn", `本地没有 ${fixedInstName}，固定最新版链接本轮不会更新！`);
  }
  if (up.length > 0 || stableFixedInst.length > 0) {
    const releaseId = await ensureRelease(
      GITEE_UPDATER_TAG,
      "YANZHITI DESK 自动更新源（stable 通道）",
      "本 Release 由发布脚本自动维护：固定存放 stable 通道最新版的更新器产物（update.json + tar.zst）" +
        `与固定最新版链接的安装包（Windows exe / macOS dmg / Linux tar.gz，固定下载链接）。` +
        `请勿手动修改。当前版本：v${version}`,
    );
    await attachFiles(releaseId, [...up, ...stableFixedInst], `stable 更新源`);
  }
  if (inst.length > 0) {
    const releaseId = await ensureRelease(
      `v${version}`,
      `YANZHITI DESK v${version}`,
      `YANZHITI DESK v${version}（${CHANNEL} / ${SUFFIX}）安装包。` +
        `应用内自动更新不读本页 —— 更新器产物在固定 Release ${GITEE_UPDATER_TAG} 的附件里。`,
    );
    await attachFiles(releaseId, inst, `v${version} 安装包`);
  }
}

// ---------- Step 5b: 过渡期同步更新器产物到 GitCode（旧客户端真源） ----------
// 已发布的 ≤0.1.4 客户端把 GitCode raw 当更新真源（baseUrl 编译期打进安装包），
// 带 Gitee baseUrl 的 0.1.5+ 铺开之前，GitCode 必须继续收到 update.json +
// tar.zst，老用户才能"看见"新版本并迁移到新链路。全量迁移完成后可删除本步骤。
async function stepUploadGitCodeTransition() {
  const token = process.env.GITCODE_TOKEN;
  const files = [updaterJsonName(CHANNEL, PLATFORM), payloadName(CHANNEL, PLATFORM)].filter((f) =>
    existsSync(join(RELEASES_DIR, f)),
  );

  if (dryRun) {
    log("skip", "⑦ 跳过 GitCode 过渡同步（--dry-run）");
    return;
  }
  if (files.length === 0) {
    log("warn", "releases/ 缺少更新器产物，跳过 GitCode 过渡同步");
    return;
  }
  if (!token) {
    log(
      "warn",
      "未设置 GITCODE_TOKEN，跳过 GitCode 过渡同步 —— 旧客户端（≤0.1.4）将看不到本次更新！补传命令：",
    );
    console.log(
      `  GITCODE_TOKEN=<token> node scripts/release.mjs ${version} --channel=${CHANNEL} --skip-build --force`,
    );
    return;
  }

  log("step", "⑦ 过渡期同步更新器产物到 GitCode releases/（旧客户端真源）");
  const gitUrl = `https://oauth2:${token}@gitcode.com/${GITCODE_OWNER}/${GITCODE_REPO}.git`;
  const result = await uploadGitFiles(
    gitUrl,
    "<gitcode>",
    files,
    `release: v${version} updater artifacts (${files.join(", ")})`,
  );
  for (const f of files) log("ok", `${f} → ${result}（gitcode）`);
}

// ---------- Step 6: Git 推送（源码：版本号 / CHANGELOG / 发布体系代码） ----------
function stepGitPush() {
  if (dryRun) {
    log("skip", "⑧ 跳过推送（--dry-run）");
    return;
  }

  // 源码只推内部 origin（Gitee 公开仓库仅存 releases/ 产物）。
  // 远端构建机（mac/linux）可能没有内部 Git 推送权限，可用
  // YANZHITI_SKIP_SOURCE_PUSH=1 跳过 —— 版本号改动留在构建机本地即可。
  if (process.env.YANZHITI_SKIP_SOURCE_PUSH === "1") {
    log("skip", "⑧ 跳过源码推送（YANZHITI_SKIP_SOURCE_PUSH=1）");
    return;
  }
  log("step", "⑧ 推送源码到 origin");
  run("git push origin main");
  log("ok", "推送成功");
}

// ---------- Step 7: 验证远程端点 ----------
function stepVerifyRemote() {
  if (dryRun) {
    log("skip", "⑨ 跳过远程验证（--dry-run）");
    return;
  }

  log("step", "⑨ 验证远程端点");

  // Gitee Release 附件是产物唯一真源端点（更新器 → 固定 stable Release，
  // 安装包 → 版本 Release）；GitCode raw 是过渡期旧客户端端点。
  // 附件与 raw 均会 302（Gitee 到签名 CDN 地址、GitCode 在 api 域名下直出），
  // -L 跟随重定向后取最后一条 HTTP 状态行。
  const giteeUpdater = [updaterJsonName(CHANNEL, PLATFORM), payloadName(CHANNEL, PLATFORM)].filter(
    (f) => existsSync(join(RELEASES_DIR, f)),
  );
  const giteeInstallers = [
    ...(IS_WIN ? [installerExeName(CHANNEL)] : []),
    ...selfExtractorNames(CHANNEL, PLATFORM).map(([, dest]) => dest),
  ].filter((f) => existsSync(join(RELEASES_DIR, f)));
  const gitcodeFiles = [updaterJsonName(CHANNEL, PLATFORM), payloadName(CHANNEL, PLATFORM)].filter(
    (f) => existsSync(join(RELEASES_DIR, f)),
  );
  const targets = [
    ...giteeUpdater.map((f) => [`${GITEE_UPDATER_BASE}/${f}`, f]),
    ...giteeInstallers.map((f) => [`${GITEE_DL_BASE}/v${version}/${f}`, f]),
    ...gitcodeFiles.map((f) => [`${GITCODE_RAW_BASE}/${f}`, `${f}（gitcode）`]),
  ];

  for (const [url, name] of targets) {
    try {
      const result = execSync(`curl -sIL "${url}"`, { encoding: "utf8", timeout: 30000 });
      const statusLines = result.split("\n").filter((l) => /^HTTP\//.test(l));
      const status = statusLines.at(-1)?.trim() || "unknown";
      if (/200/.test(status)) {
        log("ok", `HTTP 200: ${name}`);
      } else {
        log("warn", `${status}: ${name}`);
      }
    } catch (e) {
      log("warn", `验证失败: ${name} — ${e.message}`);
    }
  }
}

// ---------- 主流程 ----------
async function main() {
  console.log(`\n🚀 YANZHITI DESK 发布 v${version}（${CHANNEL} / ${SUFFIX}）\n`);
  console.log(`  dry-run: ${dryRun}`);
  console.log(`  skip-build: ${skipBuild}`);
  console.log(`  build folder: ${process.env.YANZHITI_BUILD_FOLDER || "build"}\n`);

  try {
    await stepPreflightRemoteVersion();
    stepBumpVersion();
    stepArchiveChangelog();
    stepBuild();
    stepCopyArtifacts();
    stepVerify();
    await stepUploadArtifacts();
    await stepUploadGitCodeTransition();
    stepGitPush();
    stepVerifyRemote();

    console.log(`\n✅ 发布完成: v${version}（${CHANNEL} / ${SUFFIX}）\n`);

    // Windows 平台：未签名 exe 会被 Defender 误报，发布后自动提交申诉
    if (process.platform === "win32" && !dryRun) {
      console.log("─".repeat(60));
      console.log("🛡️  Defender 误报申诉（未签名 exe 每个新版本需重新提交）");
      console.log("─".repeat(60));
      try {
        execSync(`node "${join(import.meta.dirname, "defender-fp-auto.mjs")}" ${version}`, {
          stdio: "inherit",
          timeout: 300000,
        });
      } catch {
        log(
          "warn",
          "Defender 误报自动提交失败（不影响发布结果），可手动运行: node scripts/defender-fp-submit.mjs",
        );
      }
    }
  } catch (e) {
    console.error(`\n❌ 发布失败: ${e.message}\n`);
    // 不用 process.exit()：本脚本跑过 fetch（undici keep-alive 句柄）后硬退
    // 会触发 libuv 断言崩溃（src\win\async.c），exit code 被 0xC0000409 掩盖。
    // 设 exitCode 后让事件循环自然排空，退出码保持 1。
    process.exitCode = 1;
  }
}

main();
