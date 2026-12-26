/**
 * Windows 原生风格的窗口控制（最小化 / 最大化-还原 / 关闭）。
 *
 * 为什么自己实现「伪最大化」而不用 `BrowserWindow.maximize()`：
 * ElectroBun 在 Windows 上的原生 maximize 会把窗口铺满**整块屏幕**、
 * 盖住任务栏（原生应用最大化应止于工作区）。这里改为：
 *   - 最大化 = 帧设到「系统工作区按非客户区边框外扩」的位置（见
 *     webview-bounds.maximizedTargetFrame 的根因注释：hiddenInset 窗口保留
 *     左右/底部 8px 边框，只把帧设到工作区会让内容比工作区小一圈）；
 *   - 还原   = `setFrame` 回最大化前保存的位置与尺寸（落 diag.window_restore 日志）；
 *   - 期间用户手动拖动 / Aero Snap 到别的位置，下一次「最大化」会以当前帧为新基准。
 *
 * 坐标空间：ElectroBun 的 setFrame / getFrame 与 Screen API 均为逻辑坐标（DIPs），
 * 任何 DPI 下一致；工作区优先取 Screen API（getAllDisplays 的 workArea）。
 * FFI GetMonitorInfoW 返回物理像素，仅作 Screen API 不可用时的回退（100% DPI 下
 * 与逻辑值一致）。不用 SystemParametersInfoW(SPI_GETWORKAREA)：实测在 bun 1.3.9 的
 * FFI 下恒返回 0（GetSystemMetrics 正常，唯独它失败，原因不明），GetMonitorInfoW 一次就成。
 */
import { dlopen, ptr } from "bun:ffi";
import { Screen } from "electrobun/bun";
import { logEvent } from "./app-log";
import { getWindowRef } from "./window";
import {
  isMinimizedFrame,
  maximizedTargetFrame,
  shouldResyncWebviewBounds,
  type Frame,
  type FrameInsets,
} from "./webview-bounds";

const MONITOR_DEFAULTTONEAREST = 2;

// 惰性加载：本模块被 index.ts / rpc/index.ts 静态 import，顶层 dlopen 在
// Linux/macOS 上会直接抛错把主进程拖垮。只在 win32 分支里真正调用时才加载。
type User32 = {
  symbols: {
    MonitorFromRect: (rect: unknown, flags: number) => number | null;
    GetMonitorInfoW: (monitor: unknown, info: unknown) => number;
    GetClientRect: (hwnd: unknown, rect: unknown) => number;
    GetWindowRect: (hwnd: unknown, rect: unknown) => number;
    ClientToScreen: (hwnd: unknown, point: unknown) => number;
    SendMessageW: (hwnd: unknown, msg: number, wParam: number, lParam: number) => number;
  };
};

let user32Cache: User32 | null = null;

function user32(): User32 {
  if (!user32Cache) {
    user32Cache = dlopen("user32.dll", {
      MonitorFromRect: { args: ["ptr", "u32"], returns: "ptr" },
      GetMonitorInfoW: { args: ["ptr", "ptr"], returns: "i32" },
      GetClientRect: { args: ["ptr", "ptr"], returns: "i32" },
      GetWindowRect: { args: ["ptr", "ptr"], returns: "i32" },
      ClientToScreen: { args: ["ptr", "ptr"], returns: "i32" },
      SendMessageW: { args: ["ptr", "u32", "u64", "u64"], returns: "i64" },
    }) as unknown as User32;
  }
  return user32Cache;
}

/** WM_SIZE 消息（见下 `nudgeWebViewResize` 说明）。 */
const WM_SIZE = 0x0005;
/**
 * 把 WM_SIZE 的 lParam 打包成 MAKELONG(width, height)。
 * Windows WM_SIZE 的 lParam 单维只有 16 位（与系统自身一致）；超宽 / 超高屏单维超过
 * 65535 时返回 null，让调用方跳过、靠标准最大化路径。用 BigInt 构造避免 JS 32 位有符号
 * 移位把高位变成负数、进而被 FFI 当成错误的无符号值。
 */
export function packWmSizeLParam(width: number, height: number): number | null {
  if (width <= 0 || height <= 0) return null;
  if (width > 0xffff || height > 0xffff) return null;
  const lParam = (BigInt(height) << 16n) | (BigInt(width) & 0xffffn);
  return Number(lParam);
}

/** 最大化前的窗口位置 / 尺寸（「还原」的落点）。 */
let savedFrame: Frame | null = null;

const closeEnough = (a: number, b: number) => Math.abs(a - b) <= 8;

/** ElectroBun Screen API 的显示器信息（逻辑坐标 DIPs，与 setFrame / getFrame 同坐标系）。 */
type LogicalDisplay = {
  bounds: Frame;
  workArea: Frame;
  scaleFactor: number;
  isPrimary: boolean;
};

/**
 * 窗口当前所在的显示器（逻辑坐标）。
 * 以窗口帧中心点的落点判定 —— 与 Windows 原生最大化行为一致（落在窗口占多数的那块屏）；
 * 中心点不在任何显示器内时（窗口被拖到屏幕外），回退到中心点最近的显示器。
 */
function displayForFrame(frame: Frame): LogicalDisplay | null {
  try {
    const displays = Screen.getAllDisplays();
    if (!displays.length) return null;
    const cx = frame.x + frame.width / 2;
    const cy = frame.y + frame.height / 2;
    for (const d of displays) {
      const b = d.bounds;
      if (cx >= b.x && cx < b.x + b.width && cy >= b.y && cy < b.y + b.height) {
        return {
          bounds: b,
          workArea: d.workArea,
          scaleFactor: d.scaleFactor,
          isPrimary: d.isPrimary,
        };
      }
    }
    let best = displays[0]!;
    let bestDist = Infinity;
    for (const d of displays) {
      const b = d.bounds;
      const dx = Math.max(b.x - cx, 0, cx - (b.x + b.width));
      const dy = Math.max(b.y - cy, 0, cy - (b.y + b.height));
      const dist = dx * dx + dy * dy;
      if (dist < bestDist) {
        bestDist = dist;
        best = d;
      }
    }
    return {
      bounds: best.bounds,
      workArea: best.workArea,
      scaleFactor: best.scaleFactor,
      isPrimary: best.isPrimary,
    };
  } catch {
    return null;
  }
}

/**
 * 窗口是否铺满了整块显示器（含任务栏区域）。
 * Windows 原生应用最大化应止于工作区；铺满整块屏说明走了系统原生最大化路径
 * （Aero Snap 拖到顶部 / Win+↑ / 双击标题栏），而 native 层 WM_GETMINMAXINFO 的
 * 工作区限制只保护 WS_POPUP 窗口，本应用窗口（Titled）不受保护 —— 底部会被任务栏挡住。
 */
function isCoveringFullDisplay(frame: Frame, display: LogicalDisplay): boolean {
  const b = display.bounds;
  return (
    closeEnough(frame.x, b.x) &&
    closeEnough(frame.y, b.y) &&
    closeEnough(frame.width, b.width) &&
    closeEnough(frame.height, b.height)
  );
}

/**
 * 当前窗口所在显示器的工作区（排除任务栏），逻辑坐标（DIPs）。
 * 优先 ElectroBun Screen API —— 与 setFrame / getFrame 同坐标系，任何 DPI 下都正确；
 * Screen API 不可用时回退 FFI GetMonitorInfoW（物理像素，仅 100% DPI 下与逻辑值一致）。
 */
function workArea(): Frame | null {
  try {
    const display = displayForFrame(getWindowRef().getFrame());
    if (display && display.workArea.width > 0 && display.workArea.height > 0) {
      return display.workArea;
    }
  } catch {
    // fall through to FFI 回退
  }
  return workAreaViaFFI();
}

/**
 * FFI 回退：GetMonitorInfoW 的 rcWork（物理像素）。
 * 仅在 Screen API 不可用时使用；100% DPI 下与逻辑坐标一致，非 100% DPI 下会有偏差。
 * 不用 SystemParametersInfoW(SPI_GETWORKAREA)：实测在 bun 1.3.9 的 FFI 下恒返回 0
 * （GetSystemMetrics 正常，唯独它失败，原因不明），GetMonitorInfoW 一次就成。
 */
function workAreaViaFFI(): Frame | null {
  if (process.platform !== "win32") return null;
  try {
    const u = user32();
    const f = getWindowRef().getFrame();
    // RECT { left, top, right, bottom }
    const rect = new Int32Array([
      f.x,
      f.y,
      f.x + Math.max(f.width, 1),
      f.y + Math.max(f.height, 1),
    ]);
    const hmon = u.symbols.MonitorFromRect(ptr(rect), MONITOR_DEFAULTTONEAREST);
    if (!hmon) return null;
    // MONITORINFO { cbSize + rcMonitor(16) + rcWork(16) + dwFlags } = 40 字节
    const info = new ArrayBuffer(40);
    const dw = new Int32Array(info);
    dw[0] = 40;
    if (!u.symbols.GetMonitorInfoW(hmon, ptr(info))) return null;
    const l = dw[5],
      t = dw[6],
      r = dw[7],
      b = dw[8];
    if (l === undefined || t === undefined || r === undefined || b === undefined) return null;
    if (r <= l || b <= t) return null;
    return { x: l, y: t, width: r - l, height: b - t };
  } catch {
    return null;
  }
}

/**
 * 当前窗口的非客户区边框内缩（逻辑坐标）。
 * 实测：ElectroBun hiddenInset 窗口的客户区 = 帧减去「左右各 8px、底部 8px」的
 * WS_THICKFRAME 边框，顶部为 0（WM_NCCALCSIZE 已去掉标题栏）。度量随 DPI 缩放，
 * 所以每次实时测量（GetWindowRect / GetClientRect / ClientToScreen，物理像素），
 * 再除以所在显示器的 scaleFactor 折算回逻辑坐标 —— 与 setFrame / Screen API 同空间。
 *
 * 返回 null 表示度量不可信（最小化坐标 / 越界值 / FFI 失败），调用方退回
 * 「帧 = 工作区」的旧行为（内容小一圈但可用），见 maximizedTargetFrame 的降级约定。
 */
function frameInsetsLogical(scale: number): FrameInsets | null {
  if (process.platform !== "win32") return { left: 0, top: 0, right: 0, bottom: 0 };
  try {
    const u = user32();
    const win = getWindowRef();
    const hwnd = win.ptr;
    if (!hwnd) return null;
    if (isMinimizedFrame(win.getFrame())) return null;
    const wr = new Int32Array(4); // 帧：left, top, right, bottom（物理）
    const cr = new Int32Array(4); // 客户区：0,0,right,bottom
    const pt = new Int32Array(2); // 客户区原点 (0,0) 的屏幕坐标
    if (!u.symbols.GetWindowRect(hwnd, ptr(wr))) return null;
    if (!u.symbols.GetClientRect(hwnd, ptr(cr))) return null;
    if (!u.symbols.ClientToScreen(hwnd, ptr(pt))) return null;
    const fw = wr[2]! - wr[0]!;
    const fh = wr[3]! - wr[1]!;
    const cw = cr[2]!;
    const ch = cr[3]!;
    if (fw <= 0 || fh <= 0 || cw <= 0 || ch <= 0 || cw > fw || ch > fh) return null;
    const left = pt[0]! - wr[0]!;
    const top = pt[1]! - wr[1]!;
    const right = fw - cw - left;
    const bottom = fh - ch - top;
    if (left < 0 || top < 0 || right < 0 || bottom < 0) return null;
    if (scale <= 0 || !Number.isFinite(scale)) return null;
    return {
      left: left / scale,
      top: top / scale,
      right: right / scale,
      bottom: bottom / scale,
    };
  } catch {
    return null;
  }
}

/** 「最大化」目标帧：工作区按非客户区边框外扩，让客户区（内容）恰好铺满工作区。 */
function maximizedTarget(area: Frame): Frame {
  const scale = displayForFrame(getWindowRef().getFrame())?.scaleFactor ?? 1;
  return maximizedTargetFrame(area, frameInsetsLogical(scale));
}

/** 当前窗口是否已铺满工作区（即我们的「最大化」态）。 */
function isPseudoMaximized(): boolean {
  const area = workArea();
  if (!area) return false;
  const f = getWindowRef().getFrame();
  const target = maximizedTarget(area);
  return (
    closeEnough(f.x, target.x) &&
    closeEnough(f.y, target.y) &&
    closeEnough(f.width, target.width) &&
    closeEnough(f.height, target.height)
  );
}

function setWinFrame(f: Frame) {
  getWindowRef().setFrame(f.x, f.y, f.width, f.height);
}

/**
 * 最大化后强制 WebView2 重新铺满窗口（自愈）。
 *
 * **根因**：ElectroBun 在 Windows 上用 WebView2 承载前端，而 WebView2 是**异步创建**的。
 * 若窗口在 WebView2 就绪之前就被最大化，那条 WM_SIZE 会被原生层丢掉，WebView2 最终按
 * 建窗时的尺寸（900×700）落地 —— 于是窗口最大化了、内容却挤在左上角，右侧 / 底部留白，
 * 直到下一次真实的窗口尺寸变化（拖动边缘）才追上。早期 ElectroBun 运行时（≤1.18.1）
 * 尤其明显；2.0.2+ 已有「控制器未就绪时暂存 resize」的修复，但本自愈对任何版本都零成本生效、
 * 且对已经正确的运行时是幂等空操作。
 *
 * **做法**：最大化（setFrame 到工作区）之后，向容器窗口合成一条 WM_SIZE，lParam 携带
 * 当前 `GetClientRect` 的真实客户区尺寸。这与系统在真实最大化时发出的 WM_SIZE **完全等价**
 * （lParam 同样取设备像素客户区），因此坐标空间零风险；容器窗口过程据此重新把全尺寸
 * WebView2 的边界设为当前客户区，内容即铺满。lParam 单维超过 65535（超宽 / 超高屏）时
 * 系统自身也用不了 16 位宽高，这里直接跳过、靠标准最大化路径。
 */
function nudgeWebViewResize() {
  if (process.platform !== "win32") return;
  try {
    const u = user32();
    const win = getWindowRef();
    const hwnd = win.ptr;
    if (!hwnd) return;
    const rect = new Int32Array(4); // left, top, right, bottom
    if (!u.symbols.GetClientRect(hwnd, ptr(rect))) return;
    const w = rect[2]! - rect[0]!;
    const h = rect[3]! - rect[1]!;
    if (w <= 0 || h <= 0) return;
    if (w > 0xffff || h > 0xffff) return;
    // lParam = MAKELONG(width, height)
    const lParam = packWmSizeLParam(w, h);
    if (lParam === null) return;
    u.symbols.SendMessageW(hwnd, WM_SIZE, 0, lParam);
  } catch {
    // 自愈失败不影响最大化本身（窗口仍是可用的 900×700 / 工作区尺寸）
  }
}

export function windowMinimize() {
  try {
    getWindowRef().minimize();
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "window.minimize_failed",
      message: e instanceof Error ? e.message : String(e),
    });
  }
}

/** 最大化（不切换）：已铺满工作区时是空操作。启动时的默认最大化用这个。 */
export function windowMaximize(): { maximized: boolean } {
  try {
    const win = getWindowRef();
    const area = workArea();
    if (!area) {
      logEvent({
        level: "warn",
        source: "app",
        event: "window.maximize_no_workarea",
        message: "拿不到工作区，回退原生 maximize",
        detail: { frame: win.getFrame() },
      });
      win.maximize();
      return { maximized: true };
    }
    if (isPseudoMaximized()) return { maximized: true };
    const cur = win.getFrame();
    // 当前帧若已是「盖住任务栏的全屏态」（系统最大化路径），不能作为还原落点 ——
    // 还原回去会被看门狗再次纠正回工作区，用户就永远退不出最大化了。
    const curDisplay = displayForFrame(cur);
    if (!curDisplay || !isCoveringFullDisplay(cur, curDisplay)) {
      savedFrame = cur;
    }
    // 目标帧 = 工作区按非客户区边框外扩（见 maximizedTargetFrame 的根因注释）：
    // 让客户区（WebView2 内容）恰好铺满工作区，边框留在屏幕外 / 任务栏后面。
    const target = maximizedTarget(area);
    setWinFrame(target);
    // WebView2 自愈：见 `nudgeWebViewResize`。必须在 setFrame 之后调用。
    nudgeWebViewResize();
    logEvent({
      level: "info",
      source: "app",
      event: "diag.window_maximize",
      message: `maximize -> ${target.width}x${target.height}+${target.x}+${target.y}`,
      detail: { area, target, savedFrame },
    });
    return { maximized: true };
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "window.maximize_failed",
      message: e instanceof Error ? e.message : String(e),
    });
    return { maximized: false };
  }
}

export function windowToggleMaximize(): { maximized: boolean } {
  try {
    if (isPseudoMaximized()) {
      const f = savedFrame ?? { x: 120, y: 120, width: 900, height: 700 };
      const from = getWindowRef().getFrame();
      setWinFrame(f);
      savedFrame = null;
      // 还原路径必须落日志：曾因这里不留痕，排查"点击最大化行为不符"时
      // 无法把用户点击与帧变化对上（2026-11-04 排障教训）。
      logEvent({
        level: "info",
        source: "app",
        event: "diag.window_restore",
        message: `restore -> ${f.width}x${f.height}+${f.x}+${f.y}`,
        detail: { from },
      });
      return { maximized: false };
    }
    return windowMaximize();
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "window.toggle_failed",
      message: e instanceof Error ? e.message : String(e),
    });
    return { maximized: false };
  }
}

export function windowClose() {
  try {
    // 必须走 requestClose：BrowserWindow.close() 直接调原生 closeWindow，绕过
    // `will-close` 事件 —— 主窗口会被真正销毁（灵动岛就失去了入口）。
    // requestClose 才会触发窗口的关闭请求，让 index.ts 的 will-close 把它拦成隐藏。
    getWindowRef().requestClose();
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "window.close_failed",
      message: e instanceof Error ? e.message : String(e),
    });
  }
}

export function windowState(): { maximized: boolean } {
  try {
    return { maximized: isPseudoMaximized() };
  } catch {
    return { maximized: false };
  }
}

/**
 * 看门狗：窗口几何在任何"绕过 setFrame 的途径"下变化后，重发一次 setFrame 让
 * WebView2 内容尺寸重新对齐。
 *
 * **根因**（2026-10-14 实测定位，详见 webview-bounds.ts）：ElectroBun 只在
 * `setWindowFrame` 路径里更新 WebView2 内容尺寸。用户拖边框 / Aero Snap / 外部
 * SetWindowPos 改变窗口大小后，内容子窗口保持旧尺寸，页面视口大于可见区域 ——
 * 底部锚定的输入区、系统监控卡被裁掉（用户报障"输出框显示不全"）。
 * 实测：对当前帧重发一次 setFrame（帧值不变也会重算内容尺寸）即可对齐，
 * 因此轮询到几何变化就重发；对相同帧重发是幂等空操作，无副作用。
 *
 * 启动后的前几秒额外做几次无条件重发：兜住"初始最大化时内容尺寸就没对上"的
 * 情况（非 100% DPI 下出现过内容层比客户区高约 70 物理像素的现场）。
 *
 * @returns 定时器句柄（主进程生命周期内常驻，一般不需要清除）。
 */
export function startWebviewBoundsWatchdog(intervalMs = 600): ReturnType<typeof setInterval> {
  // WebView2（Windows 渲染器）专用的看门狗；Linux/macOS 的渲染器没有这个 bug。
  if (process.platform !== "win32") {
    return setInterval(() => {}, 60000);
  }
  let lastKnownFrame: Frame | null = null;
  let startupBurstLeft = 12; // 启动爆发期：前 ~7 秒每次轮询都无条件重发一次

  return setInterval(() => {
    try {
      const win = getWindowRef();
      const cur = win.getFrame();
      const burst = startupBurstLeft > 0;
      if (burst) startupBurstLeft--;

      // 任务栏保护：窗口铺满整块显示器（盖住任务栏）时拉回工作区。
      // 覆盖所有绕过伪最大化的全屏路径：Aero Snap 拖顶 / Win+↑ / 双击标题栏 /
      // 外部 SetWindowPos —— 这些路径 native 层不限制到工作区（仅 WS_POPUP 受保护）。
      // 不把全屏帧记为还原落点（否则还原回去又被纠正，死循环）；已伪最大化时跳过。
      if (!isMinimizedFrame(cur)) {
        const display = displayForFrame(cur);
        if (display && isCoveringFullDisplay(cur, display)) {
          const area = display.workArea;
          // 已在工作区（任务栏自动隐藏时 workArea == bounds）则无需纠正
          const alreadyAtWorkArea =
            closeEnough(cur.x, area.x) &&
            closeEnough(cur.y, area.y) &&
            closeEnough(cur.width, area.width) &&
            closeEnough(cur.height, area.height);
          if (area.width > 0 && area.height > 0 && !alreadyAtWorkArea) {
            setWinFrame(area);
            nudgeWebViewResize();
            lastKnownFrame = area;
            logEvent({
              level: "info",
              source: "app",
              event: "diag.window_taskbar_guard",
              message: `full-display ${cur.width}x${cur.height}+${cur.x}+${cur.y} -> work area ${area.width}x${area.height}+${area.x}+${area.y}`,
              detail: { frame: cur, area },
            });
            return;
          }
        }
      }

      const resync = burst || shouldResyncWebviewBounds(lastKnownFrame, cur);
      lastKnownFrame = cur;
      if (!resync) return;
      win.setFrame(cur.x, cur.y, cur.width, cur.height);
      logEvent({
        level: "info",
        source: "app",
        event: "diag.webview_bounds_resync",
        message: `resync -> ${cur.width}x${cur.height}+${cur.x}+${cur.y}`,
        detail: { startupBurst: burst },
      });
    } catch {
      // 窗口引用尚未就绪 / 窗口已关闭：静默等下一轮。
    }
  }, intervalMs);
}
