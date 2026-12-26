// 编译 YANZHITI DESK 的 Windows NSIS 安装器（自包含：解包 → 替换 bun → 编译）。
//
// 前置：先跑 `bun run build:stable`（或对应通道）产出 build/<channel>-win-x64/YANZHITI-Setup.tar.zst
// 用法：YANZHITI_CHANNEL=canary node scripts/build-installer.mjs   （默认 stable）
// 产物：build/<channel>-win-x64/YANZHITI-Setup.exe
//
// ⚠️ 关键修复：electrobun 打进包里的 bin/bun.exe（dist-win-x64/bun.exe，113MB）
// 在本机会一启动就段错误（0xc0000005），导致应用无法启动。这里用「当前能正常运行的
// bun」（bun run 所用的 bun，本机为 WinGet 的 1.4.2）覆盖它后再打包，应用即可启动。

import { spawnSync, execFileSync } from "node:child_process";
import {
  existsSync,
  readdirSync,
  readFileSync,
  writeFileSync,
  copyFileSync,
  statSync,
} from "node:fs";
import { join, dirname, basename } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";
import { verifyMetadataConsistency } from "./metadata-check.mjs";
import { verifyBrandedExes, loadPublisher } from "./branding-gate.mjs";

// ---------- 查找 rcedit（与 stamp-brand.mjs 用同一份，随 electrobun 一起装）----------
// 用途见下方 stampExe：替换进来的系统 bun 不带我们的图标/版本资源，需要用 rcedit 补回。
function findRcedit() {
  const found = [];
  const store = join(monoRoot, "node_modules", ".bun");
  if (existsSync(store)) {
    for (const entry of readdirSync(store)) {
      if (entry.startsWith("rcedit@")) {
        found.push(join(store, entry, "node_modules", "rcedit", "bin", "rcedit-x64.exe"));
      }
    }
  }
  found.push(join(monoRoot, "node_modules", "rcedit", "bin", "rcedit-x64.exe"));
  found.push(join(studioRoot, "node_modules", "rcedit", "bin", "rcedit-x64.exe"));
  return found.find((p) => existsSync(p)) ?? null;
}

// 发布打包品牌门禁：确认打标后的 bin/bun.exe / bin/launcher.exe 真的写进了品牌版本资源。
// 实现见 ./branding-gate.mjs 的 verifyBrandedExes（与 verify-release-branding.mjs 共用，
// 单一来源，避免两份逻辑漂移）。该函数 fail-closed：找不到 exe / 读不到版本 / 不匹配 /
// powershell 不可用 一律抛错中止，绝不允许漏标安装包流出。

// ---------- 给 exe 写品牌资源：图标 + VERSIONINFO（CompanyName/ProductName/…）----------
// 字符串与 stamp-brand.mjs 保持一致，否则同一个应用会出现在两套名字。
async function stampExe(rcedit, exePath, iconPath, v) {
  const pv = String(v)
    .split(".")
    .map((n) => Number.parseInt(n, 10) || 0)
    .concat([0, 0, 0, 0])
    .slice(0, 4)
    .join(".");
  const args = [exePath];
  if (iconPath && existsSync(iconPath)) args.push("--set-icon", iconPath);
  args.push(
    "--set-version-string",
    "CompanyName",
    PUBLISHER.REGISTERED_PUBLISHER,
    "--set-version-string",
    "ProductName",
    PUBLISHER.PRODUCT_DISPLAY_NAME,
    "--set-version-string",
    "FileDescription",
    PUBLISHER.PRODUCT_DISPLAY_NAME,
    "--set-version-string",
    "LegalCopyright",
    PUBLISHER.LEGAL_COPYRIGHT,
    "--set-file-version",
    pv,
    "--set-product-version",
    pv,
  );
  // 刚 copyFileSync 出来的大 exe 常被 Defender 扫描短暂锁住（rcedit 报 access denied）。
  // 重试几次即可，属于构建期瞬态，不是真正的不合格产物。
  for (let attempt = 0; attempt < 8; attempt += 1) {
    const r = spawnSync(rcedit, args, { encoding: "utf8", timeout: 120000 });
    if (r.status === 0) return true;
    if (attempt === 7) {
      console.error(
        `[installer] rcedit 失败（${exePath}）：status=${r.status} ${r.error?.message ?? ""} ${(r.stderr || r.stdout || "").trim()}`,
      );
      return false;
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  return false;
}

const studioRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const monoRoot = join(studioRoot, "..", "..");

// 从 src/shared/publisher.ts 提取发布者常量（单一来源，实现见 ./branding-gate.mjs）。
const PUBLISHER = loadPublisher(studioRoot);

// NSIS / rcedit / makensis 全是 Windows 工具链；macOS 走 dmg、Linux 走 Setup.tar.gz。
if (process.platform !== "win32") {
  throw new Error("NSIS 安装器只在 Windows 上构建（macOS 用 dmg，Linux 用 Setup.tar.gz）。");
}

// 优先读 studio package.json，fallback 到 monorepo 根
const studioPkg = JSON.parse(readFileSync(join(studioRoot, "package.json"), "utf8"));
const monoPkg = existsSync(join(monoRoot, "package.json"))
  ? JSON.parse(readFileSync(join(monoRoot, "package.json"), "utf8"))
  : {};
const version = studioPkg.version || monoPkg.version || "0.0.10";

// identifier 从**单一事实来源** src/shared/app-identity.ts 读取。
// 别再从 electrobun.config.ts 文本里抠字面量：那里现在 import APP_ID（抠不到），
// 而且安装目录 / Updater manifest / 任务栏 AUMID 必须是同一个值 —— 散落四处正是
// 「任务栏反复显示 Bun」的结构性原因之一。缺常量时直接中止打包，不猜默认值。
// 一致性还有 scripts/verify-brand-identity.ts 在 CI / 发布前门禁里兜底。
// 03 线已接管 02 线身份（com.xze.yanzhitidesk），必须与已装旧版一致。
const identityText = readFileSync(join(studioRoot, "src", "shared", "app-identity.ts"), "utf8");
const idMatch = identityText.match(/export\s+const\s+APP_ID\s*=\s*"([^"]+)"/);
if (!idMatch)
  throw new Error("app-identity.ts 里找不到 APP_ID —— 无法确定安装目录 / AUMID，中止打包。");
const IDENTIFIER = idMatch[1];
// channel 由 YANZHITI_CHANNEL 控制（release.mjs / CI 按发布通道传入），默认 stable。
const CHANNEL = process.env.YANZHITI_CHANNEL ?? "stable";

// ---------- 查找 makensis ----------
function findMakensis() {
  const candidates = [
    process.env.NSIS_HOME && join(process.env.NSIS_HOME, "makensis.exe"),
    "C:\\Program Files (x86)\\NSIS\\makensis.exe",
    // 本机静默安装位置：位于 USERPROFILE 下的 .workbuddy（不是 LOCALAPPDATA）
    join(process.env.USERPROFILE || "", ".workbuddy", "bin", "nsis", "makensis.exe"),
    "C:\\Users\\LML\\.workbuddy\\bin\\nsis\\makensis.exe",
  ].filter(Boolean);
  for (const c of candidates) if (existsSync(c)) return c;
  throw new Error(
    "找不到 makensis.exe。请安装 NSIS 并设置环境变量 NSIS_HOME 指向安装目录。\n" +
      "  winget install NSIS.NSIS",
  );
}

// ---------- 查找能正常运行的 bun（用于替换 bundled 坏 bun）----------
function findWorkingBun() {
  const candidates = [];
  if (/bun(\.exe)?$/i.test(process.execPath)) candidates.push(process.execPath);
  try {
    const out = execFileSync("where", ["bun"], { encoding: "utf8" }).split(/\r?\n/).filter(Boolean);
    candidates.push(...out);
  } catch {}
  candidates.push(
    "C:\\Users\\LML\\AppData\\Local\\Microsoft\\WinGet\\Packages\\Oven-sh.Bun_Microsoft.Winget.Source_8wekyb3d8bbwe\\bun-windows-x64\\bun.exe",
  );
  // hutch 工具链 bun（electrobun 构建 payload 用的同版本运行时，且比 npm 全局 1.4.x 小 ~26MB；
  // Gitee 附件上限 100MB，npm 的 115MB bun 会让 NSIS 安装包超限 —— 实测 0.2.1.0 发布时踩过）。
  // 按版本号升序取更小的那个；findWorkingBun 的 --version 探测保证挑中的能跑。
  // 必须排在 npm 全局 bun 之前，否则永远轮不到它。
  try {
    const tcRoot = join(homedir(), ".hutch", "toolchains", "bun");
    const versions = readdirSync(tcRoot)
      .filter((v) => /^\d+\.\d+\.\d+$/.test(v))
      .sort((a, b) => {
        const pa = a.split(".").map(Number);
        const pb = b.split(".").map(Number);
        for (let i = 0; i < 3; i++) if (pa[i] !== pb[i]) return pa[i] - pb[i];
        return 0;
      });
    for (const v of versions) {
      candidates.push(join(tcRoot, v, "windows-x64", "bun.exe"));
    }
  } catch {}
  // npm 全局安装的 bun（bun.cmd wrapper 背后的真实二进制；Node 24 spawnSync 无法直接执行 .cmd）
  candidates.push(join(process.env.APPDATA || "", "npm", "node_modules", "bun", "bin", "bun.exe"));
  // Electrobun dist 目录里的 bun 也可能是可用的（同版本、同架构）
  candidates.push(join(studioRoot, "dist-win-x64", "bun.exe"));
  for (const c of candidates) {
    if (!existsSync(c)) continue;
    try {
      const r = spawnSync(c, ["--version"], { encoding: "utf8", timeout: 20000 });
      if (r.status === 0 && /\d+\.\d+/.test(r.stdout || "")) {
        console.log(`[installer] 可用 bun: ${c} -> ${(r.stdout || "").trim()}`);
        return c;
      }
    } catch {}
  }
  throw new Error("找不到能正常运行的 bun（--version 失败）。请确认 PATH 中的 bun 1.x 可运行。");
}

// ---------- 查找 python（用于解包 tar.zst，需要 zstandard）----------
function findPython() {
  const candidates = [
    // python.org / WinGet 装的「系统 Python」优先：zstandard 通常装在这份上
    // （本机 %LOCALAPPDATA%\Programs\Python\Python313 带 zstandard，而 PATH 上的
    //  python 与下面两份 managed 解释器都可能没有）。
    join(process.env.LOCALAPPDATA || "", "Programs", "Python", "Python313", "python.exe"),
    join(process.env.LOCALAPPDATA || "", "Programs", "Python", "Python312", "python.exe"),
    join(process.env.LOCALAPPDATA || "", "Programs", "Python", "Python311", "python.exe"),
    "python",
    "python3",
    "C:\\Users\\LML\\.workbuddy\\binaries\\python\\versions\\3.13.12\\python.exe",
    "C:\\Users\\LML\\.workbuddy\\binaries\\python\\versions\\3.11.9\\python.exe",
  ];
  for (const c of candidates) {
    try {
      const r = spawnSync(c, ["-c", "import zstandard; print('ok')"], {
        encoding: "utf8",
        timeout: 20000,
      });
      if (r.status === 0 && /ok/.test(r.stdout || "")) {
        console.log(`[installer] python(zstandard): ${c}`);
        return c;
      }
    } catch {}
  }
  throw new Error("找不到带 zstandard 的 python。请先 `pip install zstandard`。");
}

// ---------- 解包 tar.zst ----------
function extractPayload(tarPath, outDir) {
  const py = findPython();
  const buildDir = join(studioRoot, process.env.YANZHITI_BUILD_FOLDER || "build");
  const script = join(buildDir, "_extract_payload.py");
  const tarLit = tarPath.replace(/\\/g, "\\\\");
  const outLit = outDir.replace(/\\/g, "\\\\");
  writeFileSync(
    script,
    `import zstandard, tarfile, io, os
tar = r"${tarLit}"
out = r"${outLit}"
os.makedirs(out, exist_ok=True)
d = zstandard.ZstdDecompressor()
with open(tar, "rb") as f:
    data = d.stream_reader(f).read()
with tarfile.open(fileobj=io.BytesIO(data)) as t:
    t.extractall(out)
print("extracted", len(data), "bytes")
`,
  );
  const r = spawnSync(py, [script], { stdio: "inherit", timeout: 300000 });
  if (r.status !== 0) throw new Error(`解包 tar.zst 失败，退出码 ${r.status}`);
}

// ---------- 主流程 ----------
// 支持 YANZHITI_BUILD_FOLDER 环境变量覆盖（与 electrobun.config.ts 保持一致）
const BUILD_FOLDER = process.env.YANZHITI_BUILD_FOLDER || "build";
const tarball = join(studioRoot, BUILD_FOLDER, `${CHANNEL}-win-x64`, "YANZHITI-Setup.tar.zst");
const extractRoot = join(studioRoot, BUILD_FOLDER, `${CHANNEL}-win-x64`, "payload-extract");
const payload = join(extractRoot, "YANZHITI");
const outfile = join(studioRoot, BUILD_FOLDER, `${CHANNEL}-win-x64`, `YANZHITI-Setup.exe`);
const nsi = join(studioRoot, "scripts", "installer", "windows.nsi");

if (!existsSync(tarball))
  throw new Error(`tar.zst 不存在：${tarball}\n请先运行 \`bun run build:${CHANNEL}\`。`);
if (!existsSync(nsi)) throw new Error(`NSIS 脚本不存在：${nsi}`);

const makensis = findMakensis();
console.log(`[installer] makensis: ${makensis}`);
console.log(`[installer] version ${version}, identifier ${IDENTIFIER}`);

// 1) 解包（覆盖旧的，避免 stale 的坏 bun 残留）
console.log("[installer] 解包载荷 tar.zst ...");
extractPayload(tarball, extractRoot);

// 2) 用能跑的 bun 替换 electrobun 打进包的坏 bun
const workingBun = findWorkingBun();
const targetBun = join(payload, "bin", "bun.exe");
if (!existsSync(targetBun)) throw new Error(`载荷缺少 bin/bun.exe：${targetBun}`);
const backupBun = join(payload, "bin", "bun.electrobun.exe");
if (!existsSync(backupBun)) copyFileSync(targetBun, backupBun); // 留底，便于排查
copyFileSync(workingBun, targetBun);
// 刚复制进来的大 exe 首次执行常被 Defender 实时扫描阻塞（spawnSync 超时/status null）。
// 重试几次再判定「替换后的 bun 不能运行」，避免把构建期瞬态当成坏产物。
async function checkBunRunnable(exe, label) {
  let last = null;
  for (let attempt = 0; attempt < 8; attempt += 1) {
    const r = spawnSync(exe, ["--version"], { encoding: "utf8", timeout: 60000 });
    if (r.status === 0) return (r.stdout || "").trim();
    last = r;
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
  throw new Error(
    `替换后的 bun 仍无法运行（${label}，--version 退出 ${last?.status ?? "null"}` +
      `${last?.error ? `，${last.error.message}` : ""}），中止打包。`,
  );
}
const chkOut = await checkBunRunnable(targetBun, "替换后");
console.log(`[installer] 已用 ${workingBun} 替换 bundled bun -> ${chkOut}`);

// 2b) 补品牌（图标 + 版本资源）。
// 上一步替换进来的「系统 bun」不带我们的图标与 VERSIONINFO：应用窗口由 bun 主进程
// 创建（见 src/bun/index.ts 的 new BrowserWindow），Alt-Tab / 属性页 / 防火墙弹窗
// 读的正是这个 exe 的资源 —— 不打标会显示 Bun 默认图标与 "Bun / Oven"。
// ⚠️ 但**任务栏按钮的名字不在这里决定**：它只来自「带同名 AppUserModelID 属性的
// 快捷方式」，改 ProductName/FileDescription 对它毫无影响（已实测证伪，别再往这个
// 方向修）。窗口图标另由 WM_SETICON + electrobun.config.ts 的 win.icon 保证；
// 快捷方式的 AUMID 由下面 2c 步的「安装期盖章」解决。
// 这里用 rcedit 把品牌图标与品牌串补回去（图标取 icon.ico，字符串与 stamp-brand.mjs 同源）。
const rcedit = findRcedit();
if (!rcedit) {
  // 之前这里是 console.warn 后「跳过打标继续打包」，于是会产出「用户装完是 Bun」的安装包。
  // 改为硬中止：没有 rcedit 就无法保证品牌，宁可打包失败也不能流出漏标安装包。
  throw new Error(
    "未找到 rcedit（应在 node_modules/.bun/rcedit@*/node_modules/rcedit/bin/rcedit-x64.exe 或 node_modules/rcedit）。" +
      "无法给 bin/bun.exe/launcher.exe 打品牌，中止打包——否则安装包会让用户在任务管理器/防火墙看到 Bun。先 `bun install` 恢复 electrobun 自带的 rcedit。",
  );
}
const appIcon = join(studioRoot, "icon.ico");
for (const name of ["bun.exe", "launcher.exe"]) {
  const p = join(payload, "bin", name);
  if (!existsSync(p)) continue;
  const ok = await stampExe(rcedit, p, appIcon, version);
  // 之前只是 log ✗ 后继续；现在打标失败直接中止，避免漏标安装包。
  if (!ok) throw new Error(`品牌打标失败 bin/${name}，中止打包（否则用户会看到 Bun）。`);
  console.log(`[installer] ✓ 品牌打标 bin/${name}`);
}
const chk2Out = await checkBunRunnable(targetBun, "品牌打标后");
console.log(`[installer] 打标后 bun 仍可运行 -> ${chk2Out}`);
// 门禁：确认打标真的生效（fail-closed）。读不到 / 不匹配 / powershell 不可用 → 上面已抛错中止。
verifyBrandedExes(payload, PUBLISHER);

// 2c) 打包「安装期盖章」helper —— 任务栏名字的**源头**修复。
// NSIS 的 CreateShortcut 写不了 System.AppUserModel.ID 属性（它在 .lnk 的
// ExtraData/PropertyStore 段）。过去只靠应用启动后自愈，于是每次安装 / 更新
// 都先显示 "Bun"，重启才变好。这里把 src/bun/stamp-shortcuts.ts 打成随包的
// 纯 JS，windows.nsi 在快捷方式创建后用随包 bun.exe 执行一次，装完即正确。
// 它与运行时自愈共用 src/bun/shortcut-aumid.ts，不存在第二份字节逻辑可漂移。
const stampEntry = join(studioRoot, "src", "bun", "stamp-shortcuts.ts");
const stampOut = join(payload, "Resources", "stamp-shortcuts.js");
const stampBuild = spawnSync(
  workingBun,
  ["build", stampEntry, "--outfile", stampOut, "--target", "bun"],
  { encoding: "utf8", timeout: 120000 },
);
if (stampBuild.status !== 0) {
  throw new Error(
    `安装期 AUMID 盖章脚本打包失败（退出 ${stampBuild.status}）：${stampBuild.stderr || stampBuild.stdout || ""}`,
  );
}
if (!existsSync(stampOut)) throw new Error(`安装期盖章脚本未产出：${stampOut}`);
console.log("[installer] ✓ 安装期 AUMID 盖章脚本 -> Resources/stamp-shortcuts.js");

// 2d) 嵌入 WebView2 官方 Evergreen Bootstrapper —— Win10 部分版本 / Windows Server
// 没有预装 WebView2 Runtime，Electrobun 的窗口在这些机器上全白且只有 app.log 有
// ERROR，用户毫无感知。安装器（windows.nsi）检测到缺失时用它静默补装；构建机
// 离线下载失败只警告跳过 —— 安装器此时不嵌入文件，应用启动自检
// （src/bun/webview2-runtime.ts）会弹原生对话框引导用户手动安装兜底。
// fwlink 固定链接重定向到最新版 bootstrapper（微软官方文档口径；1.7MB 量级。
// 注意别换成 2124701 —— 那是 280MB 的 Evergreen 独立离线安装包，嵌入即撑爆
// Gitee 100MB 附件上限。已实测两者体积）。
const webview2Dest = join(payload, "Resources", "MicrosoftEdgeWebview2Setup.exe");
try {
  const res = await fetch("https://go.microsoft.com/fwlink/?linkid=2124703", {
    redirect: "follow",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const buf = Buffer.from(await res.arrayBuffer());
  if (buf.length < 512 * 1024) throw new Error(`体积异常：${buf.length} bytes`);
  if (buf[0] !== 0x4d || buf[1] !== 0x5a) throw new Error("不是 PE 可执行文件（缺 MZ 头）");
  writeFileSync(webview2Dest, buf);
  console.log(`[installer] ✓ WebView2 bootstrapper -> Resources/MicrosoftEdgeWebview2Setup.exe (${(buf.length / 1024 / 1024).toFixed(1)} MB)`);
} catch (e) {
  console.warn(
    `[installer] ⚠ WebView2 bootstrapper 下载失败（${e instanceof Error ? e.message : String(e)}），` +
      "本次安装包不含 WebView2 引导程序：缺失机器上将由应用启动自检弹窗引导手动安装。",
  );
}

// 3) 编译 NSIS
// 先把 SECURITY.txt 复制进 payload，安装时随包分发到安装目录（spec 5.5.1 规则1）
const securitySrc = join(studioRoot, "scripts", "installer", "SECURITY.txt");
if (existsSync(securitySrc)) {
  copyFileSync(securitySrc, join(payload, "SECURITY.txt"));
  console.log("[installer] 已嵌入 SECURITY.txt");
}

const r = spawnSync(
  makensis,
  [
    "-V2",
    `-DIDENTIFIER=${IDENTIFIER}`,
    `-DCHANNEL=${CHANNEL}`,
    `-DVERSION=${version}`,
    `-DPAYLOAD=${payload}`,
    `-DOUTFILE=${outfile}`,
    nsi,
  ],
  { stdio: "inherit", cwd: studioRoot },
);
if (r.status !== 0) {
  console.error(`[installer] makensis 失败，退出码 ${r.status}`);
  process.exit(r.status ?? 1);
}

// 4) 元数据一致性校验（spec 5.2 / design.md D-META）
console.log(
  `[installer] 校验发布者元数据一致性（期望 CompanyName = ${PUBLISHER.REGISTERED_PUBLISHER}）...`,
);
const metaCheck = verifyMetadataConsistency(payload, PUBLISHER.REGISTERED_PUBLISHER);
if (metaCheck.warning) console.warn(`[installer] ⚠ ${metaCheck.warning}`);
if (!metaCheck.ok) {
  console.error(`[installer] ✗ 元数据不一致（错误码 METADATA_INCONSISTENT）：`);
  for (const v of metaCheck.violations) {
    console.error(`    ${v.file}: CompanyName="${v.actual}" ≠ 期望 "${v.expected}"`);
  }
  process.exit(1);
}
console.log(`[installer] ✓ 元数据校验通过`);

// 5) 生成 SHA256SUMS.txt + signing-manifest.json（spec 5.5.1 规则3 + spec 4.3.3）
import { createHash } from "node:crypto";
function sha256File(filePath) {
  const buf = readFileSync(filePath);
  return createHash("sha256").update(buf).digest("hex");
}

const setupSha256 = sha256File(outfile);
const sumsPath = join(dirname(outfile), "SHA256SUMS.txt");
writeFileSync(sumsPath, `${setupSha256}  ${basename(outfile)}\n`, "utf8");
console.log(`[installer] SHA256SUMS.txt: ${setupSha256.slice(0, 16)}…`);

const manifest = {
  version,
  channel: CHANNEL,
  signTime: new Date().toISOString(),
  certSubject: "unsigned",
  files: [
    {
      path: basename(outfile),
      sha256: setupSha256,
      signCertSubject: "unsigned",
      verifyPassed: false,
    },
  ],
};
const manifestPath = join(dirname(outfile), "signing-manifest.json");
writeFileSync(manifestPath, JSON.stringify(manifest, null, 2), "utf8");
console.log(`[installer] signing-manifest.json: unsigned（零成本治理路径）`);

const sizeMb = (statSync(outfile).size / 1024 / 1024).toFixed(1);
console.log(`[installer] 完成：${outfile} (${sizeMb} MB)`);
