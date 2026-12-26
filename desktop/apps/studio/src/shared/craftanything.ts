// ---------------------------------------------------------------------------
// Craft Anything 集成：主进程（bun）与 webview 共享的类型 / 常量。
// 禁止 import electrobun（本文件被两端引用）。
//
// 事实来源：docs/craft-anything-integration-plan.md §2 的 Phase 0 实跑取证
// （2026-11-10，Windows x64，v0.6.0 portable）。参数与工具数都是实测值，
// 不要凭 README 推断改动这里的常量 —— 升级版本时先重跑探针。
// ---------------------------------------------------------------------------

/** 锁定的上游版本 tag。升级时改这里，并同步 CRAFT_ANYTHING_ASSET_VERSION。 */
export const CRAFT_ANYTHING_VERSION = "0.6.0";
export const CRAFT_ANYTHING_TAG = "v0.6.0";
export const CRAFT_ANYTHING_REPO = "storytold/craft-anything";

/** MCP server 在 mcp_servers 表里的固定 name（slug 后作为工具前缀）。 */
export const CRAFT_ANYTHING_SERVER_NAME = "craft_anything";

/** 会话项目目录（相对 dataDir）：evidence / journal / 报告都落在这里。 */
export const CRAFT_ANYTHING_PROJECT_DIR = "craft-anything/session.cany";
/** 托管二进制目录（相对 dataDir）。 */
export const CRAFT_ANYTHING_INSTALL_DIR = "craft-anything/bin";
/** 下载落盘目录（相对 dataDir）。 */
export const CRAFT_ANYTHING_DOWNLOAD_DIR = "craft-anything/downloads";

/** GitHub releases 上的校验清单文件名（含每个资产的 sha256）。 */
export const CRAFT_ANYTHING_SUMS_ASSET = "SHA256SUMS.txt";

/** 各平台 CLI 可执行文件名。 */
export const CRAFT_ANYTHING_CLI_NAME =
  typeof process !== "undefined" && process.platform === "win32"
    ? "craft-anything-cli.exe"
    : "craft-anything-cli";

// ---------------------------------------------------------------------------
// 平台资产映射
// ---------------------------------------------------------------------------

export type CraftAnythingPlatform = "win32" | "darwin" | "linux";
export type CraftAnythingArch = "x64" | "arm64";

export interface CraftAnythingAsset {
  /** 下载文件名（不含目录）。 */
  name: string;
  /** 解包方式：zip 用 unzip，tar.gz 用 tar。 */
  kind: "zip" | "targz";
  /** 解包后 CLI 相对归档根目录的路径（null = 归档内平铺，按文件名找）。 */
  cliInArchive: string | null;
}

/**
 * 资产选择策略：
 * - Windows 用 portable zip（含 CLI + GUI + 许可文件，免安装器 / 免 UAC）；
 * - macOS 用官方单独的 CLI zip（26 MB，比 128 MB 的 dmg 小得多）；
 * - Linux 用 tar.gz（比 AppImage 好解包，也不依赖 FUSE）。
 *
 * 每个平台的归档都自带 LICENSE-MIT / LICENSE-APACHE / NOTICE / OFL-*.txt，
 * 再分发时必须一并保留（见 docs/licences.md）。
 */
export function craftAnythingAsset(
  platform: string = typeof process !== "undefined" ? process.platform : "win32",
  arch: string = typeof process !== "undefined" ? process.arch : "x64",
): CraftAnythingAsset | null {
  const a =
    arch === "arm64"
      ? "arm64"
      : arch === "x64" || arch === "x86_64" || arch === "amd64"
        ? "x64"
        : null;
  if (!a) return null;
  const v = CRAFT_ANYTHING_VERSION;
  switch (platform) {
    case "win32":
      return {
        name: `craft-anything-${v}-windows-${a}-portable.zip`,
        kind: "zip",
        cliInArchive: `craft-anything-${v}-windows-${a}-portable/craft-anything-cli.exe`,
      };
    case "darwin":
      // macOS 只有 universal 包；CLI 单独打包，归档内平铺
      return {
        name: `craft-anything-cli-${v}-macos-universal.zip`,
        kind: "zip",
        cliInArchive: null,
      };
    case "linux": {
      const suffix = a === "arm64" ? "aarch64" : "x86_64";
      return {
        name: `craft-anything-${v}-linux-${suffix}.tar.gz`,
        kind: "targz",
        cliInArchive: null,
      };
    }
    default:
      return null;
  }
}

/**
 * 下载源候选（按优先级）：GitHub 直连 → 两个国内镜像。
 * 沙箱 / 部分网络下 GitHub 直连会被 TLS 掐断，镜像是必需而非可选。
 * 与 solidcraft-download.ts 的 `githubAssetUrls` 惯例一致。
 */
export function craftAnythingAssetUrls(asset: string): string[] {
  const tag = CRAFT_ANYTHING_TAG;
  const gh = `https://github.com/${CRAFT_ANYTHING_REPO}/releases/download/${tag}/${asset}`;
  return [gh, `https://gh-proxy.com/${gh}`, `https://ghfast.top/${gh}`];
}

export function craftAnythingSumsUrls(): string[] {
  return craftAnythingAssetUrls(CRAFT_ANYTHING_SUMS_ASSET);
}

// ---------------------------------------------------------------------------
// 运行档位（映射到 craft-anything-cli mcp 的启动参数）
// ---------------------------------------------------------------------------

/**
 * - inspect：v1 默认。`--deep --restricted` 实测 36 工具，含 core_target_open，
 *   无 Frida/ADB/GDB、无 web/capture、无 device-acting、无资产生成。
 *   `--deep` 在这里仅表示「允许读取目标本体」；分析本地文件必须用它，
 *   因为 Clean room 下引擎会硬拒绝 core_target_open（实测）。
 * - clean-room：仅网站访客可见外观捕获场景；分析本地文件不可用。
 * - full：`--deep --all-tools` 322 工具，留给后续阶段，UI 不默认暴露。
 */
export type CraftAnythingMode = "inspect" | "clean-room" | "full";

export const CRAFT_ANYTHING_DEFAULT_MODE: CraftAnythingMode = "inspect";

/** 生成 MCP server 的 args（project 为绝对路径，由主进程传入）。 */
export function craftAnythingMcpArgs(mode: CraftAnythingMode, projectPath: string): string[] {
  const base = ["mcp"];
  if (mode === "clean-room") base.push("--clean-room", "--restricted");
  else if (mode === "full") base.push("--deep", "--all-tools");
  else base.push("--deep", "--restricted");
  base.push("--project", projectPath);
  return base;
}

// ---------------------------------------------------------------------------
// 工具白名单 / 黑名单（第二道防线；第一道是上游的 --restricted / 模式参数）
// ---------------------------------------------------------------------------

/**
 * 必须过滤掉的工具，原因见 docs/craft-anything-integration-plan.md §2：
 * - core_person_ask / core_action_approve：需要 --inbox + Craft Anything 桌面 app 应答，
 *   YANZHITI 侧没有那个 app，调用会挂住。
 * - list_toolsets / enable_toolset：运行期改工具列表会发 tools/list_changed，
 *   而 mcp.ts 的连接缓存只在 configKey 变化时重连，扩展出的工具不会进入 Agent 上下文。
 *   要扩展工具集请改档位（args 变化 → 自动重连），而不是运行期 enable。
 * - rebuild_check：Rebuild 工作流（依赖 Claude Code / 外部额度，且上游合规未决）。
 * - assets_*：需要用户自己的 fal.ai key，且 --restricted 已关闭；双保险。
 * - core_evidence_import：从外部导入 evidence，可能把未经验证的内容注入会话。
 * - core_archive_extract：解包会写磁盘；v1 只读 Inspect，不开写。
 */
export const CRAFT_ANYTHING_DENIED_TOOLS: ReadonlySet<string> = new Set([
  "core_person_ask",
  "core_action_approve",
  "list_toolsets",
  "enable_toolset",
  "rebuild_check",
  "assets_image_generate",
  "assets_model_generate",
  "core_evidence_import",
  "core_archive_extract",
]);

/**
 * 前缀级拒绝：即便以后上游新增工具，凡是这些命名空间的一律不暴露。
 * 覆盖 Frida 插桩、ADB 设备操作、运行时调试/注入、Ghidra/JEB 外部引擎、
 * 浏览器联网捕获、以及任何 device-acting / 写文件类工具。
 */
export const CRAFT_ANYTHING_DENIED_PREFIXES: readonly string[] = [
  "frida_",
  "adb_",
  "engines_adb_",
  "runtime_",
  "native_gdb_",
  "native_rizin_",
  "engines_jeb_",
  "android_jeb_",
  "web_",
  "js_electron_walkthrough_",
  "project_pin_",
  "build_file_write",
  "build_file_edit",
  "build_command_run",
  "core_packed_files_unpack",
  "native_source_folder_write",
  "js_sources_restore",
  "js_source_locate",
];

export function isCraftAnythingToolAllowed(toolName: string): boolean {
  if (CRAFT_ANYTHING_DENIED_TOOLS.has(toolName)) return false;
  return !CRAFT_ANYTHING_DENIED_PREFIXES.some((p) => toolName.startsWith(p));
}

/** 首次启用时展示的责任使用声明（工程约束，非法律意见）。 */
export const CRAFT_ANYTHING_RESPONSIBLE_USE_NOTICE = [
  "Craft Anything 会读取目标文件本体以生成分析证据。请仅对你拥有或已明确授权研究的软件使用。",
  "不用于绕过 DRM、登录校验或反作弊；不复制目标的代码、logo、图片、字体与商业文案。",
  "生成物与第三方素材的授权需自行确认；「干净室」是工程约束，不免除原软件 EULA 的限制。",
  "本项目处于 early alpha，请勿作为生产交付流水线裸跑。",
].join("\n");

// ---------------------------------------------------------------------------
// 启用前置条件（纯函数，UI 与 RPC 共用同一判据）
// ---------------------------------------------------------------------------

export type CraftAnythingEnableError = "notice" | "cli" | "no-server";

/**
 * 启用 Craft Anything MCP 前的硬门槛，返回 null 表示允许。
 * 停用总是允许；平台没有官方资产不在这里卡（用户可用 CRAFTANYTHING_CLI_PATH
 * 指向手工放置的 CLI，installed/cliPath 才是事实来源）。
 * 放在 shared 是因为 RPC 层必须强制执行，不能只靠 UI 禁用开关。
 */
export function craftAnythingEnableBlocker(input: {
  enabled: boolean;
  noticeAcked: boolean;
  installed: boolean;
  cliPath: string | null;
  serverId: number | null;
}): CraftAnythingEnableError | null {
  if (!input.enabled) return null;
  if (!input.noticeAcked) return "notice";
  if (!input.installed || !input.cliPath) return "cli";
  if (!input.serverId) return "no-server";
  return null;
}

// ---------------------------------------------------------------------------
// 下载 / 安装状态机（主进程持有，快照推给 webview）
// ---------------------------------------------------------------------------

export type CraftAnythingDownloadPhase =
  | "idle"
  | "downloading"
  | "verifying"
  | "extracting"
  | "completed"
  | "failed";

export interface CraftAnythingDownloadState {
  phase: CraftAnythingDownloadPhase;
  received: number;
  total: number | null;
  percent: number | null;
  speed: number;
  fileName?: string;
  error?: string;
}

export interface CraftAnythingInstallStatus {
  installed: boolean;
  version: string | null;
  cliPath: string | null;
  /** 许可文件是否齐全（再分发合规要求）。 */
  licensesPresent: boolean;
  detail?: string;
}

/** 进度推送节流：与 SolidCraft 一致，每条进度都会让 webview 重渲染。 */
export const CRAFT_ANYTHING_EMIT_THROTTLE_MS = 400;
/** 单源无进度看门狗：超过这个时间没有任何字节到位即换源。 */
export const CRAFT_ANYTHING_NO_PROGRESS_TIMEOUT_MS = 40_000;

/**
 * 从官方 SHA256SUMS.txt 文本里查出指定资产的期望哈希。
 * 格式 `<64 hex>  <filename>`（每行一条，`*` 表示二进制模式），大小写不敏感。
 * 纯函数放 shared：测试不必连带 import downloader / app-log 等重依赖。
 */
export function parseSha256Sums(text: string, asset: string): string | null {
  for (const line of text.split(/\r?\n/)) {
    const m = /^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$/.exec(line.trim());
    if (!m) continue;
    const hash = m[1];
    const name = m[2];
    if (!hash || !name) continue;
    if (name === asset || name.endsWith(`/${asset}`)) return hash.toLowerCase();
  }
  return null;
}
