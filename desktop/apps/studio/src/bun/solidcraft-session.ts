/**
 * SolidCraft GUI 实时会话：Agent 的 MCP 连接可桥接到运行中的 SolidCraft 窗口。
 *
 * 厂商链路：`solidcraft.exe --control 7878` 起 GUI 并监听控制端口；
 * `solidcraft-cli mcp --connect 127.0.0.1:7878` 把 MCP 工具桥接到该窗口 ——
 * execute/batch 直接在界面里改模型（用户实时观看），undo/redo/open/save 也都作用于窗口。
 *
 * 本模块只负责三件事：
 * 1. 探测控制端口是否有 GUI 在监听（TCP 连一下即知）；
 * 2. 懒启动：开关只记录意图，Agent 首次调用建模工具时（mcp.ts 的
 *    ensureSolidcraftGuiForCall 走 effectiveSolidcraftConfig 的 allowLaunch=true
 *    路径）发现 GUI 没运行才拉起并等端口就绪 —— 会话开始只连无头；
 * 3. 按模式产出有效的 MCP 配置（无头 = 原配置；GUI = 追加 `--connect`）。
 *
 * 回落语义（用户确认过）：建模中途 GUI 断开（崩溃/被关）→ 本轮回落无头并落日志，
 * 不和用户抢着重开窗口；下一次建模任务再按「开关开且没在运行」的语义重新拉起。
 * 拉起失败有 60s 失败缓存：开关开着但装不上/起不来的环境里，每个 Agent 回合不再
 * 重复付注册表扫描 + 20s 等待的代价。
 */

import { spawn } from "child_process";
import { existsSync } from "fs";
import { availableParallelism } from "os";
import path from "path";
import {
  SOLIDCRAFT_CONTROL_PORT,
  SOLIDCRAFT_GUI_MODE_KEY,
  type SolidcraftGuiState,
} from "../shared/solidcraft";
import { getSetting, updateSettings } from "./db/settings";
import { detectSolidcraftInstall } from "./solidcraft-download";
import { logEvent } from "./app-log";
import { detectGuiLaunchWaitMs } from "./gui-launch-wait-detector";
import type { McpServerConfig } from "../shared/mcp";

const GUI_LAUNCH_WAIT_MS = 20_000;
/** 端口就绪轮询间隔（本地回环 TCP 探测开销 ~1ms，100ms 足够密）。 */
const GUI_LAUNCH_POLL_MS = 100;
/** 拉起失败后的重试间隔：期间直接按无头处理，不再重复探测/拉起。 */
const ENSURE_FAILURE_TTL_MS = 60_000;

/** 拉起等待时长（测试可缩短，生产恒为默认值）。 */
let launchWaitMs = GUI_LAUNCH_WAIT_MS;

/** 测试钩子：缩短拉起等待（配合 launch-timeout 回落用例）。 */
export function setLaunchWaitMsForTests(ms: number) {
  launchWaitMs = ms;
}

/** 曾以 live（--connect）模式连上的服务器 row id：再连时端口没了 = 中途丢失。 */
const liveServerIds = new Set<number>();
let lastEnsureFailure: { at: number; error: string } | null = null;

/** CAD 页开关状态（用户意图，持久化在 settings 表）。 */
export function solidcraftGuiEnabled(): boolean {
  return getSetting(SOLIDCRAFT_GUI_MODE_KEY) === "1";
}

/**
 * 该 MCP 服务器是否归「GUI 懒拉起」管：mcp.ts 在 Agent 调用其工具前检查，
 * 是则先 ensureSolidcraftGuiForCall —— 会话开始不拉窗口，首次建模工具调用才拉。
 */
export function solidcraftLazyGui(serverName: string): boolean {
  return serverName === "solidcraft" && solidcraftGuiEnabled();
}

/**
 * 探测控制端口是否有 GUI 在监听。连一下立即断开 —— 端口被任何进程监听都会
 * accept，本地回环拒绝连接也是立即的，800ms 兜底只防极端 hang。
 */
export async function probeSolidcraftControlPort(
  port: number = SOLIDCRAFT_CONTROL_PORT,
  timeoutMs = 800,
): Promise<boolean> {
  const attempt = (async () => {
    try {
      const sock = await Bun.connect({
        hostname: "127.0.0.1",
        port,
        socket: { data() {}, close() {}, error() {} },
      });
      sock.end();
      return true;
    } catch {
      return false;
    }
  })();
  return Promise.race([
    attempt,
    new Promise<boolean>((resolve) => setTimeout(() => resolve(false), timeoutMs)),
  ]);
}

/** GUI 主程序路径：CLI 同目录下的 solidcraft.exe（安装器总把两者放一起）。 */
export async function resolveSolidcraftGuiExe(): Promise<string | null> {
  const { cliPath } = await detectSolidcraftInstall();
  if (!cliPath) return null;
  const exe = path.join(path.dirname(cliPath), "solidcraft.exe");
  return existsSync(exe) ? exe : null;
}

export type SolidcraftGuiEnsure = { mode: "gui" | "headless"; error?: string };

/**
 * 确保 GUI 实时会话可用：端口在监听就直接用；没监听且允许拉起就起一个等端口就绪。
 * `allowLaunch=false` 用于「刚才还连着、现在没了」的中途丢失场景 —— 只回落不抢开。
 * `launchWaitMs` 只给测试用（默认 20s，测试里缩短）。
 */
export async function ensureSolidcraftGui(opts: {
  allowLaunch: boolean;
  launchWaitMs?: number;
}): Promise<SolidcraftGuiEnsure> {
  if (await probeSolidcraftControlPort()) return { mode: "gui" };
  if (!opts.allowLaunch) return { mode: "headless", error: "control-port-not-listening" };

  if (lastEnsureFailure && Date.now() - lastEnsureFailure.at < ENSURE_FAILURE_TTL_MS) {
    return { mode: "headless", error: lastEnsureFailure.error };
  }

  const exe = await resolveSolidcraftGuiExe();
  if (!exe) {
    lastEnsureFailure = { at: Date.now(), error: "solidcraft-not-installed" };
    return { mode: "headless", error: "solidcraft-not-installed" };
  }

  try {
    spawn(exe, ["--control", String(SOLIDCRAFT_CONTROL_PORT)], {
      detached: true,
      stdio: "ignore",
      windowsHide: true,
    }).unref();
  } catch (e) {
    const error = `spawn-failed: ${e instanceof Error ? e.message : String(e)}`;
    lastEnsureFailure = { at: Date.now(), error };
    return { mode: "headless", error };
  }
  logEvent({
    level: "info",
    source: "app",
    event: "solidcraft.gui",
    message: "GUI 实时会话：已拉起 SolidCraft 窗口，等待控制端口就绪",
    detail: { exe, port: SOLIDCRAFT_CONTROL_PORT },
  });

  const waitMs =
    opts.launchWaitMs ??
    (launchWaitMs !== GUI_LAUNCH_WAIT_MS
      ? launchWaitMs
      : detectGuiLaunchWaitMs({
          cpuCores: availableParallelism(),
          hadPriorTimeout: lastEnsureFailure?.error === "gui-launch-timeout",
        }));
  const deadline = Date.now() + waitMs;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, GUI_LAUNCH_POLL_MS));
    if (await probeSolidcraftControlPort()) return { mode: "gui" };
  }
  lastEnsureFailure = { at: Date.now(), error: "gui-launch-timeout" };
  return { mode: "headless", error: "gui-launch-timeout" };
}

/**
 * 按当前开关与端口状态产出有效的 MCP 配置：无头 = 原样；GUI = 追加 `--connect`。
 * 返回的 args 变化会让 mcp.ts 的连接缓存按 configKey 自动失效重连。
 *
 * `allowLaunch` 控制是否可以拉起 GUI：Agent 首次调用建模工具时允许（mcp.ts 的
 * ensureSolidcraftGuiForCall）；应用启动与回合开始的 MCP 连接传 false ——
 * 只探测，GUI 已运行就直接桥接，没运行就先无头，等真正建模时再拉。
 */
export async function effectiveSolidcraftConfig(
  cfg: McpServerConfig,
  serverId: number,
  opts: { allowLaunch?: boolean } = {},
): Promise<McpServerConfig> {
  if (cfg.name !== "solidcraft" || !solidcraftGuiEnabled()) {
    liveServerIds.delete(serverId);
    return cfg;
  }
  const wasLive = liveServerIds.has(serverId);
  const ensured = await ensureSolidcraftGui({
    allowLaunch: (opts.allowLaunch ?? true) && !wasLive,
  });
  if (ensured.mode === "gui") {
    return {
      ...cfg,
      args: [...cfg.args, "--connect", `127.0.0.1:${SOLIDCRAFT_CONTROL_PORT}`],
    };
  }
  liveServerIds.delete(serverId);
  // 开关开着但 GUI 用不上：落一条 warn。wasLive = 建模中途丢失（用户感知最强）；
  // 「GUI 没在跑」的静默回落（启动连接 / 还没开始建模）是正常态，不刷日志；
  // 启动失败场景由 ensure 内部的失败缓存挡住，不会每回合刷屏。
  if (wasLive || ensured.error !== "control-port-not-listening") {
    logEvent({
      level: "warn",
      source: "app",
      event: "solidcraft.gui-fallback",
      message: `GUI 实时会话不可用，本轮回落无头建模（${ensured.error ?? "unknown"}）`,
      detail: { serverId, wasLive },
    });
  }
  return cfg;
}

/** 连接成功后回报实际模式（mcp.ts 调用）：维护「曾以 live 连上」的中途丢失判定。 */
export function markSolidcraftServerMode(serverId: number, mode: "gui" | "headless") {
  if (mode === "gui") liveServerIds.add(serverId);
  else liveServerIds.delete(serverId);
}

/** CAD 页状态查询：开关 + 端口实时探测。 */
export async function solidcraftGuiState(): Promise<SolidcraftGuiState> {
  const enabled = solidcraftGuiEnabled();
  const guiRunning = await probeSolidcraftControlPort();
  return {
    enabled,
    guiRunning,
    mode: enabled && guiRunning ? "gui" : "headless",
    detail:
      enabled && !guiRunning
        ? lastEnsureFailure?.at !== undefined &&
          Date.now() - lastEnsureFailure.at < ENSURE_FAILURE_TTL_MS
          ? lastEnsureFailure.error
          : "gui-not-running"
        : undefined,
  };
}

/**
 * 开关切换（RPC）：只记录意图，不立刻拉起 —— GUI 由 Agent 建模时按需打开
 * （懒启动，见 effectiveSolidcraftConfig）。立刻拉起会打断用户手头的事，
 * 而开关语义本就是「建模时用 GUI」，窗口什么时候出现应该跟着建模走。
 */
export async function setSolidcraftGuiMode(enabled: boolean): Promise<SolidcraftGuiState> {
  updateSettings({ [SOLIDCRAFT_GUI_MODE_KEY]: enabled ? "1" : "0" });
  liveServerIds.clear();
  lastEnsureFailure = null;
  logEvent({
    level: "info",
    source: "app",
    event: "solidcraft.gui",
    message: enabled
      ? "GUI 实时会话已开启：Agent 建模时自动拉起 SolidCraft 窗口（懒启动）"
      : "GUI 实时会话已关闭：Agent 建模回落无头模式",
  });
  return solidcraftGuiState();
}

/** 测试钩子：清空进程内状态（live 追踪 / 失败缓存），恢复默认等待时长。 */
export function resetSolidcraftSessionForTests() {
  liveServerIds.clear();
  lastEnsureFailure = null;
  launchWaitMs = GUI_LAUNCH_WAIT_MS;
}
