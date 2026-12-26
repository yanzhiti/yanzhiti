import type { ElectrobunConfig } from "electrobun";
import { copyFileSync, existsSync, mkdirSync, readdirSync, realpathSync, rmSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import pkg from "../../package.json";
import { nativePackagesFor } from "./src/shared/native-packages";
import { RELEASE_REPO } from "./src/shared/release";
// 身份单一事实来源：identifier 与任务栏 AUMID / 安装目录必须用同一个值。
// 校验见 scripts/verify-brand-identity.ts（CI 与发布前门禁会跑）。
import { APP_ID } from "./src/shared/app-identity";

// Electrobun 2.0 的配置由 Cottontail 内嵌 Bun 运行时加载，其 CWD 不一定是本项目目录。
// 所有文件系统访问都必须基于配置文件自身位置（import.meta.dir），不能依赖 CWD。
const PROJECT_DIR = import.meta.dir;

// CI builds without a signing certificate (secrets unset) must still package.
// ElectroBun skips codesign/notarization when codesign is false; local
// behavior is unchanged unless ELECTROBUN_NO_SIGN=1 is explicitly set.
const signForDistribution = process.env.ELECTROBUN_NO_SIGN !== "1";

// Electrobun builds for the host platform only, so the native runtime
// packages (sharp / @napi-rs/canvas) must match the machine doing the build
// — e.g. the CI runner — not the developer's Mac. 清单与它依赖的
// package.json optionalDependencies 声明见 src/shared/native-packages.ts。
const nativePackages = nativePackagesFor(process.platform, process.arch);

// libvips 的平台包会带上一个只在编译期有用的 glib 头文件目录
// （lib/glib-2.0/include/glibconfig.h）。它在 Linux 载荷里是 107 字符 —— 正好越过下面
// 的 100 字符上限，而运行时只加载 lib/libvips-cpp.so*（sharp 按包名解析后读该目录），
// 头文件没人读。打包前直接清掉，别让一个死文件把安装包顶爆。
for (const name of nativePackages) {
  if (!name.startsWith("@img/sharp-libvips")) continue;
  const devHeaders = join(PROJECT_DIR, "node_modules", name, "lib/glib-2.0");
  if (existsSync(devHeaders)) rmSync(devHeaders, { recursive: true, force: true });
}

const nativeCopy: Record<string, string> = {};
for (const name of nativePackages) {
  if (existsSync(join(PROJECT_DIR, "node_modules", name))) {
    // 目标放 app 根（Resources/app/node_modules/…）而不是 bun/ 下：两个位置都在
    // node 解析链上（从 bun/ 或 bun/node_modules/@napi-rs/canvas/ 往上找都会命中），
    // 但少一层目录能省 4 个字符 —— canvas 的 skia.<平台>.node 放在 bun/ 下会到 104
    // 字符，正好越过下面 assertPathsFitTar 的 100 字符上限。
    nativeCopy[`node_modules/${name}`] = `node_modules/${name}`;
  } else {
    // 这里只 warn 的话，会安安静静产出一个缺 binding 的载荷：包装得上、装完一启动就崩
    // （issue #4 —— Windows/Linux 载荷里没有 sharp 的 win32-x64 binding）。宁可让构建
    // 直接失败，也不要再发一个跑不起来的包。
    throw new Error(
      `[electrobun.config] 缺少平台原生包 ${name}（构建机 ${process.platform}-${process.arch}）。` +
        `它需要在 apps/studio/package.json 的 optionalDependencies 里声明并在构建机上 bun install 过，` +
        `否则载荷不会带上 sharp / @napi-rs/canvas 的原生 binding。`,
    );
  }
}

// tar 的 ustar 名字段只有 100 字节：条目名一旦超过 100 字符，写入器就改用 GNU
// long-name（typeflag 'L'）记录，而 Electrobun 的安装包解包器（Zig std.tar）读不了
// 这种条目，直接 `error: TarUnsupportedFileType` 中断整个安装。
// 这个坑已经踩过两次：issue #2 的三条 @fontsource 字体（104/108/109 字符），以及把
// 原生包打进载荷之后 @napi-rs/canvas-win32-x64-msvc/skia.win32-x64-msvc.node 的
// 104 字符（v0.0.8-canary.0 的 Windows 包就是这么发出去的）。
// 所以在构建期把载荷里每个文件的最终路径算一遍：超限直接让构建失败，而不是发一个
// 「下得下来、装不上去」的包。
const MAX_TAR_PATH = 100;
// bundle 目录名是 <app.name>-<channel>，取最长的渠道后缀（canary）保守计算。
// 这个名字必须与下面 app.name 是同一个值：写死别的名字会让这条校验按错误的前缀
// 长度计算（算长了偏保守，算短了就会漏放超限路径 —— 那正是要拦的情况）。
//
// 它同时也是路径预算的约束者：除 app.name 之外的固定后缀已占 90 个字符
// （"-canary/Resources/app/" + "node_modules/@napi-rs/canvas-win32-x64-msvc/" +
// "skia.win32-x64-msvc.node"），所以 app.name 最多 10 个字符。
// 产品显示名 "YANZHITI DESK"（13 字符，见 src/shared/brand.ts）只用于 UI 与窗口标题、
// 不参与任何文件路径，因此这里必须用短名，否则 Windows/Linux 打包会被下面的
// assertPathsFitTar 直接拦下（103 > 100）。
const APP_NAME = "YANZHITI";
const BUNDLE_ROOT = `${APP_NAME}-canary`;
const bundlePrefix =
  process.platform === "darwin"
    ? `${BUNDLE_ROOT}.app/Contents/Resources/app/`
    : `${BUNDLE_ROOT}/Resources/app/`;

function walkFiles(entry: string, seen = new Set<string>()): string[] {
  if (!existsSync(entry)) return [];
  const real = realpathSync(entry);
  if (seen.has(real)) return [];
  seen.add(real);
  if (!statSync(entry).isDirectory()) return [entry];
  return readdirSync(entry, { withFileTypes: true }).flatMap((d) =>
    walkFiles(join(entry, d.name), seen),
  );
}

function payloadPaths(copy: Record<string, string>): string[] {
  return Object.entries(copy).flatMap(([src, dest]) => {
    const absSrc = join(PROJECT_DIR, src);
    const files = walkFiles(absSrc);
    if (files.length === 0) return [];
    if (!statSync(absSrc).isDirectory()) return [`${bundlePrefix}${dest}`];
    return files.map((file) => `${bundlePrefix}${dest}/${relative(absSrc, file)}`);
  });
}

function assertPathsFitTar(copy: Record<string, string>) {
  const paths = payloadPaths(copy);
  const overlong = paths.filter((path) => path.length > MAX_TAR_PATH);
  const longest = paths.reduce((a, b) => (b.length > a.length ? b : a), "");
  if (overlong.length === 0) {
    // 余量提醒：Windows 侧现在最长的就是 canvas 的 skia.<平台>.node，正好贴着上限，
    // 依赖升级把文件名改长一点就会越界 —— 提前把余量打出来，别等到安装包发出去。
    if (longest.length > MAX_TAR_PATH - 5) {
      console.warn(
        `[electrobun.config] 载荷最长路径 ${longest.length}/${MAX_TAR_PATH} 字符，余量不足 5：\n  ${longest}`,
      );
    }
    return;
  }
  const detail = overlong
    .sort((a, b) => b.length - a.length)
    .slice(0, 5)
    .map((path) => `  ${path.length}  ${path}`)
    .join("\n");
  if (process.platform === "darwin") {
    // macOS 走 dmg 安装、不经过 tar 解包，历史上就一直带着超限路径（sharp 的 libvips
    // dylib 与头文件最长 ~127），这里先只告警，不把 macOS 构建一并拦死。
    console.warn(
      `[electrobun.config] 载荷里有 ${overlong.length} 条路径超过 ${MAX_TAR_PATH} 字符（macOS 走 dmg，暂不阻断）：\n${detail}`,
    );
    return;
  }
  throw new Error(
    `[electrobun.config] 载荷里有 ${overlong.length} 条路径超过 ${MAX_TAR_PATH} 字符，` +
      `自解包器（Zig std.tar）会拒绝解包并中断安装：\n${detail}\n` +
      `缩短办法：把资源换到更浅的目标目录，或收敛文件名（参考 src/shared/native-packages.ts 与字体输出命名）。`,
  );
}

/**
 * 更新说明（CHANGELOG.md）同步进构建目录。
 *
 * 用户更新完要能点开看「这次改了什么」，说明必须**跟着安装包走**（离线也要能看），
 * 唯一事实来源是仓库根的 CHANGELOG.md。但载荷里的路径只能落在 apps/studio 之内
 * （更新器按相对路径解包 / 校验），所以构建期先复制一份到 `.changelog/`，
 * 再由下面的 copy 表落到 `bun/CHANGELOG.md`（主进程以 import.meta.dir 同目录读取）。
 *
 * 源文件缺失直接抛错：宁可构建失败，也不要发一个用户点开只有「暂无更新说明」的包。
 * 这个副作用是幂等的，`electrobun dev` 同样会跑，源码运行时也能读到最新说明。
 */
const CHANGELOG_SOURCE = join(PROJECT_DIR, "../../CHANGELOG.md");
const CHANGELOG_STAGED = join(PROJECT_DIR, ".changelog", "CHANGELOG.md");
if (!existsSync(CHANGELOG_SOURCE)) {
  throw new Error(
    `[electrobun.config] 缺少仓库根 CHANGELOG.md（${CHANGELOG_SOURCE}）：` +
      `更新后的「更新内容」弹窗会显示为空，构建已中止。`,
  );
}
mkdirSync(dirname(CHANGELOG_STAGED), { recursive: true });
copyFileSync(CHANGELOG_SOURCE, CHANGELOG_STAGED);

const copy: Record<string, string> = {
  // Vite builds to dist/, we copy from there
  "dist/index.html": "views/mainview/index.html",
  // 灵动岛是独立入口（第二个 HTML），与主 UI 共用同一份 assets 目录。
  "dist/island.html": "views/mainview/island.html",
  // 宠物窗（岛宠一体 B6）独立入口：拖出白泽时的透明精灵窗，同套 assets。
  "dist/pet.html": "views/mainview/pet.html",
  // 挂载拖拽覆盖窗（拖出销毁）：ghost 跟随光标的透明穿透窗，同套 assets。
  "dist/mount-drag.html": "views/mainview/mount-drag.html",
  "dist/assets": "views/mainview/assets",
  // 品牌图标：主进程在运行时用 WM_SETICON 把它设成窗口图标（任务栏按钮取的是
  // 窗口自己的图标，没有才回退到 exe 资源里 Bun 自带的 IDI_MYICON 吉祥物）。
  // 打包后主进程被合成单个 Resources/main.js，import.meta.dir 变成 Resources/，
  // 所以图标要落在 Resources/app/icon.ico —— 与 src/bun/windows-identity.ts 的
  // resolveIconPath() 里的候选路径一致。
  "icon.ico": "icon.ico",
  // 系统托盘 logo（tray.ts 用 views:// 引用）：vite 只打包被 import 的资源，
  // 此 logo 没有前端 import（仅主进程 tray.ts 用 views:// 引用），不会进 dist/assets。
  // 漏复制 → native createTray 收到不存在的 image 路径，托盘静默失效（图标不显示、
  // 菜单不注册），用户失去从托盘唤醒窗口的入口。
  "src/mainview/assets/yanzhiti-desk-logo.png": "views/mainview/assets/yanzhiti-desk-logo.png",
  "node_modules/pdfjs-dist/legacy/build/pdf.worker.mjs": "bun/pdf.worker.mjs",
  // 更新说明：升级后首次启动的通知点开就读它（src/bun/changelog.ts 以
  // import.meta.dir 同目录相对路径解析）。漏了这一条 → 打包应用里弹窗永远空，
  // 而这恰恰是用户唯一能看到「改了什么」的地方。门禁见 src/bun/changelog-package.test.ts。
  ".changelog/CHANGELOG.md": "bun/CHANGELOG.md",
  "node_modules/@napi-rs/canvas": "bun/node_modules/@napi-rs/canvas",
  ...nativeCopy,
  "src/bun/db/migrations": "bun/db/migrations",
  "src/bun/db/device-migrations": "bun/db/device-migrations",
  "src/bun/prompt-library/seed": "bun/prompt-library/seed",
  // 内核完整性锁的基线（agent-kernel.ts 用 `join(import.meta.dir, ...)` 读）：漏打包 →
  // 打包后 json/基线双双读不到，verifyKernelIntact 恒 false（fail-closed），
  // 决策编排层把 bash/写文件一律 refuse —— 表现就是「连 echo 都被拦」。
  "src/bun/agent-kernel.json": "bun/agent-kernel.json",
  "src/bun/agent-kernel.sha256": "bun/agent-kernel.sha256",
  // 内置技能（含 yanzhiti-desk-doctor 排障技能）：启动时由 builtin-skills.ts 播种到中央技能库
  // （~/.agents/skills）。**必须**与 `src/bun/builtin-skills.ts` 的
  // `join(import.meta.dir, "builtin-skills")` 对齐 —— 打包后主进程被合成单个
  // `bun/index.js`，import.meta.dir 变成 `bun/`，所以这里是 `bun/builtin-skills`。
  "src/bun/builtin-skills": "bun/builtin-skills",
  // MLX 生图模型下载/校验脚本：mlx-gen.ts 以 import.meta.dir 同目录相对路径
  // 调用它；不打进 bundle 时主进程 spawpython 跑不到文件，python 以「文件
  // 不存在」退出（退出码 2），模型的 check/download 会全部误报失败。
  "src/bun/mlx-model.py": "bun/mlx-model.py",
  // 常驻生图 worker（模型加载一次、反复生成），同样以同目录相对路径调用。
  "src/bun/mlx-worker.py": "bun/mlx-worker.py",
  // Diffusers 跨平台本地生图（Windows / Linux / macOS，CUDA / XPU / CPU）。
  "src/bun/diffusers-model.py": "bun/diffusers-model.py",
  "src/bun/diffusers-worker.py": "bun/diffusers-worker.py",
  // 常驻 PaddleOCR worker（PP-OCRv6，本地模型目录加载）；主进程以
  // import.meta.dir 同目录相对路径 spawn，必须打进 bundle。
  "src/bun/ppocr-worker.py": "bun/ppocr-worker.py",
  // 背景移除 worker（rembg/u2net）：agent-rembg.ts 以 import.meta.dir 同目录
  // 相对路径 spawn，漏打包 → python 以「文件不存在」退出（退出码 2），抠图静默失败。
  "src/bun/rembg-worker.py": "bun/rembg-worker.py",
  // 人声分离 worker（demucs/torch）：demucs-engine.ts 以 import.meta.dir 同目录
  // 相对路径 spawn，漏打包 → python 以「文件不存在」退出（退出码 2），分离静默失败。
  "src/bun/demucs-worker.py": "bun/demucs-worker.py",
  // 常驻 Hy-SimulMT 音频同传 worker（AudioTower + llama-cpp-python LLM）；
  // simul-audio-pipeline.ts 以 import.meta.dir 同目录相对路径 spawn，漏打包 →
  // python 以「文件不存在」退出（退出码 2），音频直传模式静默失败。
  "src/bun/simul-audio-worker.py": "bun/simul-audio-worker.py",
  // 崩溃预测决策树（同传 LLM 重载策略），simul-audio-worker.py import，漏打包 →
  // worker 启动即 ImportError，音频直传模式全部失败。
  "src/bun/crash_predictor.py": "bun/crash_predictor.py",
  // 常驻 JEV 校准评估 worker（Skywork-Reward-V2，本地模型目录加载）：
  // jev-engine.ts 以 import.meta.dir 同目录相对路径 spawn，漏打包 →
  // python 以「文件不存在」退出（退出码 2），JEV 评估全部误报启动失败。
  "src/bun/jev-worker.py": "bun/jev-worker.py",
  // Pixelle-Video 本地视频后端 vendor 目录（worker.py + 裁剪后的 pixelle_video/
  // 包 + templates/ + workflows/ + bgm/ + config.yaml）：video-pixelle.ts 以
  // import.meta.dir 同目录相对路径 spawn worker.py，漏打包 → python 以
  // 「文件不存在」退出（退出码 2），pixelle 后端全部任务失败。目录级登记：
  // 新增/更新 vendor 文件自动包含，不会漏 copy（同 builtin-skills 模式）。
  // 载荷目录名必须是短名 "pxlite"：原名 "pixelle-lite" 会让
  // pixelle_video/services/api_services/*.py 在 canary 前缀下到 101 字符，
  // 越过 MAX_TAR_PATH（Zig std.tar 解不了超限条目，构建期 assertPathsFitTar
  // 直接拦）；"pxlite" 把最长路径压回 95。源码目录名保持 pixelle-lite 不变，
  // 运行时引用的落盘名见 video-pixelle.ts pixelleVendorDir()。
  "src/bun/pixelle-lite": "bun/pxlite",
  // Landlock 沙箱辅助程序的 C 源码（Linux）：landlock-helper.ts 以 import.meta.dir
  // 同目录相对路径现编它（首次使用时 cc 一次，产物缓存在数据目录）。
  // 漏了它 → Linux 上永远"没有编译器"降级，Landlock 后端形同不存在。
  "src/bun/yanzhiti-desk-landlock.c": "bun/yanzhiti-desk-landlock.c",
  // 独立 Watchdog 进程入口：watchdog-bridge.ts 以 import.meta.dir 同目录相对路径
  // spawn 它；漏打包 → 主进程启动时找不到脚本，外部监督形同不存在（仅记 warn 不阻断）。
  // watchdog.ts 以**源码**独立运行（bun 直接跑 TS），它 import ./paths、./app-log、
  // ./watchdog-stale-threshold-detector，app-log 又 import ./browser-policy（日志脱敏）、
  // ./log-memory-entries-detector、./paths —— 这些源文件必须一并 copy，否则子进程
  // import 失败以 code=1 退出，watchdog 每秒崩一次（见 app.log 历史告警），
  // bridge 每 10s 重试一次、永不停止的 spawn 循环。
  "src/bun/watchdog.ts": "bun/watchdog.ts",
  // B34 窗口 ex-style 外部修补 worker：island-native 的样式门禁在漂移时以
  // 独立进程 spawn 它（应用内 SetWindowLongPtrW 写 ex-style 被拒 err=87，
  // 外部进程写入实测有效）。漏打包 → spawn 找不到脚本，样式漂移永远修不了。
  "src/bun/window-style-worker.ts": "bun/window-style-worker.ts",
  // watchdog.ts 也 import ./console-host（启动即记录/脱离控制台），漏 copy 会让
  // 子进程 import 失败、以 code=1 反复重启，控制台防护形同不存在。
  "src/bun/console-host.ts": "bun/console-host.ts",
  "src/bun/paths.ts": "bun/paths.ts",
  "src/bun/app-log.ts": "bun/app-log.ts",
  "src/bun/browser-policy.ts": "bun/browser-policy.ts",
  "src/bun/log-memory-entries-detector.ts": "bun/log-memory-entries-detector.ts",
  "src/bun/watchdog-stale-threshold-detector.ts": "bun/watchdog-stale-threshold-detector.ts",
  // 提示词库内置素材（scripts/bundle-prompt-library-assets.ts 生成）：
  // 有则打进 webview，作为远程封面加载失败时的离线兜底。
  ...(existsSync(join(PROJECT_DIR, "dist/prompt-library"))
    ? { "dist/prompt-library": "views/mainview/prompt-library" }
    : {}),
};

assertPathsFitTar(copy);

export default {
  app: {
    // 短名（见文件上方 APP_NAME 的注释）：它是 bundle 目录名的一部分，受 100 字符限制。
    name: APP_NAME,
    // 03 重构线接管 02 线身份：identifier 必须与 02 线一致，否则 Electrobun Updater 的
    // manifest 校验（identifier === expected.identifier）会把对方拒之门外——已装的 02 线
    // 旧版本永远无法自动更新到 03 线。数据目录 = <appData>/<identifier>/<channel>，
    // 沿用 02 线目录（models/db/engines 升级后无缝继承）。
    // ⚠️ 不要在这里写字面量：它同时是任务栏 AUMID 与安装目录，写字面量就会和
    // src/shared/app-identity.ts 漂移，任务栏会重新显示 "Bun"。
    identifier: APP_ID,
    version: pkg.version,
  },
  runtime: {
    // 主窗口「关闭」现在是隐藏（灵动岛要能继续常驻），所以不能按「最后一个窗口关闭
    // 即退出」的默认语义走 —— 否则隐藏主窗口后进程会直接结束，岛也跟着消失。
    exitOnLastWindowClosed: false,
  },
  build: {
    // Electrobun 2.0 默认主进程运行时为 "cottontail"（新 JSC 运行时）；本项目主进程
    // 代码（src/bun/index.ts）基于 Bun API 编写，必须显式声明为 "bun"。
    mainProcess: "bun",
    bun: {
      // Bun 主进程入口（与 v1 相同路径，v2 默认值也是这个，显式写出便于排查）
      entrypoint: "src/bun/index.ts",
    },
    // 构建产物目录，相对项目根；实际产物在 <它>/<env>-<os>-<arch>/ 下（如 build/dev-win-x64）。
    // 默认就是 "build"，这里显式写出来只是为了留一个逃生开关：
    // Windows 上 build/ 里的 exe 很容易被外部进程占住（杀毒/索引服务扫描、IDE 的文件监视
    // 句柄、上一次进程被强杀后没释放的句柄都会），而 `electrobun dev` 的第一步就是
    // `rmSync(buildFolder, {recursive:true})`（electrobun/src/cli/index.ts:2003）——
    // 被占住就 EBUSY 直接中断，报错只有一句 rm 的堆栈，看不出真正原因。
    // 换一个目录即可立刻恢复，不必改代码、也不必重启系统：
    //   PowerShell:  $env:YANZHITI_BUILD_FOLDER='build-w'; bun run dev
    // 注意必须是**相对目录名**：这个值会被 join(projectRoot, …, platformPrefix)，绝对路径会被拼坏。
    buildFolder: process.env.YANZHITI_BUILD_FOLDER || "build",
    copy,
    // Ignore Vite output in watch mode — HMR handles view rebuilds separately.
    // `build/**` 同样必须忽略：它是**产物目录**，不是源码 —— Agent 运行时会在
    // `build/<platform>/<app>/bin/<dataDir>/` 下写 tool-output spill、快照仓库、
    // SQLite WAL、日志等文件，这些写入若被 watch 捕获会触发整次重建并杀掉正在
    // 运行的应用（表现为主进程 exit 130、agentRun 流 ECONNRESET），且杀人于无形
    // —— app.log 里不会有任何错误条目，因为进程是被 watch 直接 SIGINT 的。
    watchIgnore: ["dist/**", "build/**"],
    mac: {
      icons: "icon.iconset",
      bundleCEF: false,
      codesign: signForDistribution,
      notarize: signForDistribution,
      entitlements: {
        // Microphone access (voice recording for ASR). Electrobun maps this
        // entitlement to NSMicrophoneUsageDescription in the generated Info.plist.
        "com.apple.security.device.audio-input":
          "YANZHITI DESK needs microphone access for voice input and real-time speech-to-text.",
      },
    },
    linux: {
      bundleCEF: false,
      icon: "icon-linux.png",
    },
    win: {
      // 图标来源：icon.ico（make-icons.mjs 产出，16/32/48/64/128/256 六帧）。
      //
      // **这个键必须配**，否则 Hutch 走「默认应用图标」，任务栏 / 桌面快捷方式
      // / 安装器全是 Electrobun 自己的图标。
      //
      // 注意它与 stamp-brand.mjs 的分工（别两边都嵌）：
      //   - 本键负责**图标**（Hutch 嵌进打包出来的 exe / 安装器）。
      //   - stamp-brand.mjs 只负责**版本资源**（ProductName/FileDescription/…），
      //     它已经不再用 rcedit 传 --set-icon —— 两个工具都去写 RT_ICON 段会
      //     互相踩（Hutch 的资源写入路径与 rcedit 不同，历史上撞出过
      //     EndResourceUpdateFailed，导致 dev 直接退出）。
      //
      // 任务栏上显示的名字另有来源：Windows 按 **AppUserModelID** 分组，
      // 没有 AUMID 时会拿 exe 文件名当组名 —— 打包产物叫 `bin/bun.exe`，
      // 于是任务栏显示 "Bun"。AUMID 在主进程启动时注册
      // （src/bun/windows-identity.ts），与本键无关。
      icon: "icon.ico",
      bundleCEF: false,
    },
  },
  release: {
    // 与更新检查同源（src/shared/release.ts 的 RELEASE_REPO）：换仓库时只改那一处。
    // Gitee raw 对大文件强制登录（匿名 403），更新器产物必须走固定 tag `stable`
    // 的 Release 附件：gitee.com/{owner}/{repo}/releases/download/{tag}/{file}，
    // 302 重定向到签名 CDN 地址（HTTP 客户端默认跟随重定向，匿名可下）。
    // release.mjs 每次发布时对该 Release 删旧附件再传新附件。
    // Electrobun Updater 会拼接 baseUrl + /{platformPrefix}-update.json 等
    baseUrl: `https://gitee.com/${RELEASE_REPO}/releases/download/stable`,
    // 首次发布没有上一版 hash 可 diff，跳过 patch 生成。
    generatePatch: false,
  },
} satisfies ElectrobunConfig;
