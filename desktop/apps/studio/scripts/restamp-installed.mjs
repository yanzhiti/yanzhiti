/**
 * 直接给「已安装」的 YANZHITI DESK 重新打上当前 icon.ico 的钻石图标 + 版本资源。
 *
 * 适用场景：stamp-brand.mjs 只覆盖 node_modules 源拷贝和仓库内 build 产物，
 * 永远碰不到 %LOCALAPPDATA%\com.xze.yanzhitidesk 里那份真正在跑的 exe。
 * 当安装器换 bun / 装完之后图标对不上（典型症状：小图标是钻石、大图标还是旧的），
 * 跑本脚本即可就地「改回图标」，不必重装安装器。
 *
 * 用法：node scripts/restamp-installed.mjs
 */
import { existsSync, copyFileSync, mkdirSync, readFileSync, readdirSync } from "node:fs";
import { join, dirname, basename } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

/** 从 .ico 抽出各帧原始 PNG/BMP 字节（用于打标后校验 256 帧是否嵌入）。 */
function extractIcoFrames(icoPath) {
  const d = readFileSync(icoPath);
  if (d.length < 6 || d[0] !== 0x00 || d[1] !== 0x00 || d[2] !== 0x01 || d[3] !== 0x00) {
    return [];
  }
  const n = d.readUInt16LE(4);
  const out = [];
  let off = 6;
  for (let i = 0; i < n; i++) {
    const size = d.readUInt32LE(off + 8);
    const offset = d.readUInt32LE(off + 12);
    out.push(d.subarray(offset, offset + size));
    off += 16;
  }
  return out;
}

const scriptDir = dirname(fileURLToPath(import.meta.url));
const studio = join(scriptDir, ".."); // apps/studio
const monorepo = join(scriptDir, "..", "..", ".."); // 仓库根（脚本在 apps/studio/scripts 下，需上三级）
const appData = process.env.LOCALAPPDATA || join(process.env.USERPROFILE, "AppData", "Local");
const installedRoot = join(appData, "com.xze.yanzhitidesk", "stable");

if (process.platform !== "win32") {
  console.log("[restamp-installed] 非 Windows，跳过。");
  process.exit(0);
}

// ── 找 rcedit（electrobun 的间接依赖，装在 node_modules/.bun 下）──
function findRcedit() {
  const store = join(monorepo, "node_modules", ".bun");
  if (existsSync(store)) {
    for (const e of readdirSync(store)) {
      if (!e.startsWith("rcedit@")) continue;
      const p = join(store, e, "node_modules", "rcedit", "bin", "rcedit-x64.exe");
      if (existsSync(p)) return p;
    }
  }
  const fallback = join(monorepo, "node_modules", "rcedit", "bin", "rcedit-x64.exe");
  return existsSync(fallback) ? fallback : null;
}

const rcedit = findRcedit();
if (!rcedit) {
  console.error("[restamp-installed] 找不到 rcedit，先 bun install。");
  process.exit(1);
}

// 版本 / 品牌，与 stamp-brand.mjs 保持一致
const pkg = JSON.parse(readFileSync(join(monorepo, "package.json"), "utf8"));
const parts = String(pkg.version ?? "")
  .split(".")
  .map((n) => Number.parseInt(n, 10) || 0);
const fileVersion = [parts[0] ?? 0, parts[1] ?? 0, parts[2] ?? 0, parts[3] ?? 0].join(".");
const STRINGS = {
  CompanyName: "XINGZIER",
  ProductName: "YANZHITI DESK",
  FileDescription: "YANZHITI DESK",
  LegalCopyright: "Copyright (c) 2026 XINGZIER - LML",
};

const iconPath = join(studio, "icon.ico");
if (!existsSync(iconPath)) {
  console.error("[restamp-installed] 找不到 icon.ico，先 bun run make-icons。");
  process.exit(1);
}

// 待打标目标：已安装 app 的 bin + 卸载程序
const targets = [
  join(installedRoot, "app", "bin", "bun.exe"),
  join(installedRoot, "app", "bin", "launcher.exe"),
  join(installedRoot, "Uninstall YANZHITI DESK.exe"),
].filter(existsSync);

if (targets.length === 0) {
  console.log(
    `[restamp-installed] 在 ${installedRoot} 没找到已安装的 exe（可能没装 stable，或路径变了）。`,
  );
  process.exit(0);
}

// 备份（覆盖前先归档，符合项目约定）
const trash = join(monorepo, ".trash", "2026-10-11", "installed-app");
mkdirSync(trash, { recursive: true });

// 当前 icon 的 256 帧指纹，用于打标后校验
const frames = extractIcoFrames(iconPath);
const primarySig = frames.length ? frames[frames.length - 1].slice(0, 96) : null;

let ok = 0;
let fail = 0;
for (const exe of targets) {
  const backup = join(trash, basename(exe));
  try {
    copyFileSync(exe, backup);
  } catch {
    /* 备份失败不阻断打标 */
  }

  const proc = spawnSync(rcedit, [
    exe,
    "--set-icon",
    iconPath,
    ...Object.entries(STRINGS).flatMap(([k, v]) => ["--set-version-string", k, v]),
    "--set-file-version",
    fileVersion,
    "--set-product-version",
    fileVersion,
  ]);

  if (proc.exitCode !== 0) {
    fail += 1;
    console.warn(
      `[restamp-installed] ✗ ${basename(exe)}：${proc.stderr.toString().trim() || `退出码 ${proc.exitCode}`}`,
    );
    continue;
  }

  // 校验：打完标后 exe 里应含当前 icon 的 256 帧
  let embedded = "未知";
  if (primarySig) {
    const data = readFileSync(exe);
    embedded = data.includes(primarySig) ? "钻石(全尺寸)" : "⚠ 256帧未命中";
  }
  ok += 1;
  console.log(`[restamp-installed] ✓ ${basename(exe)}  嵌入图标=${embedded}  备份=${backup}`);
}

console.log(
  `\n[restamp-installed] 完成：成功 ${ok}，失败 ${fail}。如桌面/开始菜单仍显示旧图标，刷新 Windows 图标缓存：\n` +
    `  ie4uinit.exe -show   （或在任务管理器重启 Windows 资源管理器）`,
);
