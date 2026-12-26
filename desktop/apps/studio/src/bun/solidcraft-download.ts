/**
 * Solidcraft 安装包（Windows MSI）下载 + 自动拉起安装器。
 *
 * 直链用 GitHub 的 `releases/latest/download/<别名资产>`：仓库为每个版本都上传了
 * 不带版本号的别名资产（solidcraft-windows-x64.msi 等），302 到最新版 —— 免调
 * GitHub API，没有速率限制，也没有 nightly release 抢占 latest 的解析麻烦。
 * GitHub 直连失败时按 llama.cpp 引擎下载同款顺序转国内镜像（llama-engine.ts
 * `githubAssetUrls` 的惯例），只有资产下载走镜像，没有 API 可镜像。
 *
 * 状态机：idle → downloading → installing → completed；任一步失败 → failed
 *（可重试，断点续传接着下）；取消 → idle（.part 保留，下次接着下）。
 * 进度推送按 400ms 节流（AGENTS.md 惯例，每条进度都会让 webview 重渲染）。
 */

import { spawn, spawnSync } from "child_process";
import { existsSync } from "fs";
import path from "path";
import { getDataDir } from "./paths";
import { downloadWithResume } from "./downloader";
import { logEvent } from "./app-log";
import type { SolidcraftDownloadState } from "../shared/solidcraft";

const SOLIDCRAFT_REPO = "tangency-labs/solidcraft";
const SOLIDCRAFT_CLI_NAME = "solidcraft-cli.exe";

/** 本机架构对应的 Windows MSI 资产名。 */
export function solidcraftMsiAssetName(arch: string = process.arch): string {
  if (arch === "arm64") return "solidcraft-windows-arm64.msi";
  if (arch === "ia32" || arch === "x32") return "solidcraft-windows-x86.msi";
  return "solidcraft-windows-x64.msi";
}

/** 下载 URL 候选：GitHub 直连优先，失败依次转国内镜像。 */
export function solidcraftMsiUrls(asset: string = solidcraftMsiAssetName()): string[] {
  const gh = `https://github.com/${SOLIDCRAFT_REPO}/releases/latest/download/${asset}`;
  return [gh, `https://gh-proxy.com/${gh}`, `https://ghfast.top/${gh}`];
}

/** 进度事件广播节流：webview 每条进度都会写 store 并重渲染（AGENTS.md：400ms）。 */
const EMIT_THROTTLE_MS = 400;

/**
 * 单个下载源的无进度看门狗：超过这个时间没有任何字节到位 = 该源挂死（实测存在
 * 代理隧道下响应头已到但 body 黑洞、且下层 abort 不可靠的场景），放弃转下一个。
 * 这道闸在模块层，不依赖内核 / Bun / 代理栈任何一层的超时真正生效 —— 没有它，
 * 3 个源 × 内核默认重试预算最坏 11 分钟里界面只会一直转圈、日志一条没有。
 */
export const NO_PROGRESS_TIMEOUT_MS = 40_000;

/** 取消后内核多久没把 promise 收掉就强制复位状态（兜底，正常远快于此）。 */
const CANCEL_FORCE_RESET_MS = 3_000;

let state: SolidcraftDownloadState = {
  phase: "idle",
  received: 0,
  total: null,
  percent: null,
  speed: 0,
};
let abort: AbortController | null = null;
/** 下载会话号：每次 start 递增。取消兜底 / 卡死内核的迟到结果只对发起时的会话生效。 */
let session = 0;

const listeners = new Set<(s: SolidcraftDownloadState) => void>();
let lastEmit = 0;

function emit(force = false) {
  const now = Date.now();
  if (!force && now - lastEmit < EMIT_THROTTLE_MS) return;
  lastEmit = now;
  const snapshot = { ...state };
  for (const fn of listeners) {
    try {
      fn(snapshot);
    } catch {
      // 单个监听器炸了不影响其它
    }
  }
}

function patchState(patch: Partial<SolidcraftDownloadState>, force = true) {
  state = { ...state, ...patch };
  emit(force);
}

export function getSolidcraftDownloadState(): SolidcraftDownloadState {
  return { ...state };
}

export function onSolidcraftDownloadChanged(fn: (s: SolidcraftDownloadState) => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/**
 * 带无进度看门狗的单源下载。内核的 idle/重试参数也一并收紧（模型权重可以等，
 * 安装包不值得），让「全源失败」的最坏时间从 ~11 分钟压到 ~2 分钟。
 */
export async function attemptSolidcraftDownload(
  url: string,
  dest: string,
  opts: {
    signal: AbortSignal;
    noProgressMs?: number;
    onProgress?: (p: { received: number; total: number | null; percent: number | null }) => void;
  },
): Promise<{ path: string; size: number }> {
  const noProgressMs = opts.noProgressMs ?? NO_PROGRESS_TIMEOUT_MS;
  let watchdog: ReturnType<typeof setTimeout> | null = null;
  // 看门狗超时必须掐掉本次下载内核：否则旧内核仍在退避重试里活着，换下一个镜像
  // 启动的新内核会和它并发写同一份 dest / .partN / 侧车，装配出交错的坏文件。
  // 会话级 signal 不能单独取消「当前这一源」，这里建子 controller 桥接转发。
  const ac = new AbortController();
  const forwardAbort = () => ac.abort();
  if (opts.signal.aborted) ac.abort();
  else opts.signal.addEventListener("abort", forwardAbort, { once: true });

  return new Promise<{ path: string; size: number }>((resolve, reject) => {
    const arm = () => {
      if (watchdog) clearTimeout(watchdog);
      watchdog = setTimeout(() => {
        ac.abort();
        reject(new Error(`${Math.round(noProgressMs / 1000)} 秒无任何下载进度`));
      }, noProgressMs);
    };
    arm();

    downloadWithResume(url, dest, {
      signal: ac.signal,
      idleTimeoutMs: 20_000,
      partAttempts: 2,
      rounds: 1,
      onProgress: (p) => {
        arm();
        opts.onProgress?.(p);
      },
    }).then(resolve, reject);
  }).finally(() => {
    if (watchdog) clearTimeout(watchdog);
    opts.signal.removeEventListener("abort", forwardAbort);
  });
}

/** 启动下载（同屏只允许一个）。返回后状态变化走 onSolidcraftDownloadChanged。 */
export function startSolidcraftDownload(): { ok: boolean; error?: string } {
  if (state.phase === "downloading" || state.phase === "installing") {
    return { ok: false, error: "已有下载进行中" };
  }
  if (process.platform !== "win32") {
    return { ok: false, error: "Solidcraft 安装包仅支持 Windows" };
  }

  const asset = solidcraftMsiAssetName();
  const dest = getDataDir("downloads", asset);
  abort = new AbortController();
  session++;
  patchState({
    phase: "downloading",
    received: 0,
    total: null,
    percent: null,
    speed: 0,
    fileName: asset,
    error: undefined,
  });

  void (async () => {
    const mySession = session;
    // 该会话已被取消/重开（内核 promise 挂死又迟到）：直接丢弃，别覆盖新会话的状态。
    const stale = () => mySession !== session;

    // 速度 = 节流窗口内的增量估算；窗口太短时沿用上次值，避免除零抖动。
    let lastReceived = 0;
    let lastAt = Date.now();
    let lastError: unknown = null;

    logEvent({
      source: "app",
      event: "solidcraft.download",
      message: `开始下载 Solidcraft 安装包（${asset}）`,
      detail: { asset, dest },
    });

    const urls = solidcraftMsiUrls(asset);
    for (const [index, url] of urls.entries()) {
      logEvent({
        source: "app",
        event: "solidcraft.download",
        message: `尝试下载源 ${index + 1}/${urls.length}`,
        detail: { url },
      });
      try {
        await attemptSolidcraftDownload(url, dest, {
          signal: abort!.signal,
          onProgress: ({ received, total, percent }) => {
            const now = Date.now();
            const dt = (now - lastAt) / 1000;
            if (dt > 0.2) {
              patchState(
                {
                  received,
                  total,
                  percent,
                  speed: Math.max(0, Math.round((received - lastReceived) / dt)),
                },
                false,
              );
              lastReceived = received;
              lastAt = now;
              emit();
            }
          },
        });

        // 下载完成 → 自动拉起 MSI 安装器（msiexec 弹 UAC，用户确认后安装）。
        if (stale()) return;
        patchState({ phase: "installing", percent: 100, received: state.total ?? state.received });
        try {
          spawn("msiexec", ["/i", dest], {
            detached: true,
            stdio: "ignore",
            windowsHide: true,
          }).unref();
          patchState({ phase: "completed" });
          logEvent({
            level: "info",
            source: "app",
            event: "solidcraft.download",
            message: "Solidcraft 安装包下载完成，已拉起安装器",
            detail: { asset, dest },
          });
        } catch (e) {
          patchState({
            phase: "failed",
            error: `启动安装器失败：${e instanceof Error ? e.message : String(e)}`,
          });
          logEvent({
            level: "error",
            source: "app",
            event: "solidcraft.download",
            message: "msiexec 启动失败",
            detail: { dest, error: e instanceof Error ? e.message : String(e) },
          });
        }
        return;
      } catch (e) {
        if (stale()) return; // 过期会话：状态已归新会话所有，别动
        if (abort?.signal.aborted) {
          patchState({ phase: "idle", received: 0, total: null, percent: null, speed: 0 });
          logEvent({
            level: "info",
            source: "app",
            event: "solidcraft.download",
            message: "Solidcraft 下载已取消",
          });
          return;
        }
        lastError = e;
        logEvent({
          level: "warn",
          source: "app",
          event: "solidcraft.download",
          message: `Solidcraft 下载源失败，尝试下一个：${url}`,
          detail: { error: e instanceof Error ? e.message : String(e) },
        });
      }
    }

    if (stale()) return; // 过期会话：状态已归新会话所有，别动
    patchState({
      phase: "failed",
      error: lastError instanceof Error ? lastError.message : String(lastError),
    });
    logEvent({
      level: "error",
      source: "app",
      event: "solidcraft.download",
      message: "Solidcraft 安装包下载失败（全部下载源）",
      detail: { asset, error: lastError instanceof Error ? lastError.message : String(lastError) },
    });
  })();

  return { ok: true };
}

/**
 * 取消当前下载。.part 保留，下次从断点续传。
 *
 * 兜底：正常情况下内核收到 abort 会立刻抛错、走上面的取消复位；但若卡死点对
 * abort 无响应（正是本模块要防的场景），内核的 promise 永远不落定 —— 超过
 * CANCEL_FORCE_RESET_MS 就直接把状态拉回 idle，别让界面永远转圈。
 */
export function cancelSolidcraftDownload(): boolean {
  if (state.phase !== "downloading" || !abort) return false;
  const mySession = session;
  abort.abort();
  setTimeout(() => {
    // 只复位发起取消时的那个会话 —— 用户取消后立刻重开下载时，别误杀新会话。
    if (state.phase !== "downloading" || mySession !== session) return;
    patchState({ phase: "idle", received: 0, total: null, percent: null, speed: 0 });
    logEvent({
      level: "warn",
      source: "app",
      event: "solidcraft.download",
      message: "取消后内核未在超时内响应，已强制复位下载状态",
    });
  }, CANCEL_FORCE_RESET_MS);
  return true;
}

// ---------------------------------------------------------------------------
// 安装检测：装完应用重启后，UI 靠它显示「已安装」并拿到 CLI 真实路径
// ---------------------------------------------------------------------------

/** 默认安装候选（MSI 按机器位数装进对应 Program Files）。 */
function solidcraftCliCandidates(): string[] {
  if (process.platform !== "win32") return [];
  const pf = process.env["ProgramFiles"] ?? "C:\\Program Files";
  const pf86 = process.env["ProgramFiles(x86)"] ?? "C:\\Program Files (x86)";
  return [
    path.join(pf, "SolidCraft", SOLIDCRAFT_CLI_NAME),
    path.join(pf86, "SolidCraft", SOLIDCRAFT_CLI_NAME),
  ];
}

/** 从注册表卸载项找 SolidCraft 的 InstallLocation（MSI 安装会写；自定义安装目录时唯一的可靠来源）。 */
function solidcraftCliFromRegistry(): string | null {
  if (process.platform !== "win32") return null;
  try {
    const out =
      spawnSync(
        "reg",
        [
          "query",
          "HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall",
          "/s",
          "/f",
          "SolidCraft",
          "/d",
        ],
        { timeout: 5000, windowsHide: true },
      ).stdout?.toString("utf8") ?? "";
    for (const m of out.matchAll(/InstallLocation\s+REG_SZ\s+(.+)/g)) {
      const dir = m[1]?.trim();
      if (!dir) continue;
      const cli = path.join(dir, SOLIDCRAFT_CLI_NAME);
      if (existsSync(cli)) return cli;
    }
  } catch {
    // reg 不可用 / 扫描超时：落到下面的 PATH 兜底。
  }
  return null;
}

/** PATH 里的 solidcraft-cli（MSI 若注册了 PATH，自定义目录也能在这找到）。 */
function solidcraftCliFromPath(): string | null {
  if (process.platform !== "win32") return null;
  try {
    const out =
      spawnSync("where", [SOLIDCRAFT_CLI_NAME], {
        timeout: 5000,
        windowsHide: true,
      }).stdout?.toString("utf8") ?? "";
    const first = out
      .split(/\r?\n/)
      .map((l) => l.trim())
      .find((l) => l.length > 0 && existsSync(l));
    return first ?? null;
  } catch {
    return null;
  }
}

/**
 * 探测本机 Solidcraft 安装：默认路径 → 注册表 InstallLocation → PATH。
 * 三层兜底是因为用户可能改安装目录；检测不到就如实返回未安装。
 */
export async function detectSolidcraftInstall(): Promise<{
  installed: boolean;
  cliPath: string | null;
}> {
  for (const cli of solidcraftCliCandidates()) {
    if (existsSync(cli)) return { installed: true, cliPath: cli };
  }
  const fromRegistry = solidcraftCliFromRegistry();
  if (fromRegistry) return { installed: true, cliPath: fromRegistry };
  const fromPath = solidcraftCliFromPath();
  if (fromPath) return { installed: true, cliPath: fromPath };
  return { installed: false, cliPath: null };
}
