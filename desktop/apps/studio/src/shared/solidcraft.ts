/**
 * Solidcraft（CAD 页第三方建模工具）安装包下载状态。
 *
 * 主进程持有唯一一份状态（同屏同时只跑一个下载），通过
 * `solidcraftDownloadChanged` 消息整体快照推给 webview。
 */
export type SolidcraftDownloadPhase =
  | "idle" // 未在下载（初始 / 已取消 / 可重新开始）
  | "downloading" // MSI 下载中
  | "installing" // 下载完成，正在拉起 msiexec
  | "completed" // 安装器已启动
  | "failed"; // 所有下载源都失败

export type SolidcraftDownloadState = {
  phase: SolidcraftDownloadPhase;
  received: number;
  total: number | null;
  percent: number | null;
  /** bytes / second（节流窗口内估算）。 */
  speed: number;
  /** 资产文件名，如 solidcraft-windows-x64.msi。 */
  fileName?: string;
  error?: string;
};

/**
 * SolidCraft GUI 实时会话（CAD 页开关）：开启后 Agent 的 MCP 连接桥接到
 * 运行中的 SolidCraft 窗口（`mcp --connect`），建模命令直接在界面里执行，
 * 用户能实时观看；关闭 / 连不上时回落无头（`solidcraft-cli mcp`）。
 */
/** SolidCraft GUI 的控制端口（`solidcraft.exe --control PORT`），MCP `--connect` 同址。 */
export const SOLIDCRAFT_CONTROL_PORT = 7878;
/** GUI 实时会话开关的设置键（settings 表，"1" 开 / "0" 关）。 */
export const SOLIDCRAFT_GUI_MODE_KEY = "SOLIDCRAFT_GUI_MODE";

export type SolidcraftGuiState = {
  /** 开关状态（用户意图，持久化）。 */
  enabled: boolean;
  /** 控制端口此刻是否有 GUI 在监听（实时状态，每次查询现探测）。 */
  guiRunning: boolean;
  /** MCP 连接模式：开关开且端口在 → gui；否则 headless。 */
  mode: "gui" | "headless";
  /** 开关开着但 GUI 没起来时的原因（启动失败 / 未安装等）。 */
  detail?: string;
};
