// 发布矩阵：平台 × 通道的**唯一真源**。release.mjs / build-installer.mjs /
// GitHub Actions / Jenkinsfile 的平台与产物命名都必须从这里派生，谁也不许再
// 自己写一份映射 —— 散落的硬编码（CHANNEL="stable"、PLATFORM="win-x64"）正是
// canary 发不出去、mac/linux 没有更新器产物的根因。
//
// 平台支持边界（由 Electrobun 构建器 hutch 决定，不是我们选的）：
//   windows-x64 / macos-arm64 / linux-x64 / linux-arm64
//   —— hutch 的 releasedPlatforms 没有 darwin-x64，Intel Mac 无法构建。

export const CHANNELS = ["stable", "canary", "dev"];

/** 发布到 GitCode releases/（更新器读取）的通道；dev 只在本地构建验证。 */
export const PUBLISHABLE_CHANNELS = ["stable", "canary"];

/**
 * 支持的目标平台。os/arch 与 Electrobun 产物目录名（{env}-{os}-{arch}）一致。
 * `runner` 是 GitHub Actions 的 runs-on 值；`ghName` 是 GitHub 平台惯称。
 *
 * ⚠️ os 取值必须与客户端 Updater 的请求命名逐字节一致 —— 已装应用运行时
 * （.hutch/devkit shared/naming.ts，打进了每个 app 的 index.js）：
 *   OS = win32→"win" | darwin→"macos" | linux→"linux"，ARCH = x64|arm64，
 *   updateInfoUrl = `${baseUrl}/${channel}-${os}-${arch}-update.json?...`
 * 即 mac 的 update.json 必须叫 stable-macos-arm64-update.json —— 叫
 * mac-arm64 的话 mac 客户端永远 404（2026-10-26 从已装 0.1.2 包实锤）。
 */
export const SUPPORTED_PLATFORMS = [
  { os: "win", arch: "x64", runner: "windows-latest", ghName: "windows-x64" },
  { os: "macos", arch: "arm64", runner: "macos-14", ghName: "macos-arm64" },
  { os: "linux", arch: "x64", runner: "ubuntu-latest", ghName: "linux-x64" },
  { os: "linux", arch: "arm64", runner: "ubuntu-24.04-arm", ghName: "linux-arm64" },
];

/** 当前构建机的目标平台（Electrobun 仅为宿主平台打包）。未知组合直接抛错。 */
export function hostPlatform() {
  const os =
    process.platform === "win32" ? "win" : process.platform === "darwin" ? "macos" : "linux";
  const found = SUPPORTED_PLATFORMS.find((p) => p.os === os && p.arch === process.arch);
  if (!found) {
    throw new Error(
      `构建平台 ${process.platform}-${process.arch} 不在受支持列表里` +
        `（win-x64 / macos-arm64 / linux-x64 / linux-arm64）。`,
    );
  }
  return found;
}

/** Electrobun 产物目录名后缀，如 `stable-win-x64`。 */
export function buildDirSuffix(channel, platform) {
  return `${channel}-${platform.os}-${platform.arch}`;
}

/** 更新器元数据文件名（GitCode releases/ 里 Updater 拼接的 URL 就是它）。 */
export function updaterJsonName(channel, platform) {
  return `${buildDirSuffix(channel, platform)}-update.json`;
}

/** 更新器载荷文件名。 */
export function payloadName(channel, platform) {
  return `${buildDirSuffix(channel, platform)}-YANZHITI.tar.zst`;
}

/**
 * Windows NSIS 安装包文件名（面向人类下载，更新器不读它）。
 * stable 保持历史名 YANZHITI-Setup.exe（README / 既有下载链接指向它）；
 * 其他通道带 {channel}- 前缀 —— 双通道同机发布时同名会互相覆盖。
 */
export function installerExeName(channel) {
  return channel === "stable" ? "YANZHITI-Setup.exe" : `${channel}-YANZHITI-Setup.exe`;
}

/**
 * Electrobun 自解压安装包（面向人类下载；Windows 是 zip、macOS 是 dmg、
 * Linux 是 Setup.tar.gz）。Electrobun 在 artifacts/ 里的原始名不带通道
 * （`win-x64-YANZHITI-Setup.zip` / `macos-arm64-YANZHITI.dmg` /
 * `linux-x64-YANZHITI-Setup.tar.gz`，平台称谓还不统一），所以收集时不按
 * 精确名匹配，按扩展名 glob；进 releases/ 时统一改名带 {suffix}- 前缀，
 * 双通道同发互不覆盖。返回 [源文件匹配模式, 目标文件名]。
 */
export function selfExtractorNames(channel, platform) {
  const suffix = buildDirSuffix(channel, platform);
  return [
    ["*-YANZHITI-Setup.zip", `${suffix}-YANZHITI-Setup.zip`],
    ["*-YANZHITI.dmg", `${suffix}-YANZHITI.dmg`],
    ["*-YANZHITI-Setup.tar.gz", `${suffix}-YANZHITI-Setup.tar.gz`],
  ];
}

/**
 * 需要同步挂到固定 tag Release（删旧传新）的"固定最新版链接"安装包文件名
 * （releases/ 中的目标名，与版本 Release 附件同名）。官网/README 引用固定 URL
 * `releases/download/stable/<文件名>`，每次发布必须更新该附件，否则官网永远
 * 指向旧版。非 stable 通道返回 null —— 固定链接只服务 stable，双通道不能互相
 * 覆盖固定链接。规范见 ./release-stable-installer.spec.md。
 */
export function fixedInstallerName(channel, platform) {
  if (channel !== "stable") return null;
  if (platform.os === "win") return installerExeName("stable");
  const suffix = buildDirSuffix("stable", platform);
  // macOS 的自解压格式是 dmg，Linux 是 Setup.tar.gz（命名与 selfExtractorNames 同源）
  return platform.os === "macos" ? `${suffix}-YANZHITI.dmg` : `${suffix}-YANZHITI-Setup.tar.gz`;
}

/** 校验通道参数；错值给出全部可选项。 */
export function assertChannel(channel) {
  if (!CHANNELS.includes(channel)) {
    throw new Error(`未知通道 "${channel}"，可选：${CHANNELS.join(" / ")}。`);
  }
  return channel;
}
