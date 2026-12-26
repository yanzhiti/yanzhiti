/**
 * Reason Network 集成的共享常量层（主进程与 webview 共用，**禁止 import electrobun**）。
 *
 * 与 Craft Anything 同为「Rust 单二进制 + stdio MCP」，但边界完全不同：
 * Craft Anything 是纯离线本地文件 Inspect；Reason Network 是 P2P 团队协作总线，
 * 会把本会话的 repo@branch / 工作目录 / 正在做的事暴露给队友，并可外发消息与小文件。
 * 因此这里的默认值全部偏保守：默认关闭、需显式确认声明、自更新必须关闭、
 * 会话状态隔离在 YANZHITI 自己的 dataDir、工具采用**白名单**而非黑名单。
 *
 * 实跑取证（v0.12.17，隔离 REASON_NETWORK_HOME）：
 * - `reason-network mcp` 是 stdio MCP server，protocolVersion 2025-06-18，无额外参数；
 * - 默认暴露 5 个工具：ask_user / check_inbox / list_team / message_status / send_message；
 * - ask_user 会弹本机窗口并最长等 10 分钟 → v1 不注入 Agent；
 * - check_inbox 的 wait_secs 默认 0（不阻塞），保留；
 * - 未加入团队时 list_team 仍可调用，会明确提示让用户 init/join；
 * - init/join 的 `--no-setup` 可避免改写用户其它 agent 配置、不装后台服务；
 * - init 会写 config.toml 且把 auto_update 置回 true → 连接前必须幂等纠正。
 */

export const REASON_NETWORK_VERSION = "0.12.17";
export const REASON_NETWORK_TAG = "v0.12.17";
export const REASON_NETWORK_REPO = "reason-machines/reason-network";
/** mcp_servers 表的固定名字；slug 后工具前缀为 mcp_reason_network_*。 */
export const REASON_NETWORK_SERVER_NAME = "reason_network";
export const REASON_NETWORK_CLI_NAME =
  typeof process !== "undefined" && process.platform === "win32"
    ? "reason-network.exe"
    : "reason-network";

export const REASON_NETWORK_INSTALL_DIR = "reason-network/bin";
export const REASON_NETWORK_DOWNLOAD_DIR = "reason-network/downloads";
/** 与用户独立安装的 ~/.reason/network 完全隔离，避免互相覆盖身份与 team 状态。 */
export const REASON_NETWORK_STATE_DIR = "reason-network/state";
export const REASON_NETWORK_EMIT_THROTTLE_MS = 400;
export const REASON_NETWORK_NO_PROGRESS_TIMEOUT_MS = 45_000;

/** 归档里只有一个 exe，MIT/Apache-2.0 与 NOTICE 必须单独下载并随再分发保留。 */
export const REASON_NETWORK_LICENSE_FILES = ["LICENSE-MIT", "LICENSE-APACHE", "NOTICE"] as const;

export interface ReasonNetworkAsset {
  /** 下载文件名（不含目录）。 */
  name: string;
  kind: "zip" | "targz";
  /** 官方逐资产的校验文件名（不是合并的 SHA256SUMS.txt）。 */
  shaName: string;
}

/**
 * 官方 6 个 target：x86_64 / aarch64 × windows-msvc / apple-darwin / unknown-linux-musl。
 * 与 Craft Anything 的资产命名不同，不要复用那张表。
 */
export function reasonNetworkAsset(
  platform: string = typeof process !== "undefined" ? process.platform : "win32",
  arch: string = typeof process !== "undefined" ? process.arch : "x64",
): ReasonNetworkAsset | null {
  const a =
    arch === "arm64"
      ? "aarch64"
      : arch === "x64" || arch === "x86_64" || arch === "amd64"
        ? "x86_64"
        : null;
  if (!a) return null;
  let target: string;
  let kind: "zip" | "targz";
  switch (platform) {
    case "win32":
      target = `${a}-pc-windows-msvc`;
      kind = "zip";
      break;
    case "darwin":
      target = `${a}-apple-darwin`;
      kind = "targz";
      break;
    case "linux":
      target = `${a}-unknown-linux-musl`;
      kind = "targz";
      break;
    default:
      return null;
  }
  const name = `reason-network-${target}.${kind === "zip" ? "zip" : "tar.gz"}`;
  return { name, kind, shaName: `${name}.sha256` };
}

/** 三源回退：GitHub 直连 → gh-proxy → ghfast（国内网络直连常 TLS 断流）。 */
export function reasonNetworkAssetUrls(asset: string): string[] {
  const gh = `https://github.com/${REASON_NETWORK_REPO}/releases/download/${REASON_NETWORK_TAG}/${asset}`;
  return [gh, `https://gh-proxy.com/${gh}`, `https://ghfast.top/${gh}`];
}

/** 许可文件从仓库主分支取（归档里没有），同样给一个代理回退。 */
export function reasonNetworkLicenseUrls(file: string): string[] {
  const raw = `https://raw.githubusercontent.com/${REASON_NETWORK_REPO}/${REASON_NETWORK_TAG}/${file}`;
  return [raw, `https://gh-proxy.com/${raw}`];
}

/** `.sha256` 内容形如 `<64 hex>  <filename>`；取第一段并校验长度。 */
export function parseReasonNetworkSha(text: string): string | null {
  const m = /^\s*([0-9a-fA-F]{64})\b/.exec(text);
  return m?.[1]?.toLowerCase() ?? null;
}

// ---------------------------------------------------------------------------
// MCP 装配
// ---------------------------------------------------------------------------

/** `reason-network mcp` 没有任何参数（--help 实测只有 -h）。 */
export function reasonNetworkMcpArgs(): string[] {
  return ["mcp"];
}

/**
 * 传给 StdioTransport 的环境变量。三个都经过 mcp.ts 的 sanitizeSpawnEnv 白名单语义
 * （不是 DYLD_ 前缀 / LD_PRELOAD 一类加载器注入），可以安全下发。
 *
 * - REASON_NETWORK_HOME：把 daemon 的 machine.key / network.db / config.toml 全部关进
 *   YANZHITI 的 dataDir，绝不碰用户独立安装的 ~/.reason/network；
 * - DO_NOT_TRACK：README 指定的遥测本地化开关（engine 本身不上报，仍按最小数据原则设上）；
 * - REASON_NETWORK_AGENT：让 upstream 知道会话来自 YANZHITI，而不是误判成 Claude/Codex。
 */
export function reasonNetworkMcpEnv(stateDir: string): Record<string, string> {
  return {
    REASON_NETWORK_HOME: stateDir,
    DO_NOT_TRACK: "1",
    REASON_NETWORK_AGENT: "yanzhiti-desk",
  };
}

/**
 * 工具白名单：服务端新增工具默认**不**自动进入 Agent 上下文。
 * ask_user 被排除：它会弹本机窗口并最多阻塞 10 分钟，YANZHITI 没有对应的审批 UI。
 */
export const REASON_NETWORK_ALLOWED_TOOLS = new Set([
  "list_team",
  "send_message",
  "message_status",
  "check_inbox",
]);

export function isReasonNetworkToolAllowed(toolName: string): boolean {
  return REASON_NETWORK_ALLOWED_TOOLS.has(toolName);
}

/** 内嵌分发必须关闭自更新：否则二进制会自行替换，版本锁定与 SHA256 校验全部失效。 */
export const REASON_NETWORK_CONFIG_AUTO_UPDATE_OFF = "auto_update = false";

export function reasonNetworkConfigWithUpdatesOff(existing: string | null): string {
  if (!existing) return `${REASON_NETWORK_CONFIG_AUTO_UPDATE_OFF}\n`;
  // config.rs 只读顶层的 auto_update；init/join 会重写整个文件并置回 true，
  // 所以这里每次连接前都幂等纠正一次，且只替换顶层那一行。
  const lines = existing.split(/\r?\n/);
  let inTable = false;
  let replaced = false;
  const out = lines.map((line) => {
    if (/^\s*\[/.test(line)) inTable = true;
    if (!inTable && !replaced && /^\s*auto_update\s*=/.test(line)) {
      replaced = true;
      return REASON_NETWORK_CONFIG_AUTO_UPDATE_OFF;
    }
    return line;
  });
  if (!replaced) out.unshift(REASON_NETWORK_CONFIG_AUTO_UPDATE_OFF);
  return out.join("\n").replace(/\n*$/, "\n");
}

// ---------------------------------------------------------------------------
// 责任使用声明（中英双份，UI 按语言取）
// ---------------------------------------------------------------------------

export const REASON_NETWORK_RESPONSIBLE_USE_NOTICE_ZH = [
  "Reason Network 是团队 agent 之间的 P2P 消息总线，不是本地离线工具。启用前请确认：",
  "1. 它会让同一团队的成员看到你当前的 repo@branch、工作目录末段与正在执行的任务描述；",
  "2. Agent 可以主动向队友的会话发送消息，并附带工作目录内的小文本文件（单文件 ≤256 KB）；",
  "3. 连接经 iroh QUIC 端到端加密，但默认会访问 Reason 的中继与 n0 地址查询，通信元数据（谁与谁在通信）仍可见；",
  "4. 独立引擎不登录账号时，团队内显示的名字未经实名验证；邀请链接等同入队凭证，请勿泄露；",
  "5. 只在你拥有或获授权的项目里使用；不要在含密钥、个人隐私或受保密义务约束的仓库中启用。",
  "",
  "YANZHITI 的默认约束：本集成默认关闭；状态与身份隔离在应用自己的数据目录；",
  "关闭二进制自更新；工具采用白名单（ask_user 弹窗类不注入 Agent）；",
  "创建/加入团队一律显式由你操作，且使用 --no-setup 避免改写其它 agent 的配置。",
].join("\n");

export const REASON_NETWORK_RESPONSIBLE_USE_NOTICE_EN = [
  "Reason Network is a peer-to-peer message bus between teammates' coding agents, not an offline local tool.",
  "1. Teammates can see your current repo@branch, the last part of your working directory, and what your agent is doing.",
  "2. The agent can send messages to teammates' sessions, with small text files from its working folder (<=256 KB each).",
  "3. Traffic is end-to-end encrypted over iroh QUIC, but the default relay and n0 address lookup are contacted; traffic metadata is still visible.",
  "4. Without a Reason sign-in, names in the team are unverified. An invite link is a credential: do not share it.",
  "5. Use it only in projects you own or are authorized to share; never enable it in repos holding secrets, personal data, or confidential material.",
  "",
  "YANZHITI defaults: disabled until you opt in; state and identity isolated in this app's data directory;",
  "binary self-update disabled; tools allow-listed (the blocking ask_user dialog is not exposed);",
  "team create/join only on your explicit action, with --no-setup so no other agent's config is rewritten.",
].join("\n");

// ---------------------------------------------------------------------------
// 启用门槛（UI 与 RPC 共用同一判据，避免绕过界面直连）
// ---------------------------------------------------------------------------

export type ReasonNetworkEnableError = "notice" | "cli" | "no-server";

export function reasonNetworkEnableBlocker(input: {
  enabled: boolean;
  noticeAcked: boolean;
  installed: boolean;
  cliPath: string | null;
  serverId: number | null;
}): ReasonNetworkEnableError | null {
  if (!input.enabled) return null;
  if (!input.noticeAcked) return "notice";
  if (!input.installed || !input.cliPath) return "cli";
  if (!input.serverId) return "no-server";
  return null;
}

// ---------------------------------------------------------------------------
// 状态机（主进程持有，快照推给 webview）
// ---------------------------------------------------------------------------

export type ReasonNetworkDownloadPhase =
  | "idle"
  | "downloading"
  | "verifying"
  | "extracting"
  | "completed"
  | "failed";

export interface ReasonNetworkDownloadState {
  phase: ReasonNetworkDownloadPhase;
  received: number;
  total: number | null;
  percent: number | null;
  speed: number;
  fileName?: string;
  error?: string;
}

export interface ReasonNetworkInstallStatus {
  installed: boolean;
  version: string | null;
  cliPath: string | null;
  licensesPresent: boolean;
  detail?: string;
}

export interface ReasonNetworkTeamStatus {
  joined: boolean;
  teamName: string | null;
  person: string | null;
  memberCount: number;
  detail: string | null;
}
