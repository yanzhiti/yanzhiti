/**
 * 面板浏览器的 CDP 调试端口生命周期（Windows WebView2）。
 *
 * WebView2 只在**创建环境时**读 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS`，
 * 所以调试端口必须在"主 UI 环境已经创建、首个 persist:panel 视图还没创建"的窗口里写进
 * 进程环境块。端口由系统分配（bind(0)），只在 loopback 上监听。
 *
 * **不能在建完第一个视图后就把参数撤掉**：Electrobun 的 Windows 原生层是**每个 view
 * 各自创建一个 WebView2 环境**（同一个 partition → 同一个 user data folder），而 WebView2
 * 对同一 user data folder 只接受**选项完全一致**的后续环境；参数被改掉后再建第二个视图，
 * 环境/控制器创建会失败（`HRESULT 0x8007139F ERROR_INVALID_STATE`），表现为"第二个标签
 * 没有页面、面板仍显示第一个标签"。因此端口值在进程生命周期内固定，参数一直留在环境块里；
 * 端口真正关闭靠**浏览器进程随最后一个视图销毁而退出**，不需要撤参数。
 *
 * 状态是主进程内可轮询的：`getPanelPortState()` + RPC `browserPanelState`。
 */
import { logEvent } from "../app-log";
import { asQuietProbe } from "../proxy";
import { getAdditionalBrowserArguments, setAdditionalBrowserArguments } from "../webview-gpu-fix";

const DEBUG_ARG = "--remote-debugging-port=";
const ENV_SAFETY_MS = 3000;

export type PanelPortState = {
  open: boolean;
  port: number | null;
  openedAt: number;
};

let state: PanelPortState = { open: false, port: null, openedAt: 0 };
// 进程内锁定的端口值：一旦选好就永不更换，保证每个 persist:panel 视图创建环境时
// 拿到的附加参数完全一致（见文件头注释）。
let chosenPort: number | null = null;
let envSafetyTimer: ReturnType<typeof setTimeout> | null = null;

export function getPanelPortState(): PanelPortState {
  return { ...state };
}

function stripDebugArg(value: string): string {
  return value
    .split(/\s+/)
    .filter((token) => token && !token.startsWith(DEBUG_ARG))
    .join(" ");
}

function clearDebugArgFromProcessEnv(): void {
  try {
    setAdditionalBrowserArguments(stripDebugArg(getAdditionalBrowserArguments()));
  } catch {
    // FFI 不可用（非 Windows）时没有环境需要清理。
  }
}

async function pickFreePort(): Promise<number | null> {
  try {
    const server = Bun.serve({
      hostname: "127.0.0.1",
      port: 0,
      fetch: () => new Response("ok"),
    });
    const port = server.port ?? null;
    await server.stop(true);
    return port && port > 0 ? port : null;
  } catch {
    return null;
  }
}

/**
 * 打开调试端口（幂等）。必须在创建首个 persist:panel 视图**之前**调用。
 * 返回 null 表示当前平台 / 环境无法提供端口（调用方直接报错，不回退独立浏览器）。
 */
export async function ensureDebugPort(): Promise<number | null> {
  if (process.platform !== "win32") return null;
  // 端口值在进程内固定：环境参数必须和已创建的 persist:panel 环境保持一致，
  // 否则同一 user data folder 的新环境会被 WebView2 拒绝（ERROR_INVALID_STATE）。
  if (chosenPort) {
    if (!state.open) {
      state = { open: true, port: chosenPort, openedAt: Date.now() };
      logEvent({
        level: "info",
        source: "browser",
        event: "browser.panel.port_reopen",
        message: `面板浏览器调试端口复用（${chosenPort}）`,
        detail: { port: chosenPort },
      });
    }
    return chosenPort;
  }

  const port = await pickFreePort();
  if (!port) {
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.port_open_failed",
      message: "无法分配面板浏览器调试端口",
    });
    return null;
  }

  try {
    const base = stripDebugArg(getAdditionalBrowserArguments());
    const next = `${base} ${DEBUG_ARG}${port}`.trim();
    // 写后必须回读校验：bun:ffi 的 ptr() 不保活传入的 Buffer（见 webview-gpu-fix.ts），
    // 指针一旦悬垂，SetEnvironmentVariableW 会返回 TRUE 但写到垃圾名字的变量上，
    // 表现为「端口已记录、面板浏览器进程仍用旧端口」。这里校验 + 重试一次，
    // 仍不生效则报错而不假装成功。
    let applied = false;
    for (let attempt = 0; attempt < 2 && !applied; attempt++) {
      setAdditionalBrowserArguments(next);
      applied = getAdditionalBrowserArguments() === next;
    }
    if (!applied) {
      logEvent({
        level: "error",
        source: "browser",
        event: "browser.panel.port_env_apply_failed",
        message: `面板调试端口参数未写入进程环境块（${port}）`,
        detail: { port, next, readback: getAdditionalBrowserArguments() },
      });
      return null;
    }
  } catch {
    return null;
  }

  state = { open: true, port, openedAt: Date.now() };
  chosenPort = port;
  logEvent({
    level: "info",
    source: "browser",
    event: "browser.panel.port_open",
    message: `面板浏览器调试端口已开启（${port}）`,
    detail: { port },
  });

  // 兜底：若 3 秒内没有任何 persist:panel 视图创建（前端创建失败 / tag 未挂载），
  // 立刻把调试参数从进程环境里撤掉，避免主 UI 重建时意外继承。
  if (envSafetyTimer) clearTimeout(envSafetyTimer);
  envSafetyTimer = setTimeout(() => {
    envSafetyTimer = null;
    if (state.open) {
      const resetPort = state.port;
      clearDebugArgFromProcessEnv();
      // 环境还没被创建过，端口可以重新选；清掉锁定值，下次 ensureDebugPort 会重新分配。
      chosenPort = null;
      state = { open: false, port: null, openedAt: 0 };
      logEvent({
        level: "warn",
        source: "browser",
        event: "browser.panel.port_env_reset",
        message: "面板视图未在预期时间内创建，已从进程环境撤掉调试参数",
        detail: { port: resetPort },
      });
    }
  }, ENV_SAFETY_MS);

  return port;
}

/**
 * 首个 persist:panel 视图创建后调用：只清掉兜底计时器，**不能**撤掉调试参数。
 * 后续标签各自创建 WebView2 环境，参数必须与首个环境完全一致（见文件头注释）。
 */
export function markPanelWebviewCreated(): void {
  if (envSafetyTimer) {
    clearTimeout(envSafetyTimer);
    envSafetyTimer = null;
  }
}

/** 探测端口是否还在监听（用于验证"最后一个 tab 销毁后 ≤1s 关闭"）。 */
export async function probeDebugPort(port: number | null, timeoutMs = 700): Promise<boolean> {
  if (!port) return false;
  try {
    // asQuietProbe：探测「端口是否已关闭」时连不上正是期望分支，不记账。
    const response = await fetch(
      `http://127.0.0.1:${port}/json/version`,
      asQuietProbe({ signal: AbortSignal.timeout(timeoutMs) }),
    );
    return response.ok;
  } catch {
    return false;
  }
}

/**
 * 等实际端口关闭。只有在探测不到时才把状态置为 closed —— 状态不能靠猜，
 * 因为 WebView2 的环境 / 浏览器进程可能需要一点时间退出。
 */
export async function waitForPortClosed(timeoutMs = 1500): Promise<boolean> {
  const port = state.port;
  if (!state.open) return true;
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (!(await probeDebugPort(port, 300))) {
      markPortClosed();
      return true;
    }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  logEvent({
    level: "warn",
    source: "browser",
    event: "browser.panel.port_close_timeout",
    message: "最后一个面板页签已销毁，但调试端口仍在监听",
    detail: { port },
  });
  return false;
}

export function markPortClosed(): void {
  if (!state.open) return;
  const port = state.port;
  state = { open: false, port: null, openedAt: 0 };
  logEvent({
    level: "info",
    source: "browser",
    event: "browser.panel.port_close",
    message: `面板浏览器调试端口已关闭（${port}）`,
    detail: { port },
  });
}

export function resetPanelPort(): void {
  if (envSafetyTimer) {
    clearTimeout(envSafetyTimer);
    envSafetyTimer = null;
  }
  // 只在应用退出时调用：这时不会再创建 persist:panel 视图，可以安全撤参数并解锁端口。
  clearDebugArgFromProcessEnv();
  chosenPort = null;
  markPortClosed();
}
