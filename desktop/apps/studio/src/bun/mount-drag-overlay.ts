/**
 * 挂载文件「拖出销毁」覆盖窗（主进程拖拽域）。
 *
 * 为什么判定必须搬进主进程：岛是 NOACTIVATE 窗口且被 SetWindowRgn 裁形，
 * 光标一出岛 webview 就收不到任何指针事件 —— 「出岛松手 = 销毁」在窗口内
 * 的 pointer 逻辑里结构性做不到。这里用原生 16ms tick（readCursorPoint /
 * isMouseLeftDown / 岛窗 GetWindowRect）接管全部判定，与岛拖拽 / 宠物拖拽
 * 同一套手法。
 *
 * 覆盖窗是一个 ~220×220 的固定尺寸透明工具窗：webview 只负责把文件片 ghost
 * 画在窗口中央（armed 变红 + 销毁提示，松手爆炸），移动由 moveWindowPhys
 * 按物理像素居中钉在光标上 —— 零 DPI 换算误差。窗口本身挂 WS_EX_TRANSPARENT
 * 全穿透，绝不吞输入（吃掉松手 mouseup 是最坏情况）。
 *
 * 交互契约（用户拍板）：
 * - 长按 500ms（island-app.tsx 计时）→ islandMountDragStart → ghost 跟随；
 * - 拖出岛窗矩形（+4px 缓冲）→ armed：chip 变红 + 「松手销毁」；
 * - 岛外松手 → 覆盖窗原地播放爆炸 + unmountFile 卸载；
 * - 岛内松手 → 立即隐藏覆盖窗，取消归位；
 * - native 不可用 / busy → mountDragStart 返回 ok=false，岛回落窗口内逻辑。
 */

import { BrowserView, BrowserWindow, Screen } from "electrobun/bun";
import { getSetting } from "./db/settings";
import { unmountFile } from "./file-mount";
import { logEvent } from "./app-log";
import {
  isIslandNativeAvailable,
  isMouseLeftDown,
  moveWindowPhys,
  readCursorPoint,
  styleMountDragOverlay,
  windowRectPhys,
} from "./island-native";
import {
  isMountDragArmed,
  displayForPoint,
  type IslandRectPhys,
  type MountDragPhase,
  type MountDragPhasePayload,
} from "../shared/island";
import { resolveUILang, translate } from "../shared/i18n";
import type { AppRPC } from "./rpc";

/** 覆盖窗逻辑尺寸（正方形，ghost 居中，爆炸 120px canvas 也装得下）。 */
const MOUNT_DRAG_WIN = 220;
/** 爆炸动画 800ms + 收尾余量，之后主进程隐藏覆盖窗。 */
const EXPLODE_HOLD_MS = 1100;
/** 原生判不了左键状态时的拖拽守卫超时（island/pet 同款兜底）。 */
const DRAG_GUARD_TIMEOUT_MS = 20_000;

type MountDragDeps = {
  /** 岛窗矩形（物理像素）提供器 —— 逐帧读，岛弹簧尺寸变化不踩空。 */
  getIslandRect: () => IslandRectPhys | null;
  /** 拖拽结束通知岛窗（清挂载行暗化态）。 */
  notifyIsland: (mountId: string, destroyed: boolean) => void;
};

let deps: MountDragDeps | null = null;

export function configureMountDragOverlay(d: MountDragDeps): void {
  deps = d;
}

type OverlayWindow = BrowserWindow & {
  webview?: {
    rpc?: {
      send: { mountDragPhase: (payload: MountDragPhasePayload) => void };
    };
  };
};

type Session = {
  mountId: string;
  name: string;
  size: number;
};

let overlay: OverlayWindow | null = null;
let overlaySession: Session | null = null;
let dragTimer: ReturnType<typeof setInterval> | null = null;
let guardTimer: ReturnType<typeof setTimeout> | null = null;
let explodeTimer: ReturnType<typeof setTimeout> | null = null;
let phase: MountDragPhase = "drag";

function localizedHint(): string {
  const lang = resolveUILang(getSetting("UI_LANG") ?? "system");
  return translate(lang, "island.mountDrag.destroyHint");
}

function currentPayload(): MountDragPhasePayload {
  return {
    phase,
    name: overlaySession?.name ?? "",
    size: overlaySession?.size ?? 0,
    hint: localizedHint(),
  };
}

function pushPhase(): void {
  try {
    overlay?.webview?.rpc?.send.mountDragPhase(currentPayload());
  } catch {
    // webview 正在加载 / 窗口销毁：mountDragSync 请求兜底补拉。
  }
}

/** 覆盖窗自己的 RPC：只暴露 mountDragSync（webview 首帧拉 phase）。 */
function defineMountDragRPC() {
  return BrowserView.defineRPC<AppRPC>({
    maxRequestTime: 10_000,
    handlers: {
      requests: {
        mountDragSync: async () => currentPayload(),
      },
      messages: {},
    },
  });
}

/** 光标物理坐标 → 覆盖窗初始逻辑 frame（粗换算，首个 tick 校正）。 */
function initialFrame(cursor: { x: number; y: number }): {
  x: number;
  y: number;
} {
  try {
    const displays = Screen.getAllDisplays() as unknown as Parameters<typeof displayForPoint>[1];
    const display = displayForPoint(cursor, displays ?? []);
    const sf = (display as unknown as { scaleFactor?: number } | null)?.scaleFactor;
    const scale = sf && sf > 0 ? sf : 1;
    return {
      x: Math.round(cursor.x / scale - MOUNT_DRAG_WIN / 2),
      y: Math.round(cursor.y / scale - MOUNT_DRAG_WIN / 2),
    };
  } catch {
    return { x: cursor.x - MOUNT_DRAG_WIN / 2, y: cursor.y - MOUNT_DRAG_WIN / 2 };
  }
}

function ensureOverlayWindow(): OverlayWindow | null {
  if (overlay) return overlay;
  try {
    const created = new BrowserWindow({
      title: "YANZHITI Mount Drag",
      url: "views://mainview/mount-drag.html",
      rpc: defineMountDragRPC(),
      frame: { x: 0, y: 0, width: MOUNT_DRAG_WIN, height: MOUNT_DRAG_WIN },
      transparent: true,
      activate: false,
      hidden: true,
      titleBarStyle: "hidden",
      styleMask: {
        UtilityWindow: true,
        NonactivatingPanel: true,
        Titled: false,
        Closable: false,
        Miniaturizable: false,
        Resizable: false,
        Borderless: false,
        FullSizeContentView: true,
      },
    }) as unknown as OverlayWindow;
    overlay = created;

    // 系统侧关闭一律拒绝：覆盖窗生命周期由拖拽域管理，自己的销毁走
    // closeWindow（BrowserWindow.close()，绕过 will-close）不受影响。
    created.on("will-close", (event: unknown) => {
      const e = event as { data?: { id?: number }; response?: { allow: boolean } };
      e.response = { allow: false };
    });

    const hwnd = created.ptr;
    if (hwnd) styleMountDragOverlay(hwnd);
    created.setAlwaysOnTop(true);

    logEvent({
      level: "info",
      source: "app",
      event: "mount_drag.overlay_created",
      message: "挂载拖拽覆盖窗已创建",
      detail: { native: isIslandNativeAvailable() },
    });
    return created;
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "mount_drag.overlay_create_failed",
      message: "挂载拖拽覆盖窗创建失败",
      detail: { error: String(e) },
    });
    overlay = null;
    return null;
  }
}

function stopTick(): void {
  if (dragTimer) {
    clearInterval(dragTimer);
    dragTimer = null;
  }
  if (guardTimer) {
    clearTimeout(guardTimer);
    guardTimer = null;
  }
}

function hideOverlay(): void {
  try {
    overlay?.hide();
  } catch {
    // 窗口可能已在销毁。
  }
}

/** 会话结束统一收尾：停 tick、复位 phase，覆盖窗保留复用（隐藏不销毁）。 */
function endSession(): void {
  stopTick();
  if (explodeTimer) {
    clearTimeout(explodeTimer);
    explodeTimer = null;
  }
  overlaySession = null;
  phase = "drag";
}

/** 中止会话（岛窗销毁 / 退出）：连覆盖窗一起关掉。 */
export function shutdownMountDragOverlay(): void {
  endSession();
  const target = overlay;
  overlay = null;
  if (target) {
    try {
      target.close();
    } catch {
      // ignore
    }
  }
}

/** 16ms tick：左键已松 → 结束；否则跟随光标 + 出岛武装判定。 */
function dragTick(): void {
  if (!overlaySession) {
    endSession();
    hideOverlay();
    return;
  }
  // 松手判定首选物理左键（island/pet 拖拽同款兜底）。
  const leftDown = isMouseLeftDown();
  if (leftDown === false) {
    finishDrag();
    return;
  }
  const cursor = readCursorPoint();
  if (!cursor) return;
  const hwnd = overlay?.ptr;
  if (!hwnd) {
    // 覆盖窗异常：中止拖拽（不销毁文件），岛回落由 islandMountDragEnd 通知。
    const mountId = overlaySession.mountId;
    endSession();
    hideOverlay();
    try {
      deps?.notifyIsland(mountId, false);
    } catch {
      // ignore
    }
    return;
  }
  // 居中钉在光标上（窗口物理尺寸的一半在 moveWindowPhys 里按 rect 推不出来，
  // 直接用逻辑尺寸 ÷ 当前缩放比；跨屏误差只影响边界几帧，松手判定不依赖它）。
  try {
    const rect = windowRectPhys(hwnd);
    const halfW = rect ? (rect.right - rect.left) / 2 : MOUNT_DRAG_WIN / 2;
    const halfH = rect ? (rect.bottom - rect.top) / 2 : MOUNT_DRAG_WIN / 2;
    moveWindowPhys(hwnd, cursor.x - halfW, cursor.y - halfH);
  } catch {
    // 跟随失败继续判定，下一帧重试。
  }
  const rect = deps?.getIslandRect() ?? null;
  const armed = isMountDragArmed(cursor, rect);
  const nextPhase: MountDragPhase = armed ? "armed" : "drag";
  if (nextPhase !== phase) {
    phase = nextPhase;
    pushPhase();
  }
}

/** 松手：armed → 爆炸 + 卸载；否则取消归位。 */
function finishDrag(): void {
  const session = overlaySession;
  if (!session) return;
  const destroyed = phase === "armed";
  try {
    deps?.notifyIsland(session.mountId, destroyed);
  } catch {
    // ignore
  }
  if (destroyed) {
    phase = "explode";
    pushPhase();
    const ok = unmountFile(session.mountId);
    logEvent({
      level: ok ? "info" : "warn",
      source: "app",
      event: "mount_drag.destroyed",
      message: ok
        ? `挂载文件拖出销毁: ${session.name} → ${session.mountId}`
        : `挂载文件拖出销毁，但卸载失败: ${session.mountId}`,
      detail: { mountId: session.mountId, name: session.name, size: session.size },
    });
    // 爆炸动画播完（800ms）+ 余量后隐藏覆盖窗；窗口保留复用。
    explodeTimer = setTimeout(() => {
      hideOverlay();
      endSession();
    }, EXPLODE_HOLD_MS);
    stopTick();
    // 守卫兜底：万一 explodeTimer 因窗口销毁没触发，20s 后强制复位。
    guardTimer = setTimeout(() => {
      hideOverlay();
      endSession();
    }, DRAG_GUARD_TIMEOUT_MS);
  } else {
    hideOverlay();
    endSession();
    logEvent({
      level: "info",
      source: "app",
      event: "mount_drag.cancelled",
      message: `挂载文件拖拽取消（岛内松手）: ${session.mountId}`,
      detail: { mountId: session.mountId, name: session.name },
    });
  }
}

/**
 * 发起拖拽（岛 webview 长按 500ms 后调用）。返回 ok=false 时岛回落窗口内
 * 本地拖拽逻辑，不视为故障。
 */
export function mountDragStart(p: { mountId: string; name: string; size: number }): {
  ok: boolean;
  error?: string;
} {
  if (overlaySession) return { ok: false, error: "busy" };
  if (!isIslandNativeAvailable()) return { ok: false, error: "native" };
  const cursor = readCursorPoint();
  if (!cursor) return { ok: false, error: "native" };
  const win = ensureOverlayWindow();
  if (!win) return { ok: false, error: "native" };

  overlaySession = { mountId: p.mountId, name: p.name, size: p.size };
  phase = "drag";

  // 先按光标就位（物理像素）、显示，再起 tick —— 首帧 ghost 就压在光标下，
  // 不会从 (0,0) 飞过来。窗口隐藏期间 webview 可能在加载，phase 由
  // mountDragSync 请求兜底补拉。
  try {
    const hwnd = win.ptr;
    if (hwnd) {
      const rect = windowRectPhys(hwnd);
      const halfW = rect ? (rect.right - rect.left) / 2 : MOUNT_DRAG_WIN / 2;
      const halfH = rect ? (rect.bottom - rect.top) / 2 : MOUNT_DRAG_WIN / 2;
      moveWindowPhys(hwnd, cursor.x - halfW, cursor.y - halfH);
    } else {
      // hwnd 还没就绪（极少）：用逻辑坐标粗定位，tick 里持续校正。
      const frame = initialFrame(cursor);
      win.setFrame(frame.x, frame.y, MOUNT_DRAG_WIN, MOUNT_DRAG_WIN);
    }
  } catch {
    // 定位失败不阻塞：tick 下一帧会校正。
  }
  win.showInactive();
  pushPhase();

  if (dragTimer) clearInterval(dragTimer);
  dragTimer = setInterval(dragTick, 16);
  if (guardTimer) clearTimeout(guardTimer);
  guardTimer = setTimeout(() => {
    if (overlaySession) finishDrag();
  }, DRAG_GUARD_TIMEOUT_MS);

  logEvent({
    level: "info",
    source: "app",
    event: "mount_drag.start",
    message: `挂载文件开始拖出: ${p.name} → ${p.mountId}`,
    detail: { mountId: p.mountId, name: p.name, size: p.size },
  });
  return { ok: true };
}
