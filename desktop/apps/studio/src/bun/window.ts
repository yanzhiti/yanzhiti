// 仅类型使用：值导入会在 bun test 等非应用环境拉起 electrobun 运行时导致报错。
import type { BrowserWindowWithRPC } from "./rpc";
import { logEvent } from "./app-log";
import { IN_PROCESS_GPU_REQUESTED, clearGpuFallback, recordGpuFallback } from "./webview-gpu-fix";

let windowRef: BrowserWindowWithRPC | null = null;

/**
 * 退出流程标记：主窗口的 `will-close` 现在被改成「隐藏窗口」（关闭主窗口后灵动岛
 * 继续常驻）。真正的退出（托盘退出 / 更新安装 / 单实例让位）必须先置位，否则
 * 退出链上的窗口关闭会被误判成「用户点了标题栏关闭」，流程会卡在隐藏窗口上。
 */
let appQuitting = false;

export function markAppQuitting(): void {
  appQuitting = true;
}

export function isAppQuitting(): boolean {
  return appQuitting;
}

/**
 * 最近一次「主动请求退出」的来源。
 *
 * `before-quit` 事件本身不带来源：托盘退出、更新让位、SIGTERM 以及 Electrobun 原生
 * `quitRequested`（OS 会话结束 / 窗口全关）都会走到同一个 handler。无人值守时应用
 * 自行退出过一次，日志里只有岛销毁，无法判断是谁触发的 —— 主动入口在调用前先记一笔，
 * 空值就说明退出是原生层或信号触发的。
 */
let quitRequestedBy: { origin: string; at: number } | null = null;

export function markQuitRequested(origin: string): void {
  // 只记第一个来源：最内层入口（托盘 / 更新让位）比外层包装（process.exit）
  // 更能说明「谁发起的」，外层不能覆盖它。
  if (quitRequestedBy) return;
  quitRequestedBy = { origin, at: Date.now() };
}

export function getQuitRequestedBy(): { origin: string; at: number } | null {
  return quitRequestedBy;
}

export function setWindowRef(win: BrowserWindowWithRPC) {
  windowRef = win;
}

export function getWindowRef(): BrowserWindowWithRPC {
  return windowRef!;
}

/**
 * 启动防闪白：主窗口以 `hidden: true` 创建（见 index.ts 的 BrowserWindow 选项
 * 注释），本函数是它唯一的露出入口，由两个来源竞速触发：
 *   1. 渲染层首帧上报（`notifyUiFirstPaint` RPC，main.tsx 双 rAF 后调用）——
 *      正常路径，露出时 React 已提交至少一个合成帧，第一帧就是真实内容；
 *   2. 800ms 兜底定时器（index.ts）—— 首帧上报失败 / 漏发时的 fail-closed
 *      安全网，保证窗口最迟 800ms 必现（此时 HTML 自带深色背景，不闪白）。
 * 幂等：只在第一次生效，后续调用（HMR / 刷新再次上报）是空操作。
 */
let revealed = false;

/**
 * 深链：把主窗口叫到前面，并让它跳到指定 app（可带会话 id）。
 * 岛的每一行都走这里，避免「点了只弹主窗、还得自己再找一遍」。
 * path 的合法值由主窗口 `lib/rpc.ts` 的 navigate handler 决定（app 白名单 +
 * settings / models / chat / automations）。
 */
export function openMainAt(
  app: string,
  conversationId?: number | null,
): { ok: boolean; error?: string } {
  try {
    const win = getWindowRef();
    win.unminimize?.();
    win.show();
    win.webview.rpc?.send.navigate({
      path: app,
      conversationId: conversationId ?? undefined,
    });
    return { ok: true };
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "window.deeplink_failed",
      message: "主窗口深链跳转失败",
      detail: { app, conversationId: conversationId ?? null, error: String(e) },
    });
    return { ok: false, error: String(e) };
  }
}

export function revealMainWindowOnce(): void {
  if (revealed) return;
  try {
    getWindowRef().show();
    // 只有真正露出才置位：show 抛错时不清标记，让 800ms 兜底还有机会补试
    //（show 本身幂等，HMR / 刷新的重复上报落到这里也是空操作）。
    revealed = true;
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "window.reveal",
      message: "主窗口 reveal 失败",
      detail: { error: String(e) },
    });
  }
}

/**
 * 首帧看门狗：确认「界面到底画出来了没有」。
 *
 * 为什么需要它：Windows 上 `--in-process-gpu` 在部分机器 / 驱动组合下会让 WebView2
 * 的合成帧永远不来 —— 进程活着、RPC 通、React 已挂载，**画面却一直是白的**
 * （webview-gpu-fix.ts 顶注里的同一个故障，只是这次自愈参数本身失效了）。
 * 这种白屏用户无从判断，重启还是同一套参数，会一直白下去。
 *
 * 判据就是渲染层首帧上报（main.tsx 双 rAF → `notifyUiFirstPaint`）：合成帧不来时
 * rAF 不会被驱动，这条上报自然不会到。超时没等到就记一次标记，**下次启动自动
 * 放弃 `--in-process-gpu`**（见 webview-gpu-fix.ts 的 shouldUseInProcessGpu）。
 * 真有首帧则清掉标记，驱动或 WebView2 修好后自动走回快路径。
 *
 * 只在带 in-process-gpu 的 Windows 启动上跑：默认渲染路径没有这个失效模式，
 * 慢机器加载慢也不该被记成白屏。
 */
const FIRST_PAINT_TIMEOUT_MS = 8000;
let firstPaintConfirmed = false;
let firstPaintTimer: ReturnType<typeof setTimeout> | null = null;

/**
 * @param timeoutMs 可用 `YANZHITI_FIRST_PAINT_TIMEOUT_MS` 覆盖（自检 / 真机验证用：
 *   设成 1 就能立刻验证「超时 → 记标记 → 下次回退」这条链，不必等真白屏）。
 */
export function startFirstPaintWatchdog(
  timeoutMs = Number(process.env.YANZHITI_FIRST_PAINT_TIMEOUT_MS) || FIRST_PAINT_TIMEOUT_MS,
): void {
  if (process.platform !== "win32" || !IN_PROCESS_GPU_REQUESTED) return;
  if (firstPaintConfirmed || firstPaintTimer) return;
  firstPaintTimer = setTimeout(() => {
    firstPaintTimer = null;
    if (firstPaintConfirmed) return;
    recordGpuFallback("no-first-paint");
    logEvent({
      level: "error",
      source: "app",
      event: "webview.no_first_paint",
      message: `渲染层首帧 ${timeoutMs}ms 未到达：界面很可能是白屏，下次启动改用默认 GPU 路径（7 天后自动重试 --in-process-gpu）`,
      detail: { timeoutMs },
    });
  }, timeoutMs);
  // 看门狗不该拖住退出流程（没有别的定时器时进程本该立刻结束）
  firstPaintTimer.unref?.();
}

/**
 * 渲染层首帧到达：停看门狗 + 清白屏标记，再走原来的露出逻辑。
 * `notifyUiFirstPaint` 的唯一入口，HMR / 刷新重复上报时是空操作。
 */
export function confirmUiFirstPaint(): void {
  if (!firstPaintConfirmed) {
    firstPaintConfirmed = true;
    if (firstPaintTimer) {
      clearTimeout(firstPaintTimer);
      firstPaintTimer = null;
    }
    if (IN_PROCESS_GPU_REQUESTED) clearGpuFallback();
  }
  revealMainWindowOnce();
}

/**
 * Dock 图标 reopen：macOS 点击 Dock 图标时 Electrobun 原生层触发 `reopen` 应用
 * 事件（devkit proc/native.ts 的 setAppReopenHandler）。主窗口的「关闭」被拦成
 * 隐藏（灵动岛常驻），系统只把应用切到前台、不会自己 show 窗口 —— 不监听这个
 * 事件，用户点图标就表现为「打不开主界面」。与 revealMainWindowOnce 不同，
 * 这里是用户主动唤起，可重复调用且每次都要真正执行显示动作。
 */export function showMainWindow(): { ok: boolean; error?: string } {
  try {
    const win = getWindowRef();
    win.unminimize?.();
    win.show();
    return { ok: true };
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "window.dock_reopen_failed",
      message: "Dock 图标 reopen 显示主窗口失败",
      detail: { error: String(e) },
    });
    return { ok: false, error: String(e) };
  }
}

/**
 * 把 `reopen` 事件绑到 showMainWindow。注册函数注入（Electrobun.events.on），
 * 单测用普通 EventEmitter 替身验证绑定与触发行为。
 */
export function registerDockReopenListener(
  on: (event: string, handler: () => void) => unknown,
): void {
  on("reopen", () => {
    showMainWindow();
  });
}
