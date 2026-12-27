/**
 * 给 Windows 可执行文件写入品牌版本资源（CompanyName / ProductName / FileDescription /
 * LegalCopyright / 版本号），让系统级弹窗与属性页显示 YANZHITI DESK · XINGZIER。
 *
 * 为什么非做不可：
 * Windows 的防火墙「是否允许通过防火墙」、UAC、SmartScreen、以及文件属性→详细信息，
 * 读的都是 exe 的 VERSIONINFO 资源，**不是**我们代码里的显示名。而这个应用的主进程跑在
 * Electrobun 打包出来的 Bun 运行时上（`<bundle>/bin/bun.exe`），它的版本资源写着
 * `CompanyName=Oven` / `ProductName=Bun` —— 于是防火墙弹窗里出现的是 **Bun / Oven**，
 * 用户根本认不出这是自己的应用。防火墙规则还按 exe **路径**记忆，所以每次改 bundle 名
 * （早期名称 → XINGZIER → YANZHITI）都会被当成一个新程序重新弹一次。
 *
 * 为什么打在源头拷贝上：
 * Electrobun 每次构建（含 `dev --watch` 的每次重建）都会 rmSync 掉 build 目录、再从
 * 源拷贝把 `bun.exe` / `launcher.exe` 复制进新 bundle。所以只给 build 目录里的成品打标，
 * 下次重建就白打了；**给源头打好标，之后所有构建自动继承**，dev 也不例外。
 * 源头在哪取决于 Electrobun 版本（见 collectTargets ⓪/①）：
 *   - 1.x：`node_modules/electrobun/dist-win-x64 等`（`bun install` 会重置 node_modules，
 *     所以本脚本挂在 dev / build 系列脚本的最前面，重装依赖后跑任意一个即自动恢复）。
 *   - 2.x：Hutch 首次使用时下载到 `~/.hutch/toolchains/bun/<版本>/windows-<arch>/bun.exe`
 *     与 `~/.hutch/releases/electrobun/<版本>/windows-<arch>/launcher.exe` —— 这是本机
 *     实际生效的源头（2.0 的 npm 包不再携带 dist-win-*，① 目标恒为空）。
 *
 * 顺带说明：图标**不再**由本脚本嵌入。
 * Electrobun 2.x 的图标有官方配置键 `build.win.icon`（见 electrobun.config.ts），
 * 由 Hutch 在打包时嵌进 exe / 安装器 / 桌面快捷方式。两个工具都去写 PE 的
 * RT_ICON 段会互相踩 —— Hutch 的资源写入路径与 rcedit 不同，历史上撞出过
 * EndResourceUpdateFailed（致命，dev 直接退出）。所以分工是：
 *   - 图标  → Hutch（build.win.icon）
 *   - 版本资源 → 本脚本（rcedit --set-version-string）
 *
 * 另外注意：**版本资源管不到任务栏的名字**。Windows 任务栏按
 * AppUserModelID 分组，没注册 AUMID 时它取 exe 的文件名当组名 ——
 * 打包产物叫 `bin/bun.exe`，于是任务栏显示 "Bun"。AUMID 的注册在
 * src/bun/windows-identity.ts 里做，与本脚本无关。
 *
 * 用法：bun run stamp-brand
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { APP_DISPLAY_NAME, COMPANY_NAME } from "./src/shared/brand.ts";

const studio = dirname(fileURLToPath(import.meta.url));
const monorepo = join(studio, "..", "..");

// Windows 专属：其它平台上没有 PE 资源可写。直接跳过（构建脚本链上不能因此失败）。
if (process.platform !== "win32") {
  console.log("[stamp-brand] 非 Windows，跳过。");
  process.exit(0);
}

/** rcedit 不是本仓库的直接依赖（它是 electrobun 的），所以按 bun 的安装目录去找。 */
function findRcedit() {
  const found = [];
  const store = join(monorepo, "node_modules", ".bun");
  if (existsSync(store)) {
    for (const entry of readdirSync(store)) {
      if (entry.startsWith("rcedit@")) {
        found.push(join(store, entry, "node_modules", "rcedit", "bin", "rcedit-x64.exe"));
      }
    }
  }
  found.push(join(monorepo, "node_modules", "rcedit", "bin", "rcedit-x64.exe"));
  found.push(join(studio, "node_modules", "rcedit", "bin", "rcedit-x64.exe"));
  return found.find((p) => existsSync(p)) ?? null;
}

const rcedit = findRcedit();
if (!rcedit) {
  console.error(
    "[stamp-brand] 找不到 rcedit（应在 node_modules/.bun/rcedit@*/node_modules/rcedit/bin/）。" +
      "它随 electrobun 一起安装，先跑一次 bun install。",
  );
  process.exit(1);
}

// 版本取自**根** package.json：apps/studio 那份没有 version 字段，应用版本来自 monorepo 根
// （electrobun.config.ts 的 `app.version` 也是读根那份，两边必须同源）。
// 用 readFileSync 读而不是 `import pkg from "../../package.json"`：.mjs 里导入 JSON 拿到的
// 包装结构在 Bun / Node 之间不一致，直接读文本解析没有这层歧义。
const pkg = JSON.parse(readFileSync(join(monorepo, "package.json"), "utf8"));

/** 版本号补成 PE 要求的四段（0.0.10 → 0.0.10.0）。 */
const parts = String(pkg.version ?? "")
  .split(".")
  .map((n) => Number.parseInt(n, 10) || 0);
const fileVersion = [parts[0] ?? 0, parts[1] ?? 0, parts[2] ?? 0, parts[3] ?? 0].join(".");

const STRINGS = {
  CompanyName: COMPANY_NAME,
  ProductName: APP_DISPLAY_NAME,
  FileDescription: APP_DISPLAY_NAME,
  // Windows 自身的惯例写法，避免 © / · 这类字符在某些系统弹窗里变方块。
  LegalCopyright: `Copyright (c) 2026 ${COMPANY_NAME} - LML`,
};

/**
 * 图标来源的体检：icon.ico 由 make-icons.mjs 产出、由 Hutch 经 build.win.icon
 * 嵌入。这里只检查它在不在 —— 缺了会让打包产物顶着默认图标，而 build 阶段
 * 不一定报得了错，早点提醒。
 */
const iconPath = join(studio, "icon.ico");
if (!existsSync(iconPath)) {
  console.warn(
    "[stamp-brand] 未找到 icon.ico，打包产物将没有品牌图标（先跑 bun run make-icons）。",
  );
}
/** 收集目标：electrobun 的源拷贝（会被复制进每个 bundle）+ 已经构建好的 bundle 成品。 */
function collectTargets() {
  const targets = [];

  // ⓪ Hutch 布局的源拷贝（Electrobun 2.x）：bundle 里的 bun.exe / launcher.exe
  // 不再来自 node_modules/electrobun/dist-win-*（2.0 的 npm 包根本不带这个目录，
  // 老的 ① 目标永远为空、打标从未生效），而是 Hutch 首次使用时下载到本机的：
  //   <hutchHome>/toolchains/bun/<版本>/windows-<arch>/bun.exe   —— 每次构建复制进 bundle
  //   <hutchHome>/releases/electrobun/<版本>/windows-<arch>/launcher.exe
  // 其中 toolchains/bun/1.4.0/windows-x64/bun.exe 的版本资源就是
  // ProductName=Bun / FileDescription=Bun —— 任务栏图标（Bun 小人脸）和
  // 「Bun」名称都是从这来的。给它打好标，之后所有构建（含 dev）自动继承。
  // Hutch 的 state/store.json 不记录 exe 哈希（只有 .hutch-toolchain 版本标记），
  // 改资源不会触发重新下载；HUTCH_HOME / DASH_HOME 重定向时同样要能找到。
  const hutchHome = process.env.HUTCH_HOME || process.env.DASH_HOME || join(homedir(), ".hutch");
  // 目录名形如 windows-x64 / windows-arm64（toolchains 侧）——按前缀匹配，不写死架构。
  for (const [sub, names] of [
    ["toolchains/bun", ["bun.exe"]],
    ["releases/electrobun", ["bun.exe", "launcher.exe"]],
  ]) {
    const base = join(hutchHome, sub);
    if (!existsSync(base)) continue;
    for (const version of readdirSync(base, { withFileTypes: true })) {
      if (!version.isDirectory()) continue;
      for (const platform of readdirSync(join(base, version.name), { withFileTypes: true })) {
        if (!platform.isDirectory() || !platform.name.startsWith("windows-")) continue;
        for (const name of names) {
          const p = join(base, version.name, platform.name, name);
          if (existsSync(p)) targets.push({ path: p, from: `hutch/${sub}/${version.name}` });
        }
      }
    }
  }

  // ① 源拷贝：按后缀匹配 dist-win-x64 / dist-win-arm64，不写死架构。
  // （Electrobun 1.x 布局；2.x 的 npm 包不再携带，保留是为兼容降级场景。）
  const electrobunDir = join(studio, "node_modules", "electrobun");
  if (existsSync(electrobunDir)) {
    for (const entry of readdirSync(electrobunDir)) {
      if (!entry.startsWith("dist-win-")) continue;
      for (const name of ["bun.exe", "launcher.exe"]) {
        const p = join(electrobunDir, entry, name);
        if (existsSync(p)) targets.push({ path: p, from: `electrobun/${entry}` });
      }
    }
  }

  // ② 已构建的成品：不重建也能立刻改过来（先给用户眼前这个 bundle 打上）。
  // 顶层目录按 build* 前缀匹配而不是写死 "build"：构建目录可由 YANZHITI_BUILD_FOLDER 改
  // （见 electrobun.config.ts），改到 build-w 之类时这里要能跟上。
  for (const root of readdirSync(studio, { withFileTypes: true })) {
    if (!root.isDirectory() || !root.name.startsWith("build")) continue;
    const buildRoot = join(studio, root.name);
    for (const env of readdirSync(buildRoot, { withFileTypes: true })) {
      if (!env.isDirectory() || !env.name.endsWith("-win-x64")) continue;
      for (const bundle of readdirSync(join(buildRoot, env.name), { withFileTypes: true })) {
        if (!bundle.isDirectory()) continue;
        for (const name of ["bun.exe", "launcher.exe"]) {
          const p = join(buildRoot, env.name, bundle.name, "bin", name);
          if (existsSync(p))
            targets.push({ path: p, from: `${root.name}/${env.name}/${bundle.name}` });
        }
      }
    }
  }

  return targets;
}

const targets = collectTargets();
if (targets.length === 0) {
  console.log("[stamp-brand] 没有可打标的目标（尚未构建过 Windows 产物）。");
  process.exit(0);
}

let stamped = 0;
let failed = 0;

for (const { path, from } of targets) {
  const proc = Bun.spawnSync([
    rcedit,
    path,
    // 只写版本资源，不写图标 —— 图标由 Hutch 经 build.win.icon 负责
    // （两个工具都写 RT_ICON 段会互相踩，见文件头说明）。
    ...Object.entries(STRINGS).flatMap(([key, value]) => ["--set-version-string", key, value]),
    "--set-file-version",
    fileVersion,
    "--set-product-version",
    fileVersion,
  ]);

  if (proc.exitCode === 0) {
    stamped += 1;
    console.log(`[stamp-brand] ✓ ${from}/${path.split(/[\\/]/).pop()}`);
  } else {
    failed += 1;
    // 最常见的失败是被占用（应用正跑着，bun.exe/launcher.exe 有句柄）：不算致命，
    // 下次构建会重新复制源拷贝，源拷贝本身已打好标。
    console.warn(
      `[stamp-brand] ✗ ${from}/${path.split(/[\\/]/).pop()}：` +
        `${proc.stderr.toString().trim() || `退出码 ${proc.exitCode}`}`,
    );
  }
}

console.log(
  `[stamp-brand] ${APP_DISPLAY_NAME} · ${COMPANY_NAME} · v${fileVersion} —— 成功 ${stamped}，失败 ${failed}。`,
);
