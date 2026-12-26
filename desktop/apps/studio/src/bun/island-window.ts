/**
 * 灵动岛窗口的生命周期、几何与动效。
 *
 * 与参考实现 `xiaotang-daozai` 对齐的部分：
 * - 药丸 163×30、面板 419×140、顶部外翻肩、底部大圆角、纯黑岛体；
 * - 悬停意图 0.20s 才展开、移出 0.12s 才收起；
 * - 展开用 {k:330, ζ:0.70} / {k:290, ζ:0.74} 弹簧（会轻微过冲），收起用 {k:620, ζ:1.0}
 *   临界阻尼；等待展开期间先按 {k:420, ζ:0.8} 胀大（宽 ×1.075、厚 ×1.13）。
 *
 * 与参考实现的差异：那边是一块固定 960×270 的透明 egui 画布，我们这边窗口始终
 * 贴合「岛形包围盒」，用 `SetWindowRgn` 按同一个 `islandOutline()` 裁形 ——
 * 形状与命中区域由同一份数据生成，不存在「看着圆、点着方」。
 *
 * 其它硬约束：
 * - ex-style 只在岛 HWND 上改（NOACTIVATE / TOOLWINDOW），主 UI 不受影响。
 * - 窗口不提供拖动区域；位置由设置（显示器 / 停靠 / 偏移）算出。
 * - 显示器与 DPI 走 100ms 轮询兜底（阶段 0 实测该开销 0.2~0.7ms，可接受）。
 * - 总开关关闭即销毁窗口与所有定时器，不留后台实例。
 * - ISLAND_ENABLED 是 account 作用域：账号库切换后必须重评，本模块订阅
 *   onAccountSettingsRebind，不依赖设置页 / 托盘手动触发。
 */

import { BrowserView, BrowserWindow, Screen, type Display } from "electrobun/bun";
import { getSetting, onAccountSettingsRebind, updateSettings } from "./db/settings";
import { logEvent } from "./app-log";
import * as Agent from "./agent";
import * as Backup from "./backup";
import * as Translate from "./translate";
import { cancelInstall } from "./skills/installer";
import {
  listPendingPermissions,
  onPermissionRequest,
  onPermissionSettled,
  respondPermission,
} from "./agent-interactions";
import { resolveReviewItem } from "./agent-hitl-panel";
import * as ServerManager from "./server-manager";
import { downloadManager } from "./download-manager";
import { getWindowRef, openMainAt, revealMainWindowOnce } from "./window";
import * as Knowledge from "./knowledge";
import { mountFileFromContent, unmountFile, clearMounts, listMounts } from "./file-mount";
import {
  configureMountDragOverlay,
  mountDragStart,
  shutdownMountDragOverlay,
} from "./mount-drag-overlay";
import { prewarmPetWindow, releasePetFromIsland, removePetForIslandOff } from "./pet-window";
import { setIslandPetSpeaker, petSpeakStatusNotice } from "./pet-speech";
import { markNotificationsRead, notify, unreadNotificationCount } from "./notifications";
import type { AppRPC } from "./rpc";
import { isPetQuietHour, type PetSpeech } from "../shared/pet";
import {
  ISLAND_BAR,
  displayForPoint,
  dragDockPick,
  dragOffsetPct,
  islandPlacement,
  islandFrameUnclamped,
  islandAnchorRect,
  islandWindowSize,
  type IslandDock,
  type IslandDisplayInfo,
  type IslandLayout,
  type IslandSnapshot,
} from "../shared/island";
import { IslandMotion } from "./island-motion";
import {
  applyIslandRegion,
  cursorInsideFrame,
  cgPointToLogical,
  disableDwmBorder,
  ensureIslandWindowStyle,
  ensureWindowAboveMenuBar,
  islandFrameScale,
  isForegroundFullscreen,
  isIslandNativeAvailable,
  lastStyleDiag,
  menuBarRaiseDiag,
  readCursorPoint,
  readCursorState,
  shouldRunIslandMenuBarRaise,
  shouldNativeReframeForTopDock,
  shouldBuildIslandBorderless,
  isMouseLeftDown,
  nudgeIslandWebViewSize,
  readWindowExStyle,
  registerIslandFileDrop,
  styleIslandWindow,
  windowRectPhys,
} from "./island-native";
import {
  getIslandSnapshot,
  isIslandEnabled,
  refreshIslandSnapshot,
  setIslandSender,
  startIslandState,
} from "./island-state";
import { expectedCssViewport, shouldResyncContentBounds } from "./webview-bounds";

type IslandRpc = {
  send: {
    islandState: (snapshot: IslandSnapshot) => void;
    islandLayout: (layout: IslandLayout) => void;
    /** 岛宠一体 B8：白泽在家开口（回合完成），走岛窗自己的 transport。 */
    islandPetSpeak: (speech: PetSpeech) => void;
    /** 挂载文件拖出销毁结束（清挂载行暗化态）。 */
    islandMountDragEnd: (msg: { mountId: string; destroyed: boolean }) => void;
  };
};

type IslandWindow = BrowserWindow & {
  webview?: { rpc?: IslandRpc };
};

/**
 * 弹簧与展开/收起状态机已抽取到纯模块 `island-motion.ts`（规范：
 * docs/island-motion-spec.md），使其可在 bun test 里逐帧单测。本模块持有唯一
 * 实例；bodyW/bodyH 是实例弹簧的别名，落帧 / 区域裁形 / 视口对账路径不变。
 */
const motion = new IslandMotion();
/** 岛体弹簧别名（宽 / 厚）：applySpringFrame、区域裁形、视口对账等逐帧消费。 */
const bodyW = motion.bodyW;
const bodyH = motion.bodyH;

type Config = {
  url: string;
};

/**
 * 岛窗口的独立 RPC。
 *
 * 不能与主窗口共用同一份 `appRPC`：Electrobun 建窗时会把 rpc 对象的 transport
 * 绑到当前 webview（`BrowserView.initializeRpcTransport` → `setTransport`），
 * 两个窗口共用一个实例时，后建的岛会把主窗口的 transport 顶掉 —— 主 UI 发出的
 * 请求拿不到响应（表现就是启动后一直「正在连接主进程…」）。
 * 岛只声明自己真正用到的请求；消息（`islandState` / `islandLayout`）由岛窗口
 * 自己的 transport 推。
 */
/** 岛内启动失败的最近一条错误（30s 内同错不重复通知）。 */
let lastStartError: { message: string; at: number } | null = null;

function defineIslandRPC() {
  return BrowserView.defineRPC<AppRPC>({
    handlers: {
      requests: {
        // 主题四轴：挂件冷启动时主动拉一次权威值（不暴露其它设置）。
        getTheme: async () => ({
          mode: getSetting("UI_THEME"),
          pack: getSetting("UI_THEME_PACK"),
          surface: getSetting("UI_THEME_SURFACE"),
          style: getSetting("UI_THEME_STYLE"),
        }),
        showMainWindow: async () => {
          const target = getWindowRef();
          try {
            revealMainWindowOnce();
            target?.unminimize?.();
            target?.show();
          } catch {
            return { ok: false };
          }
          return { ok: true };
        },
        getIslandState: async () => {
          // webview 重载（渲染进程崩溃恢复 / 页面刷新）后只有快照、没有几何：
          // islandLayout 只在尺寸变化时推，这里补推一次当前布局，避免「窗口
          // 已经展开、内容仍按收起态排版」的静默错位。
          pushLayout(true);
          return getIslandSnapshot();
        },
        // 岛宠一体 B6：按下岛上的白泽 → 拖出化鹏（宠物窗接管，岛上的白泽收进空窝）。
        petGrab: async () => releasePetFromIsland(),
        /**
         * 输入链路心跳（正式门禁，不是临时埋点）：webview 的原生 capture 层
         * 上报收到的指针事件。与 React 合成事件无关，能一刀切回答「鼠标事件
         * 到底有没有进 webview」—— 排查「看得见、点不到」时唯一可信的证据。
         */
        diagWebEvent: async ({ kind, target }) => {
          logEvent({
            level: "info",
            source: "app",
            event: "island.diag_web",
            message: `${kind} -> ${target}`,
            detail: { kind, target },
          });
          return { ok: true };
        },
        /**
         * 输入视口对账门禁：webview 上报页面视口与舞台命中矩形，与窗口客户区
         * 比对。不一致说明 WebView2 的内容/输入面没跟上窗口放大（原生几何全对
         * 也照样会坏），自动重发 setFrame 校正并落 app.log；连续 3 轮仍不一致
         * 升到 error 级一次（此后降回 warn —— 不收敛时每轮 error 只会刷日志，
         * 根因修不靠音量），避免「静默坏掉但没人知道」。
         */
        islandViewport: async (report) => {
          // 放在所有 guard 之前：证明页面 JS 在跑 + RPC 双向通。每个窗口只记一次，
          // 不会把 300ms 心跳变成日志洪流。
          if (!viewportOnlineLogged) {
            viewportOnlineLogged = true;
            logEvent({
              level: "info",
              source: "app",
              event: "island.viewport_online",
              message: "岛页面视口心跳已上线（页面 JS + RPC 均可用）",
              detail: { report },
            });
          }
          // 动画期间页面视口天然滞后窗口一帧（实测 347×165 vs 370×184），
          // 属正常过程值，不是故障。只在弹簧落位后对账，否则会误报并把
          // setFrame 打成洪流 —— 恰恰是我们要根治的那种高频重发。
          if (!bodyW.settled(0.05) || !bodyH.settled(0.05)) return { ok: true };
          const display = resolveDisplay();
          // 期望值必须在**页面 CSS 像素**里比对（见 expectedCssViewport 的注释）：
          // 210% 缩放屏上 ElectroBun 的 scaleFactor=2 与 Chromium 的 dpr=2.1 不一致，
          // 页面视口恒等于逻辑帧 ×0.952 —— 直接拿逻辑帧当期望值会让对账永远不收敛。
          // display 拿不到时退回 dpr 当缩放（比值 1，旧行为）。
          const expected = lastFrame
            ? expectedCssViewport(lastFrame, display?.scaleFactor ?? report.dpr, report.dpr)
            : null;
          if (!expected) return { ok: true };
          if (shouldResyncContentBounds(report, expected)) {
            viewportMismatchStreak += 1;
            logEvent({
              // error 只在 streak 首次到 3 时发一次，之后降回 warn：真正的不收敛
              // 靠换算修复保证不出现，靠刷 error 是找不到根因的。
              level: viewportMismatchStreak === 3 ? "error" : "warn",
              source: "app",
              event: "island.viewport_mismatch",
              message: "岛页面视口与窗口客户区不一致，重发 setFrame 校正输入面",
              detail: { report, expected, streak: viewportMismatchStreak },
            });
            resyncIslandContentBounds("viewport_mismatch");
          } else {
            if (viewportMismatchStreak > 0) {
              logEvent({
                level: "info",
                source: "app",
                event: "island.viewport_recovered",
                message: "岛页面视口已对齐窗口客户区",
                detail: { report, expected },
              });
            }
            viewportMismatchStreak = 0;
          }
          return { ok: true };
        },
        // B15 拖岛换位：按住头带拖动，松手后停靠边 / 偏移持久化到设置。
        islandDragArm: async () => islandDragArmPress(),
        islandDragStart: async () => islandDragStart(),
        islandDragEnd: async () => islandDragEnd(),
        // 深链：岛上的行点开后落到主窗口的具体页面（授权 / 通知带会话 id）。
        openAppAt: async ({ app, conversationId }) => openMainAt(app, conversationId),
        // 拖入文件只当触发器：岛上没有真实路径（WebView2 不暴露 `File.path`），
        // 能做的只是把主窗叫到前台、落到知识库文档页，由用户在主窗选文件。
        // 因此这里绝不把「拖入」当「已入库」——返回 `no_kb` 时也只是落到新建态。
        islandKbImport: async ({ count, names }) => {
          try {
            const kbs = Knowledge.listKnowledgeBases();
            const opened = openMainAt("kb");
            if (!opened.ok) {
              logEvent({
                level: "warn",
                source: "app",
                event: "island.kb_import",
                message: "岛拖入触发导入失败：主窗口无法唤出",
                detail: { count, names, error: opened.error ?? null },
              });
              return { ok: false, reason: "no_window" as const };
            }
            if (kbs.length === 0) {
              // 主窗已经停在「还没有知识库」的空状态：建库本身就是导入前置条件。
              logEvent({
                level: "info",
                source: "app",
                event: "island.kb_import",
                message: `岛拖入触发导入：${count} 个文件，尚无知识库，落到新建态`,
                detail: { count, names },
              });
              return { ok: false, reason: "no_kb" as const };
            }
            getWindowRef()?.webview?.rpc?.send.openKbImport({ count, names });
            logEvent({
              level: "info",
              source: "app",
              event: "island.kb_import",
              message: `岛拖入触发导入：${count} 个文件，已唤出主窗导入面板`,
              detail: { count, names, kbCount: kbs.length },
            });
            return { ok: true };
          } catch (e) {
            logEvent({
              level: "error",
              source: "app",
              event: "island.kb_import",
              message: "岛拖入触发导入异常",
              detail: { count, names, error: String(e) },
            });
            return { ok: false, reason: "error" as const };
          }
        },
        // 文件挂载：岛上拖入文件后，WebView2 不暴露本地路径，只能传内容。
        // 主进程把内容写入 mounts 目录，Agent 即可通过 read_file("/mounts/...") 直接读取。
        islandFileMount: async ({ fileName, contentBase64 }) => {
          try {
            const content = Buffer.from(contentBase64, "base64");
            const info = mountFileFromContent(fileName, content);
            logEvent({
              level: "info",
              source: "app",
              event: "island.file_mount",
              message: `岛拖入文件已挂载: ${info.name} → ${info.mountId}`,
              detail: { mountId: info.mountId, virtualPath: info.virtualPath },
            });
            return { ok: true, mount: info };
          } catch (e) {
            logEvent({
              level: "error",
              source: "app",
              event: "island.file_mount_error",
              message: `岛拖入文件挂载失败: ${String(e)}`,
              detail: { fileName, error: String(e) },
            });
            return { ok: false, error: String(e) };
          }
        },
        islandFileUnmount: async ({ mountId }) => {
          const ok = unmountFile(mountId);
          return { ok };
        },
        islandClearMounts: async () => {
          const count = clearMounts();
          return { ok: true, count };
        },
        islandListMounts: async () => {
          return { ok: true, mounts: listMounts() };
        },
        // 挂载文件拖出销毁：长按 500ms 后渲染层发起，判定域整体搬到主进程
        // （光标出岛后 webview 收不到指针事件，窗口内逻辑结构性做不到）。
        islandMountDragStart: async ({ mountId, name, size }) =>
          mountDragStart({ mountId, name, size }),
        // 参数沿用旧名，语义是「指针在岛内」：展开 / 收起由主进程按参考实现的
        // 悬停意图 + 弹簧状态机决定，webview 不自己切尺寸。
        setIslandExpanded: async ({ expanded: inside }) => setIslandHover(inside),
        stopAgentRun: async ({ conversationId }) => Agent.stopAgentRun(conversationId),
        respondAgentPermission: async ({ id, reply }) => respondPermission(id, reply),
        // 岛上只做批准 / 拒绝；resolveReviewItem 发的变更事件会让快照自动刷新。
        respondHitlReview: async ({ itemId, action }) => resolveReviewItem({ itemId, action }),
        startServer: async () => {
          const result = await ServerManager.startServer();
          // 岛上点「启动」失败时必须留下痕迹：`act()` 会吞掉异常，否则用户只看到
          // 状态没变。同一条错误 30s 内只通知一次，避免连点刷屏。
          if (!result.ok) {
            const message = result.error ?? "未知错误";
            const now = Date.now();
            if (
              !lastStartError ||
              lastStartError.message !== message ||
              now - lastStartError.at > 30_000
            ) {
              lastStartError = { message, at: now };
              notify({ kind: "error", title: "推理服务启动失败", body: message });
            }
          }
          return result;
        },
        stopServer: async () => {
          try {
            await ServerManager.stopServer();
            return { ok: true };
          } catch (e) {
            logEvent({
              level: "error",
              source: "app",
              event: "island.act",
              message: "岛上停止推理服务失败",
              detail: { action: "stopServer", error: String(e) },
            });
            return { ok: false, reason: "error" as const };
          }
        },
        markNotificationsRead: async (params) => {
          markNotificationsRead(params?.ids);
          // 已读状态只在内存里，`markNotificationsRead` 不广播 —— 岛必须自己重取一次，
          // 否则红点与未读数会一直停在旧值。
          notifyIslandNow();
          return { ok: true, unread: unreadNotificationCount() };
        },
        // B4（P1-5）：失败必须带原因码 + logEvent——之前只回 {ok:false}，渲染层
        // 吞掉后用户点了没反应也不知道为什么。not_found = id 认不出 / 状态已变。
        pauseModelDownload: async ({ id }) => {
          const ok = downloadManager.pause(id);
          if (!ok) {
            logEvent({
              level: "warn",
              source: "app",
              event: "island.act",
              message: "岛上暂停下载失败：任务不存在或状态不允许",
              detail: { action: "pauseModelDownload", id },
            });
          }
          return ok ? { ok: true } : { ok: false, reason: "not_found" as const };
        },
        resumeModelDownload: async ({ id }) => {
          const ok = downloadManager.resume(id);
          if (!ok) {
            logEvent({
              level: "warn",
              source: "app",
              event: "island.act",
              message: "岛上恢复下载失败：任务不存在或状态不允许",
              detail: { action: "resumeModelDownload", id },
            });
          }
          return ok ? { ok: true } : { ok: false, reason: "not_found" as const };
        },
        cancelModelDownload: async ({ id }) => {
          const ok = downloadManager.cancel(id);
          if (!ok) {
            logEvent({
              level: "warn",
              source: "app",
              event: "island.act",
              message: "岛上取消下载失败：任务不存在或已结束",
              detail: { action: "cancelModelDownload", id },
            });
          }
          return ok ? { ok: true } : { ok: false, reason: "not_found" as const };
        },
        // 长任务的取消入口：岛只做「转发到领域模块」，状态由既有事件回流到快照。
        backupCancel: async ({ taskId }) => {
          const ok = Backup.cancelBackupTask(taskId);
          if (!ok) {
            logEvent({
              level: "warn",
              source: "app",
              event: "island.act",
              message: "岛上取消备份失败：任务不存在或已结束",
              detail: { action: "backupCancel", taskId },
            });
          }
          return ok ? { ok: true } : { ok: false, reason: "not_found" as const };
        },
        cancelTranslationBatched: async ({ batchId }) => {
          Translate.cancelTranslationBatch(batchId);
          return { ok: true };
        },
        skillsCancelInstall: async ({ ref }) => {
          const ok = cancelInstall(ref);
          if (!ok) {
            logEvent({
              level: "warn",
              source: "app",
              event: "island.act",
              message: "岛上取消技能安装失败：任务不存在或已结束",
              detail: { action: "skillsCancelInstall", ref },
            });
          }
          return ok ? { ok: true } : { ok: false, reason: "not_found" as const };
        },
      },
    },
  });
}

let config: Config | null = null;
let win: IslandWindow | null = null;
let pollTimer: ReturnType<typeof setInterval> | null = null;
let tickTimer: ReturnType<typeof setInterval> | null = null;
let hwndReadyTimer: ReturnType<typeof setTimeout> | null = null;
let lastTickAt = 0;
let lastFrameKey = "";
let lastLayoutKey = "";
/** 页面视口对账：连续不一致次数 + 上次自愈时间（防止 300ms 上报驱动死循环）。 */
let viewportMismatchStreak = 0;
let lastContentResyncAt = 0;
/**
 * 岛页面存活门禁：每个新窗口只要收到第一条视口心跳就记一条日志。
 * 「对齐」时 `islandViewport` 是静默的，没有这条就把「心跳正常」和
 * 「页面根本没加载 / RPC 没通」混成一团，排查输入断链时无从下手。
 */
let viewportOnlineLogged = false;

/** 岛窗当前 frame（逻辑像素）：applySpringFrame 每次落帧更新，宠物窗拖回命中判定用。 */
let lastFrame: { x: number; y: number; width: number; height: number } | null = null;

/** 岛窗 frame 只读出口（pet-window 经 index.ts 注入的 getter 消费，避免模块成环）。 */
export function getIslandFrame(): { x: number; y: number; width: number; height: number } | null {
  return lastFrame;
}

/**
 * 逐帧读取「光标位置 + 是否落在岛上」（hover 展开的权威数据源）。
 *
 * darwin：不能走 readCursorState —— 它内部用 user32.GetWindowRect/GetCursorPos，
 * 在 macOS 恒返回 null，导致系统光标采样整条失效、只剩会丢投递的 webview
 * mouseenter 兜底（表现：要点一下岛才有反应）。改用跨平台 readCursorPoint()
 * （Screen 逻辑坐标）配合我们自算的 lastFrame（同为逻辑坐标，规范 §A3.1）
 * 判定 inside，与 setFrame 同一坐标系。
 * win32：沿用 readCursorState（物理坐标 + user32 窗口矩形）。
 */
function readIslandCursorState(): import("./island-native").IslandCursorState | null {
  if (process.platform !== "darwin") return win?.ptr ? readCursorState(win.ptr) : null;
  const point = readCursorPoint();
  if (!point || !lastFrame) return null;
  // Screen.getCursorScreenPoint 在 macOS 返回 CG 坐标（左下原点），须转成
  // 与 lastFrame / setFrame 同域的左上原点逻辑坐标，否则 y 恒落到窗外。
  const display = resolveDisplay() ?? Screen.getPrimaryDisplay();
  const logical = cgPointToLogical(point, display.bounds);
  const { inside, outward } = cursorInsideFrame(logical, lastFrame);
  return { x: logical.x, y: logical.y, inside, outward };
}

// 白泽开口（B8）：宠物在家时由 pet-speech 经这个扬声器推到岛窗。
// 注册放在本模块顶层——island-window 由 index.ts 启动时必然加载；
// 窗口不存在 / 正在销毁时静默忽略，语音不为送达而建窗。
setIslandPetSpeaker((speech) => {
  try {
    win?.webview?.rpc?.send.islandPetSpeak(speech);
  } catch {
    // ignore
  }
});

// 账号库切换会改变 account 作用域的 ISLAND_ENABLED（启动对账 / 登录 / 退出登录）。
// 统一订阅重评广播，避免「设置页显示关、岛窗口却还开着」这类换库后的状态残留。
onAccountSettingsRebind(() => applyIslandSettings());

/** 全屏应用期间收起岛；有待处理授权时强制显示。 */
let hiddenForFullscreen = false;

/** 上一次光标采样（物理像素 + 秒），用于估算离开速度。 */
let lastCursor: { x: number; y: number; at: number } | null = null;
// B2 悬停冻结降级：连续采样失败计时（null = 上一次采样成功）。展开态连续失败
// 超过 ISLAND_CURSOR_DEGRADE_MS 且期间没有任何 webview 悬停上报 → 强制收起，
// 避免光标 API 异常时岛永久展开 / 展不开。
let cursorFailSince: number | null = null;
/** 光标连续采样失败多久后降级收起（秒）。 */
const ISLAND_CURSOR_DEGRADE_MS = 15_000;
let cursorSpeed = 0;
/** 光标速度在「最近一条边的外法线」方向上的分量（px/s）；沿边滑行≈0。 */
let cursorOutward = 0;

// ---------------------------------------------------------------------------
// 审批上岛（用户 2026-11-16；2026-11-30 改为可收起+徽标）：新授权到达时岛
// 自动展开 8 秒宽限期，期间直接批复；宽限过后交还常规悬停状态机——鼠标离开
// 照常收起，收起态药丸自带「待审批/数量」徽标（webview pill-text），轻点药丸
// 重新展开审批页。悬停是「意图」，到达展开是「提示」：宽限内不许收起，过期后
// 不再强留（权限小部件默认开，用户在设置里关掉 ISLAND_WIDGET_PERMISSION 则
// 尊重关闭、不强展）。
// ---------------------------------------------------------------------------
let permissionHold = false;
/** 到达展开宽限截止时刻（nowSeconds() 秒）；0 = 无宽限，悬停状态机全权接管。 */
let permissionHoldUntil = 0;
/** 新审批到达后强制展开多久（秒），超过即允许鼠标离开收起。 */
const ISLAND_PERMISSION_GRACE_S = 8;

/** 审批到达宽限是否仍然生效（生效期间岛不许收起）。 */
function permissionPinActive(): boolean {
  return permissionHold && nowSeconds() < permissionHoldUntil;
}

/**
 * 重评审批钉住：新授权到达 → 立即展开并刷新 8s 宽限；全部落定 → 清宽限交还
 * 悬停判定（用户悬停中批复完保持展开，光标不在岛上则下一帧按离开流程收起）。
 */
function refreshPermissionHold(): void {
  const pending =
    win != null &&
    getSetting("ISLAND_WIDGET_PERMISSION") !== "0" &&
    listPendingPermissions().length > 0;
  const was = permissionHold;
  permissionHold = pending;
  if (!win) return;
  if (pending) {
    // 每条新授权都把宽限刷满：回拨悬停起点跳过 0.2s 意图缓冲，下一次 morph
    // 直接展开；宽限内 leave 上报 / 光标采样都收不回去。
    permissionHoldUntil = nowSeconds() + ISLAND_PERMISSION_GRACE_S;
    if (!motion.hover) refreshIslandSnapshot();
    motion.hover = true;
    motion.hoverSince = nowSeconds() - motion.hoverIntent;
    motion.leaveSince = null;
    motion.leaveFast = false;
    if (!was) {
      logEvent({
        level: "info",
        source: "app",
        event: "island.permission_hold",
        message: `有待处理授权，岛自动展开（${ISLAND_PERMISSION_GRACE_S}s 后可收起）`,
      });
    }
  } else if (was) {
    // 全部落定：不强制收起——悬停判定交给下一帧光标采样，用户悬停中批复完
    // 展开态不受影响，光标不在岛上则按离开流程收起。
    permissionHoldUntil = 0;
    motion.leaveSince = null;
    motion.leaveFast = false;
  }
}

// 注册在本模块顶层（与 setIslandPetSpeaker 同款）：island-window 由启动流程
// 必然加载；窗口不存在时 refreshPermissionHold 是空操作。
onPermissionRequest(() => refreshPermissionHold());
onPermissionSettled(() => refreshPermissionHold());

function nowSeconds(): number {
  return performance.now() / 1000;
}

/** 展开进度（0 = 收起药丸，1 = 完全展开面板）：状态机薄委托。 */
function progress(): number {
  return motion.progress();
}

/** 主进程启动时注入 RPC / URL / 广播挂接函数，避免 island-window ↔ rpc 的模块环。 */
export function configureIslandWindow(next: Config): void {
  config = next;
  startIslandState();
}

/** 上一次 applyIslandSettings 读到的开关值：翻转才落日志（见 applyIslandSettings 内注）。 */
let lastReappliedEnabled: boolean | null = null;

/** 设置变化后调用：总开关关 → 销毁；开 → 按需创建。 */
export function applyIslandSettings(): void {
  if (!config) return;
  const enabled = isIslandEnabled();
  // 诊断门禁（2026-11-24）：用户关岛后岛被反复重建（island.created/destroyed
  // 以 ~650ms 周期交替），主进程写方只有设置页 / 托盘，托盘有独立日志、账号
  // 切库成功不留痕 —— 这里落日志定位翻转写入者。只在开关值翻转时记录（翻转
  // 正是要抓的现场），同值重评静默，避免设置页连改多项时刷屏。
  if (enabled !== lastReappliedEnabled) {
    const stack = new Error().stack
      ?.split("\n")
      .slice(2, 5)
      .map((s) => s.trim())
      .join(" <- ");
    logEvent({
      level: "info",
      source: "app",
      event: "island.settings_reapply",
      message: `岛开关翻转：${enabled ? "关→开" : "开→关"}`,
      detail: { enabled, stack },
    });
    lastReappliedEnabled = enabled;
  }
  if (!enabled) {
    destroyIslandWindow("disabled");
    // B22 岛关了跟身宠也下掉：宠物窗的一切行为（回家/奔回/拖回）都以岛为锚。
    removePetForIslandOff();
    return;
  }
  ensureIslandWindow();
  // B27：岛开着就预建隐藏宠物窗（GLB 提前就绪），拖出只做显示 + 跟手。
  prewarmPetWindow();
  // 用户刚改的设置（显示器 / 停靠 / 偏移）要立刻落到窗口上，不吃 500ms 缓存。
  displayCache = null;
  applyGeometry(true);
  notifyIslandNow();
}

function notifyIslandNow(): void {
  if (!win) return;
  try {
    win.webview?.rpc?.send.islandState(getIslandSnapshot());
    win.webview?.rpc?.send.islandLayout(currentLayout());
  } catch {
    // 窗口正在销毁，忽略。
  }
}

function currentLayout(): IslandLayout {
  const p = progress();
  const dock = readDock();
  return {
    bodyWidth: bodyW.pos,
    bodyHeight: bodyH.pos,
    progress: p,
    open: motion.open,
    dock,
    reveal: motion.revealValue(p, motion.open),
  };
}

function readDock(): IslandDock {
  // 拖拽中的停靠覆盖优先：岛正在被拖动时一切几何决策以拖拽状态为准。
  if (islandDragOverride) return islandDragOverride.dock;
  const raw = getSetting("ISLAND_DOCK");
  return raw === "left" || raw === "right" ? raw : "top";
}

/** 沿停靠轴的偏移，单位是工作区的百分比（-50~50）：换分辨率 / DPI 视觉位置不变。 */
function readOffsetPct(): number {
  if (islandDragOverride) return islandDragOverride.pct;
  const n = Number(getSetting("ISLAND_OFFSET_PCT"));
  if (!Number.isFinite(n)) return 0;
  return Math.min(Math.max(n, -50), 50);
}

// ---------------------------------------------------------------------------
// B15 拖拽：按住岛上的头带拖动换位置。渲染层只报「按下 / 松手」，全部几何决策
// 在主进程 16ms tick 里完成：原生光标（物理像素）增量按 islandFrameScale 换算
// 成逻辑增量 → 窗口中心随光标平移（抓取点相对岛身的位置自然保持）→
// dragDockPick / dragOffsetPct 换算成停靠边 + 百分比偏移，拖近左右边缘自动换边。
// 位置永远是 f(dock, offsetPct) 单一来源，轮廓 / 弹簧 / 布局推送自动跟随；
// 松手才持久化（拖动中不写库）。不直接采信 webview 的 e.screenX：WebView2 的
// screen 坐标物理像素 / DIP 空间无契约，高 DPI 下增量会整体放大。
// ---------------------------------------------------------------------------

/**
 * 拖拽兜底（渲染层丢了 pointerup 时把岛落地，同宠物窗教训），两级：
 * ① 首选：tick 里查物理左键（isMouseLeftDown）——按键已松开但拖拽态还在，
 *    就是丢了 up，立即落地。精确，且按住不动犹豫放哪永远不会误触发。
 * ② 回落：原生判不了按键（isMouseLeftDown = null）才用旧的超时规则——
 *    光标持续静止 ISLAND_DRAG_IDLE_TIMEOUT_MS 自动落地。
 */
const ISLAND_DRAG_IDLE_TIMEOUT_MS = 20_000;

type IslandDragState = {
  /** 上一次原生光标位置（物理像素，增量基准）。 */
  lastPhysX: number;
  lastPhysY: number;
  /** 是否已用当前光标初始化基准（首步只建基准不平移，避免起手跳变）。 */
  initialized: boolean;
  /** 窗口中心的目标位置（逻辑坐标，随增量推进）。 */
  centerX: number;
  centerY: number;
  /** 起始停靠边：drag_end 判断「这次拖动是否换了边」用（换边才触发白泽台词）。 */
  startDock: IslandDock;
  /** 光标静止起点（仅 isMouseLeftDown 判不了时的回落超时用）。 */
  idleSince: number | null;
};

let islandDrag: IslandDragState | null = null;
/** 拖拽期间的停靠覆盖：readDock / readOffsetPct 的最高优先级来源。 */
let islandDragOverride: { dock: IslandDock; pct: number } | null = null;

/**
 * 压臂：webview 在 pointerdown 瞬间（4px 死区之前）同步调用，把「按下那一刻
 * 的光标位置 + 窗口中心」冻结下来。islandDragStart（越过死区才发）改用它当
 * 基线 —— 否则 RPC 往返期间光标已经走了 40~60px，基线建在半路上，岛被永久
 * 钉在光标后面（机械跳步实验实测：单步 40px 整段丢失，连续拖动恒差一步）。
 * 点击（没起拖）的残留压臂会在下次按下时被覆盖，无需显式解除。
 */
let islandDragArmState: {
  x: number;
  y: number;
  centerX: number;
  centerY: number;
} | null = null;

/** 拖拽基准用的「语义中心」：钳制前的纯数学位置（dock+pct 推导），不读屏。 */
function semanticIslandCenter(): { centerX: number; centerY: number } | null {
  const display = resolveDisplay();
  if (!display) return null;
  const size = islandWindowSize(readDock(), bodyW.pos, bodyH.pos, progress());
  const frame = computeFrameUnclamped(size, display, readDock(), readOffsetPct());
  return {
    centerX: frame.x + frame.width / 2,
    centerY: frame.y + frame.height / 2,
  };
}

export function islandDragArmPress(): { ok: boolean } {
  if (!win) return { ok: false };
  const cursor = readCursorPoint();
  const center = semanticIslandCenter();
  if (!cursor || !center) {
    islandDragArmState = null;
    return { ok: false };
  }
  islandDragArmState = { x: cursor.x, y: cursor.y, ...center };
  return { ok: true };
}

export function islandDragStart(): { ok: boolean } {
  if (!win) return { ok: false };
  if (!islandDrag) {
    // 基线优先取压臂值（按下那一刻的光标 + 窗口中心，抓取点相对岛身的位置
    // 从此保持）；压臂失败 / 缺失才回落「现在读一次光标」——起手会落后一步，
    // 但拖得越远误差占比越小，可接受。
    const arm = islandDragArmState;
    islandDragArmState = null;
    const cursor = arm ? { x: arm.x, y: arm.y } : readCursorPoint();
    const fallback = semanticIslandCenter() ?? {
      centerX: 960,
      centerY: 16,
    };
    const centerX = arm ? arm.centerX : fallback.centerX;
    const centerY = arm ? arm.centerY : fallback.centerY;
    const dock = readDock();
    islandDrag = {
      lastPhysX: cursor?.x ?? 0,
      lastPhysY: cursor?.y ?? 0,
      initialized: cursor != null,
      centerX,
      centerY,
      startDock: dock,
      idleSince: null,
    };
    islandDragOverride = { dock, pct: readOffsetPct() };
  }
  const dockAtStart = islandDragOverride?.dock ?? "top";
  // B19d 拖拽不展开：拖拽期间岛恒为收起态（168×32），悬停展开整体让位。
  // 原先这里强制 hover=true 压住「甩动瞬间光标出窗 → 被收起」的路径，副作用是
  // 从展开态抓住头带拖走时岛全程保持展开（实机反馈：拖动时不要展开）。规则
  // 改为拖拽即收起：悬停判定在 setIslandHover 里整体冻结，这里清掉悬停/展开
  // 意图，morph 的收起分支把弹簧目标落回收起尺寸；松手后 tick 按光标真实
  // 位置重新判定悬停（落在岛上才会再展开）。
  // 拖拽期清空全部展开/收起意图（含收起飞行标志）：morph 的兜底分支把弹簧
  // 目标落回收起尺寸；松手后 tick 按光标真实位置重新判定悬停。
  motion.reset();
  logEvent({
    level: "info",
    source: "app",
    event: "island.drag_start",
    message: "开始拖动岛",
    detail: { dock: dockAtStart },
  });
  return { ok: true };
}

/** 16ms tick 里步进：读原生光标增量 → 平移中心 → 换算停靠参数 → 落窗口。 */
function islandDragStep(): void {
  if (!islandDrag || !islandDragOverride || !win) return;
  // 兜底判优先后于一切：左键物理上已松开 = webview 丢了 pointerup，立即落地。
  // 判不了按键（null）才退回「光标静止超时」规则。
  const leftDown = isMouseLeftDown();
  if (leftDown === false) {
    islandDragEnd("lost_pointerup");
    return;
  }
  const cursor = readCursorPoint();
  if (!cursor) return;
  if (!islandDrag.initialized) {
    islandDrag.lastPhysX = cursor.x;
    islandDrag.lastPhysY = cursor.y;
    islandDrag.initialized = true;
    return;
  }
  // 物理 → 逻辑：物理增量 / 实际窗口缩放比。跨显示器拖动时缩放比取当前窗口的，
  // 边界两侧各差一档 DPI 的误差只影响边界附近几帧，松手即按最终位置持久化。
  const frame = lastFrame;
  const rawScale = frame ? islandFrameScale(win.ptr, frame.width) : null;
  const scale = rawScale != null && rawScale > 0 ? rawScale : 1;
  const dx = (cursor.x - islandDrag.lastPhysX) / scale;
  const dy = (cursor.y - islandDrag.lastPhysY) / scale;
  islandDrag.lastPhysX = cursor.x;
  islandDrag.lastPhysY = cursor.y;
  if (dx === 0 && dy === 0) {
    // 回落守卫：按键状态判不了时，光标持续静止 = 大概率丢了 up，超时落地。
    if (leftDown === null) {
      const now = performance.now();
      islandDrag.idleSince ??= now;
      if (now - islandDrag.idleSince >= ISLAND_DRAG_IDLE_TIMEOUT_MS) {
        islandDragEnd("idle_timeout");
        return;
      }
    }
    return;
  }
  islandDrag.idleSince = null;
  islandDrag.centerX += dx;
  islandDrag.centerY += dy;
  // 跨屏：按中心点就近选屏（不再认设置里钉死的显示器，拖到哪屏跟到哪屏）。
  const display = displayForPoint({ x: islandDrag.centerX, y: islandDrag.centerY }, allDisplays());
  if (!display) return;
  const wa = display.workArea;
  const center = { x: islandDrag.centerX, y: islandDrag.centerY };
  const dock = dragDockPick(center, wa);
  islandDragOverride = { dock, pct: dragOffsetPct(dock, center, wa) };
  // force：拖拽中每帧位置都变，不能吃 lastFrameKey 去重。
  applySpringFrame(true);
}

export function islandDragEnd(reason = "release"): { ok: boolean } {
  const drag = islandDrag;
  const override = islandDragOverride;
  islandDrag = null;
  islandDragOverride = null;
  if (!override || !drag) return { ok: false };
  // 停靠边 / 落屏都可能变了：写回设置。收尾只做「设置落盘 + 几何重算」，绝不走
  // applyIslandSettings 的总开关重评 —— ISLAND_ENABLED 是 account 作用域，
  // 运行中实例的库绑定 / 设置缓存一变（登录 rebind、TTL 过期重读），正在
  // 运行的岛可能被误判 disabled 当场销毁（实机踩过：drag_end 内
  // destroyed('disabled')）。岛若真被用户关掉，设置页 / 托盘路径自会销毁。
  const finalCenter = { x: drag.centerX, y: drag.centerY };
  const finalDisplay = displayForPoint(finalCenter, allDisplays());
  const currentDisplay = resolveDisplay();
  const displayChanged =
    finalDisplay != null &&
    (currentDisplay == null || String(finalDisplay.id) !== String(currentDisplay.id));
  updateSettings({
    ISLAND_DOCK: override.dock,
    ISLAND_OFFSET_PCT: String(Math.round(override.pct * 10) / 10),
    ...(displayChanged && finalDisplay ? { ISLAND_DISPLAY_ID: String(finalDisplay.id) } : {}),
  });
  applyGeometry(true);
  logEvent({
    level: "info",
    source: "app",
    event: "island.drag_end",
    message: "岛拖动到位",
    detail: {
      dock: override.dock,
      offsetPct: override.pct,
      reason,
      displayChanged,
    },
  });
  // 搬家彩蛋：这次拖动真的换了停靠边（原地放回不说话）才开口；深夜安静。
  // 纯气泡（petSpeakStatusNotice）：不出声，不受 TTS 开关限制，全屏静音。
  if (override.dock !== drag.startDock && !isPetQuietHour(new Date().getHours())) {
    const line =
      override.dock === "left"
        ? "靠左安家啦，干活不挡视线～"
        : override.dock === "right"
          ? "搬到右边啦，回头就能看见我～"
          : "回顶部住啦，抬头就能找到我～";
    petSpeakStatusNotice(line);
  }
  // 拖拽期间审批到达会被搁置（拖拽冻结展开）：落地后补一次重评。
  refreshPermissionHold();
  return { ok: true };
}

/**
 * 显示器列表缓存。
 *
 * `Screen.getAllDisplays()` 要走一次原生枚举 + JSON 解析（实测单次 ~0.06ms）；
 * 之前 tick 每帧取一次，加上 100ms 轮询，空闲时也要 70 次/秒。显示器拓扑只会在
 * 插拔 / 改分辨率 / 改缩放时变，缓存 500ms 并让轮询主动失效即可，实际枚举降到
 * 2 次/秒。`applyIslandSettings` 会强制失效，设置改完立即生效。
 */
const DISPLAY_CACHE_MS = 500;
let displayCache: { at: number; list: Display[] } | null = null;

function allDisplays(force = false): Display[] {
  const now = performance.now();
  if (!force && displayCache && now - displayCache.at < DISPLAY_CACHE_MS) {
    return displayCache.list;
  }
  try {
    const list = Screen.getAllDisplays();
    displayCache = { at: now, list };
    return list;
  } catch {
    displayCache = null;
    return [];
  }
}

/** 显示器拓扑 / DPI / 工作区指纹：变了就强制重设窗口（逻辑 frame 可能没变）。 */
let lastDisplaySig = "";

function displaySignature(display: Display | null): string {
  if (!display) return "none";
  const wa = display.workArea;
  return `${display.id}|${display.scaleFactor}|${wa.x},${wa.y},${wa.width},${wa.height}|${displayCache?.list.length ?? 0}`;
}

function resolveDisplay(): Display | null {
  const displays = allDisplays();
  if (displays.length === 0) return null;
  const wanted = getSetting("ISLAND_DISPLAY_ID");
  const hit = wanted ? displays.find((d) => String(d.id) === wanted) : undefined;
  if (wanted && !hit) {
    // 保存的显示器被拔掉 / id 变化：落到主显示器，但要留痕（否则用户只看到岛莫名换屏）。
    if (wanted !== lastMissingDisplayId) {
      lastMissingDisplayId = wanted;
      logEvent({
        level: "warn",
        source: "app",
        event: "island.display_missing",
        message: "设置的显示器不存在，岛回退到主显示器",
        detail: { wanted, available: displays.map((d) => d.id) },
      });
    }
  } else if (hit) {
    lastMissingDisplayId = "";
  }
  return hit ?? displays.find((d) => d.isPrimary) ?? displays[0] ?? null;
}
let lastMissingDisplayId = "";

/**
 * 窗口（= 轮廓包围盒）在屏幕上的位置。
 * 顶部停靠时岛体贴着工作区顶边（参考实现的 Notch 轮廓就靠屏幕顶边）；
 * 左右停靠时贴边、沿另一个轴居中。
 */
/**
 * 岛窗在屏幕上的位置（未钳制语义位）：顶部停靠贴工作区顶边（参考实现的
 * Notch 轮廓贴顶），左右停靠贴边、沿另一轴居中。offset 由 dock+pct 推导，
 * 不读屏 —— 拖拽压臂要的「语义中心」就是这里的纯数学位置：展开窗在屏幕
 * 边缘会被视觉钳制（clampFrame），若拿钳制后的窗口中心当拖拽基准，起拖
 * 瞬间中心变量会跳变（实测 130px），整个拖动期间岛被钉死在钳制位。
 */
/**
 * §A5.4：升层延迟重试调度。建窗瞬间窗口可能尚未进 window server
 * （CGWindowList 匹配不到），按 0/300/1000/2500ms 各试一次，首次成功即停。
 * 每次结果落 island.menu_bar_level 日志；fail-open，绝不抛错。
 */
function scheduleIslandMenuBarLevelRaise(
  win: BrowserWindow,
  frame: { x: number; y: number; width: number; height: number },
): void {
  if (process.platform !== "darwin") return;
  // 实验开关：升层整段空转，改用纯原生 setFrame 延迟重发验证贴顶（零 objc FFI）。
  if (shouldNativeReframeForTopDock()) {
    const reframeDelays = [100, 600, 1500, 3000];
    for (const d of reframeDelays) {
      setTimeout(() => {
        try {
          win.setFrame(frame.x, frame.y, frame.width, frame.height);
          logEvent({
            level: "info",
            source: "app",
            event: "island.native_reframe",
            message: "原生 setFrame 重发贴顶（实验）",
            detail: { delay: d, frame },
          });
        } catch (err) {
          logEvent({
            level: "warn",
            source: "app",
            event: "island.native_reframe",
            message: "原生 setFrame 重发失败",
            detail: { delay: d, error: String(err) },
          });
        }
      }, d);
    }
    return;
  }
  if (!shouldRunIslandMenuBarRaise()) return;
  const delays = [0, 300, 1000, 2500];
  let raised = false;
  for (const delay of delays) {
    setTimeout(() => {
      if (raised) return;
      let path: string | null = null;
      try {
        path = ensureWindowAboveMenuBar(frame);
      } catch (err) {
        path = null;
        logEvent({
          level: "warn",
          source: "app",
          event: "island.menu_bar_level",
          message: `岛窗升层异常（fail-open）`,
          detail: { delay, error: String(err) },
        });
        return;
      }
      if (path) {
        raised = true;
        logEvent({
          level: "info",
          source: "app",
          event: "island.menu_bar_level",
          message: `岛窗已抬到 NSStatusWindowLevel(25) 并解除贴顶钳制，重发 setFrame`,
          detail: { path, delay, frame },
        });
        // §A5.7：borderless 已解除 constrainFrameRect（此前 y=0 被钳到
        // y=30），重发 setFrame 让岛真正落屏幕顶边。
        try {
          win.setFrame(frame.x, frame.y, frame.width, frame.height);
        } catch {
          // 重发失败不影响升层本身（fail-open）
        }
      } else {
        // 失败原因落日志（重试 4 次都失败时能直接看出卡在哪一步）。
        logEvent({
          level: "warn",
          source: "app",
          event: "island.menu_bar_level",
          message: `岛窗升层未命中（fail-open 重试）`,
          detail: { delay, stage: menuBarRaiseDiag.stage, diag: menuBarRaiseDiag.detail },
        });
      }
    }, delay);
  }
}

function computeFrameUnclamped(  size: { width: number; height: number },
  display: {
    bounds?: { x: number; y: number; width: number; height: number } | null;
    workArea: { x: number; y: number; width: number; height: number };
  },
  dock: IslandDock,
  pct: number,
) {
  return islandFrameUnclamped(size, islandAnchorRect(process.platform, dock, display), dock, pct);
}

function computeFrame(
  size: { width: number; height: number },
  display: Display | null = resolveDisplay(),
) {
  if (!display) {
    return { x: 600, y: 0, width: size.width, height: size.height };
  }
  return islandPlacement(size, process.platform, readDock(), readOffsetPct(), display);
}

/** 悬停事件：只记录意图，展开 / 收起交给 tick 里的状态机。 */
export function setIslandHover(inside: boolean, origin = "webview"): { ok: boolean } {
  if (!win) return { ok: false };
  /**
   * 系统光标采样是**唯一权威**。NOACTIVATE + 分层窗口在 resize / clip-path
   * 变化时会误发 mouseleave：实测日志里 webview 的 `leave` 与系统光标的
   * `inside` 每帧打架，岛在展开/收起之间抖，展开态控件被卸载（页码点/箭头/
   * 住民警点不到），拖拽中的 pointermove 也随窗口缩小而丢失（岛拖不动）。
   * 所以光标 API 可用时 webview 的 enter/leave 只用来证明「webview 还活着」，
   * 不参与展开决策；只有光标采样失效（lastCursor === null）才降级采信它。
   */
  if (origin === "webview") {
    // B2：webview 还在上报悬停 = 光标采样降级的「无 webview 上报」条件不成立。
    cursorFailSince = null;
    if (lastCursor != null) return { ok: true };
  }
  // B19d 拖拽不展开：拖拽期间悬停判定整体冻结——拖拽态独占展开/收起，进入 /
  // 离开上报（webview 事件与每帧原生采样两条路）一律忽略。原先只挡「离开」
  // 是因为 drag_start 会强制 hover=true；现在拖拽恒为收起态，松手后 tick 会按
  // 光标真实位置重新判定，落在岛上才会再展开。
  if (islandDrag) return { ok: true };
  // 审批到达宽限：webview 的离开上报不能收起岛（新窗口/收起态下 webview 的
  // enter/leave 与真实意图并不可靠，见上）；宽限过期后照常收起。
  if (permissionPinActive()) return { ok: true };
  const wasHover = motion.hover;
  if (inside !== wasHover) {
    logEvent({
      level: "info",
      source: "app",
      event: "island.hover",
      message: inside ? "指针进入灵动岛" : "指针离开灵动岛",
      detail: { inside, origin },
    });
  }
  if (inside) {
    // 展开瞬间重取一次快照：网关 / 本地模型设置 / 失败汇总这类来源没有事件源，
    // 只在渲染时算；不重取的话用户展开岛看到的还是旧的空结论。
    if (!wasHover) refreshIslandSnapshot();
  }
  // 意图记录与展开/收起判定全部在状态机里（island-motion.ts）：含 R1 收起
  // 飞行中回岛立即重定向、R2 无光标数据走快档离开。光标数据只在原生采样
  // 路径上存在（lastCursor != null），否则传 null。
  motion.setHover(
    inside,
    nowSeconds(),
    lastCursor != null ? { speed: cursorSpeed, outward: cursorOutward } : null,
  );
  return { ok: true };
}

/** 兼容旧调用点：语义等同「悬停进入 / 离开」。 */
export function setIslandExpanded(next: boolean): { ok: boolean } {
  return setIslandHover(next);
}

/**
 * 落位 / 视口对账失败时的内容层**兜底**同步入口。
 *
 * 三层防护，缺一不可：
 *   1. `applySpringFrame` 每次 setFrame 后 `nudgeIslandWebViewSize()` 合成
 *      WM_SIZE，让容器窗口过程把 WebView2 边界重排到当前客户区（必要触发：
 *      实测删掉它连药丸头带的 pointerdown 都收不到）；
 *   2. 弹簧落位时这里重发一次当前帧的 setFrame（数值相同也有效，主窗看门狗
 *      同一手法），补上动画 60fps 期间 resize 队列可能丢掉的最后一帧；
 *   3. `islandViewport` 用 webview 自己上报的视口对账，不一致时再触发这里。
 *
 * 只查原生几何（HWND rect / GetWindowRgn / PtInRegion）判断不了输入面是否
 * 同步：实测这些全部对齐时，鼠标仍可能只落在收起态 176×32 内。
 */
function resyncIslandContentBounds(reason: string): void {
  if (!win) return;
  const now = Date.now();
  // 视口上报是 300ms 一轮；校正本身需要一两帧才反映到页面，冷却 1s 避免
  // 同一轮不一致把 setFrame 打成 60fps 洪流（那正是要根治的病）。
  if (reason === "viewport_mismatch" && now - lastContentResyncAt < 1000) return;
  lastContentResyncAt = now;
  applySpringFrame(true);
  pushLayout(true);
  logEvent({
    level: "info",
    source: "app",
    event: "island.content_bounds_resync",
    message: "重发 setFrame 校正岛内容层/输入面",
    detail: { reason, frame: lastFrame },
  });
}

/** 把当前弹簧状态写到窗口（尺寸 / 轮廓 / 位置）。返回是否有变化。 */
function applySpringFrame(force: boolean): boolean {
  if (!win) return false;
  const dock = readDock();
  const p = progress();
  const size = islandWindowSize(dock, bodyW.pos, bodyH.pos, p);
  const display = resolveDisplay();
  // 显示器 / DPI / 工作区变了，即使逻辑 frame 数字相同也要重设：原生窗口可能
  // 已被系统按新 DPI 用过另一个物理尺寸，不重设的话区域和窗口会对不上。
  const sig = displaySignature(display);
  if (sig !== lastDisplaySig) {
    lastDisplaySig = sig;
    lastFrameKey = "";
  }
  const frame = computeFrame(size, display);
  lastFrame = frame;
  const key = `${frame.x}:${frame.y}:${Math.round(frame.width)}:${Math.round(frame.height)}:${Math.round(p * 200)}`;
  if (!force && key === lastFrameKey) return false;
  lastFrameKey = key;
  try {
    win.setFrame(frame.x, frame.y, Math.round(frame.width), Math.round(frame.height));
  } catch {
    return false;
  }
  const hwnd = win.ptr;
  if (hwnd) {
    // 以「实际物理宽 / 逻辑宽」为准；拿不到就退回窗口 DPI。
    const scale = islandFrameScale(hwnd, frame.width);
    // region 必须逐帧跟随**当前**窗口尺寸。曾试过改成「固定最终轮廓，靠窗口
    // resize 取交集」来减少 DWM 重建，结果 Windows 把区域钉在设置那一刻的
    // 窗口矩形上，展开后连头带的 pointerdown 都收不到（diag_web 计数归零）。
    // 逐帧重设的代价可接受；落位后的 setFrame 重发与视口对账门禁是兜底。
    applyIslandRegion(hwnd, dock, bodyW.pos, bodyH.pos, p, scale, true);
    // setFrame 之后必须补一针 WM_SIZE：容器窗口过程据此把 WebView2 边界重排到
    // 当前客户区。实测删掉它连药丸头带的 pointerdown 都收不到（diag_web 归零），
    // 所以它不是「绕开 setFrame 的无效手法」，而是输入面的必要触发。幂等。
    nudgeIslandWebViewSize(hwnd);
  }
  return true;
}

function ensureIslandWindow(): void {
  if (win || !config) return;
  bodyW.snap(ISLAND_BAR.width);
  bodyH.snap(ISLAND_BAR.height);
  // 新窗口的 HWND 是全新的，对账计数不能沿用上一个窗口。
  viewportMismatchStreak = 0;
  lastContentResyncAt = 0;
  viewportOnlineLogged = false;
  motion.reset();
  lastCursor = null;
  cursorFailSince = null;
  cursorSpeed = 0;
  cursorOutward = 0;
  const size = islandWindowSize(readDock(), bodyW.pos, bodyH.pos, 0);
  const frame = computeFrame(size);
  try {
    const created = new BrowserWindow({
      title: "YANZHITI Island",
      url: config.url,
      // 每次建窗都新建一份 RPC：transport 绑定是按 webview 的，复用会把
      // 上一个窗口（或主窗口）的 transport 顶掉。
      rpc: defineIslandRPC(),
      frame,
      transparent: true,
      activate: false,
      hidden: true,
      titleBarStyle: "hidden",
      // B34 岛不是「另一个应用窗口」：它不该出现在任务栏 / Alt+Tab / 任务视图，
      // 也不该能被单独拉起或关掉。B30d 实测应用内 SetWindowLongPtrW 写 ex-style
      // 被系统拒绝（err=87），样式位必须建窗时就给——走框架的 styleMask
      // （UtilityWindow = 工具窗，不进任务栏与 Alt+Tab；NonactivatingPanel =
      // 点击不激活；关闭 / 缩放 / 最小化全部收掉）。事后补写路径（
      // ensureIslandWindowStyle）只当漂移监视器保留。
      styleMask: {
        UtilityWindow: true,
        NonactivatingPanel: true,
        Titled: false,
        Closable: false,
        Miniaturizable: false,
        Resizable: false,
        // 实验开关：borderless 建窗（NSWindowStyleMaskBorderless=0）让 AppKit
        // 不再用 constrainFrameRect 钳制 y=0，纯原生贴顶。默认 false 保持现网。
        Borderless: shouldBuildIslandBorderless(),
        FullSizeContentView: true,
      },
    }) as unknown as IslandWindow;
    win = created;
    // 新窗口 = 新的一次漂移观察：把上一条窗口的门禁状态清掉，否则重建后
    // 首次「补样式」既不会记日志，也会被当成「已修过又漂移」。
    lastStyleGateResult = "ok";
    styleGateRepairedOnce = false;

    // B34 系统侧关闭拦截：任务视图 X / Alt+F4 / 系统菜单的关闭请求一律拒绝。
    // 岛的生命周期只由 ISLAND_ENABLED（设置页 / 托盘 / 账号重评）决定；我们
    // 自己的销毁走 BrowserWindow.close()（原生 closeWindow，绕过 will-close），
    // 不受本拦截影响。
    created.on("will-close", (event: unknown) => {
      const e = event as { data?: { id?: number }; response?: { allow: boolean } };
      e.response = { allow: false };
      logEvent({
        level: "info",
        source: "app",
        event: "island.close_blocked",
        message: "拒绝系统侧的岛窗关闭请求（岛只能从设置/托盘开关关闭）",
        detail: { id: e.data?.id ?? null },
      });
    });
    // B34 兜底：万一拦截失效窗口仍被销毁（原生直接关闭 / 框架行为），把模块
    // 状态收干净并按设置自动重建——绝不停在「设置说开、窗口却没了」的残态
    // （此前任务视图点 X 关岛就是这种残态：ISLAND_ENABLED 还开着，岛却永远
    // 不回来）。own-destroy 路径先置 win = null，这里以 `win !== created`
    // 区分，不会误触发。
    created.on("close", () => {
      if (win !== created) return;
      logEvent({
        level: "warn",
        source: "app",
        event: "island.external_close",
        message: "岛窗被系统侧关闭，清理状态并按设置重建",
      });
      destroyIslandWindow("external-close");
      setTimeout(() => {
        if (!win && isIslandEnabled()) applyIslandSettings();
      }, 300);
    });

    setIslandSender((snapshot) => {
      try {
        created.webview?.rpc?.send.islandState(snapshot);
      } catch {
        // ignore
      }
    });

    // 挂载拖拽覆盖窗的依赖注入：岛窗矩形逐帧读（拖拽期间岛弹簧尺寸会变，
    // 不能缓存），结束通知走岛窗自己的 transport。
    configureMountDragOverlay({
      getIslandRect: () => (win?.ptr ? windowRectPhys(win.ptr) : null),
      notifyIsland: (mountId, destroyed) => {
        try {
          created.webview?.rpc?.send.islandMountDragEnd({ mountId, destroyed });
        } catch {
          // ignore
        }
      },
    });

    const hwnd = created.ptr;
    if (hwnd) applyNativeChrome(created, hwnd);
    else retryNativeChrome(created, 0);

    // §A5.2/§A5.3：setAlwaysOnTop 的 level 在 darwin 低于菜单栏(24)，岛贴顶后
    // 会被半透明菜单栏盖住。走安全路径（CGWindowList 按 pid+frame 匹配 →
    // [NSApp windowWithWindowNumber:] → setLevel:25），绝不盲发 win.ptr 的
    // objc_msgSend（真机陷阱崩实测，见 island-anchor-spec.md §A5.3）。
    // 建窗瞬间窗口可能尚未进 window server，按 §A5.4 延迟重试。
    created.setAlwaysOnTop(true);
    scheduleIslandMenuBarLevelRaise(created, frame);
    // macOS 文件拖放：Electrobun 原生层没给 webview 注册 dragged types
    // （Finder 拖文件连 dragenter 都到不了 DOM），FFI 手动补注册，见
    // macos-island-file-drop-ffi/spec.md。
    const fileDrop = created.ptr ? registerIslandFileDrop(created.ptr) : null;
    // 非 macOS 没有这个 FFI 补丁（Electrobun 只在 macOS 漏注册 dragged types），
    // 那属于平台分支而不是失败：原来一律记 warn，每次启动都往 app.log 塞一条
    // 「注册失败（not-darwin）」，把真正的失败盖住。
    const dropNotApplicable = !fileDrop?.ok && fileDrop?.reason === "not-darwin";
    logEvent({
      level: fileDrop?.ok || dropNotApplicable ? "info" : "warn",
      source: "app",
      event: "island.file_drop_registered",
      message: fileDrop?.ok
        ? `岛窗 webview 文件拖放类型已注册（existing=${fileDrop.existing} total=${fileDrop.total}）`
        : dropNotApplicable
          ? "岛窗文件拖放：当前平台无需 FFI 补注册（仅 macOS 缺注册）"
          : `岛窗文件拖放注册失败（${fileDrop ? fileDrop.reason : "no-ptr"}）`,
      detail: fileDrop,
    });
    created.showInactive();
    startPolling();
    startTicking();
    // tick 静止时不推布局，建窗这一帧必须自己推一次，否则 webview 不知道尺寸/停靠边。
    pushLayout(true);
    notifyIslandNow();

    const display = resolveDisplay();
    logEvent({
      level: "info",
      source: "app",
      event: "island.created",
      message: "灵动岛窗口已创建",
      detail: {
        frame,
        native: isIslandNativeAvailable(),
        display: display
          ? {
              id: display.id,
              scaleFactor: display.scaleFactor,
              workArea: display.workArea,
            }
          : null,
      },
    });
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "island.create_failed",
      message: "灵动岛窗口创建失败",
      detail: { error: String(e) },
    });
  }
}

function retryNativeChrome(target: IslandWindow, attempt: number): void {
  if (win !== target || attempt > 20) return;
  const hwnd = target.ptr;
  if (hwnd) {
    applyNativeChrome(target, hwnd);
    return;
  }
  if (hwndReadyTimer) clearTimeout(hwndReadyTimer);
  hwndReadyTimer = setTimeout(() => retryNativeChrome(target, attempt + 1), 50);
}

function applyNativeChrome(target: IslandWindow, hwnd: unknown): void {
  // B30b：先关 DWM 的 1px 系统边框 + 圆角高亮（Win11 在 region 裁形窗口的
  // 圆角处会露出纯白弧线，触碰触发 DWM 重绘后才显形）。放在 styleIslandWindow
  // 之前：设置属性不依赖 region，先于首次裁剪生效避免边框闪一帧。
  disableDwmBorder(hwnd);
  const ok = styleIslandWindow(hwnd, readDock(), bodyW.pos, bodyH.pos, progress());
  // B34 建窗后 ex-style 实测值：验证 styleMask（UtilityWindow 等）是否真被
  // 原生层落到 WS_EX 上。TOOLWINDOW=0x80 / NOACTIVATE=0x8000000 /
  // APPWINDOW=0x40000 —— APPWINDOW 在位就等于「岛又出现在任务栏/Alt+Tab 了」。
  logEvent({
    level: "info",
    source: "app",
    event: "island.native_style",
    message: "岛窗建窗后 ex-style 实测值",
    detail: {
      ex: readWindowExStyle(hwnd)?.toString(16) ?? null,
      chrome: ok,
      native: isIslandNativeAvailable(),
    },
  });
  if (!ok) {
    logEvent({
      level: "warn",
      source: "app",
      event: "island.native_failed",
      message: "灵动岛原生修饰失败（岛形裁剪 / NOACTIVATE / TOOLWINDOW 未全部生效）",
      detail: { platform: process.platform, nativeAvailable: isIslandNativeAvailable() },
    });
  }
}

/** 设置变化后重算（位置 / 显示器 / 停靠边），不改变弹簧状态。 */
export function applyGeometry(force = false): void {
  if (!win) return;
  applySpringFrame(force);
  pushLayout(true);
}

function pushLayout(force = false): void {
  if (!win) return;
  const layout = currentLayout();
  const key = `${Math.round(layout.bodyWidth * 10)}:${Math.round(layout.bodyHeight * 10)}:${Math.round(layout.reveal * 100)}:${layout.open ? 1 : 0}:${layout.dock}`;
  if (!force && key === lastLayoutKey) return;
  lastLayoutKey = key;
  try {
    win.webview?.rpc?.send.islandLayout(layout);
  } catch {
    // 窗口正在销毁，忽略。
  }
}

/** 60fps 弹簧推进：尺寸变化就同步窗口 + 区域，并把布局推给 webview。 */
function startTicking(): void {
  if (tickTimer || hiddenForFullscreen) return;
  lastTickAt = nowSeconds();
  // A3 静止降频：收起 + 弹簧落位 + 无拖拽时隔 tick 工作（≈30Hz）——光标原生
  // 采样和 morph/落窗都停一半；悬停/展开/拖拽恢复 60Hz。用上一帧的意图状态
  // 判定，从静止到悬停最迟 ~33ms 响应，无感。
  let idlePhase = 0;
  /** 弹簧是否上一帧就已落位：只在「刚落位」的上升沿补一次内容层同步。 */
  let wasSettled = false;
  tickTimer = setInterval(() => {
    if (!win) return;
    const now = nowSeconds();
    const dt = now - lastTickAt;
    lastTickAt = now;
    idlePhase = (idlePhase + 1) & 1;
    const springsSettled = !islandDrag && bodyW.settled(0.05) && bodyH.settled(0.05);
    /** 静止降频只在收起态生效：悬停 / 展开 / 拖拽一律 60Hz（A3）。 */
    const idle = springsSettled && !motion.hover && !motion.open;
    /**
     * 落位沿必须补一针，**展开态也要补**：展开动画以 60fps 连续 setFrame，
     * WebView2 的 resize 队列可能停在中间一帧，视觉与几何都对、输入面却还是
     * 旧矩形（用户报的页码点 / 箭头 / 住民警全灭正是这一态）。旧写法把
     * `!anim.hover && !anim.open` 混进同一判据，结果只有收起落位才补针。
     * 重发当前帧走 ElectroBun 自己的路径（数值相同也有效）；建窗首帧同样
     * 命中这一分支，等于每次启动都做一次输入面对账自检。
     */
    if (springsSettled && !wasSettled) {
      resyncIslandContentBounds("settled");
      // B30c：落位沿顺手校验 ex-style——框架会在悬停期间重写窗口样式，
      // 把 NOREDIRECTIONBITMAP 打掉（白衬底边缘复现的根因），落位即自愈。
      ensureIslandStyleGate("tick-settled");
    }
    wasSettled = springsSettled;
    if (idlePhase && idle) return;
    // 悬停以系统光标为准（双向）：NOACTIVATE 窗口上 webview 的 mouseenter /
    // mouseleave 都可能晚投递甚至丢投递（实测 mouseenter 卡在「已在岛内」后，
    // 再次移入不会再上报，岛就再也展不开）。每帧直接问光标位置，事件只作兜底。
    // 同一份采样顺带估算光标速度，用于区分「明确离开」与「贴边徘徊」。
    const cursor = readIslandCursorState();
    if (cursor) {
      cursorFailSince = null;
      const prev = lastCursor;
      const frameDt = now - (prev?.at ?? now);
      if (prev && frameDt > 0.008 && frameDt < 0.25) {
        const vx = (cursor.x - prev.x) / frameDt;
        const vy = (cursor.y - prev.y) / frameDt;
        cursorSpeed = Math.hypot(vx, vy);
        cursorOutward = cursor.outward ? vx * cursor.outward.x + vy * cursor.outward.y : 0;
      }
      lastCursor = { x: cursor.x, y: cursor.y, at: now };
      // 拖拽中窗口跟着光标跑：悬停判定由拖拽态冻结（islandDragStart 已收起、
      // setIslandHover 已挡上报），这里不再触碰展开状态。审批到达宽限同理：
      // 光标不在岛上也不许把 hover 拉回 false，宽限过期后照常判定。
      if (cursor.inside !== motion.hover && !islandDrag && !permissionPinActive()) {
        setIslandHover(cursor.inside, "cursor");
      }
    } else {
      // B2 降级（P0-4 悬停冻结）：采样连续失败时若岛已展开且没有任何 webview
      // 悬停上报，说明展开决策所依赖的光标数据源已经不可信——超时强制收起，
      // 状态机回到收起态等待下一次成功采样，而不是永久卡在展开。
      if (cursorFailSince == null) cursorFailSince = now;
      if (
        motion.open &&
        !islandDrag &&
        cursorFailSince != null &&
        now - cursorFailSince >= ISLAND_CURSOR_DEGRADE_MS / 1000
      ) {
        logEvent({
          level: "warn",
          source: "app",
          event: "island.cursor_degrade",
          message: "光标连续采样失败，降级收起灵动岛",
          detail: { staleMs: Math.round((now - cursorFailSince) * 1000) },
        });
        cursorFailSince = null;
        setIslandHover(false, "cursor-degrade");
      }
    }
    // B15 拖岛：按下状态下每帧步进（读光标增量 → 平移 → 落窗口）。
    // 放在 idle 判定之前：拖拽中即使弹簧已落位也必须持续处理。
    if (islandDrag) islandDragStep();
    // B19d 补丁：拖拽中永不 idle。drag_start 清空 hover/open 意图后，若弹簧
    // 恰好停在展开尺寸（从展开态按住拖），旧的 idle 判定会把 morph 整个短路
    // ——弹簧永远停在展开位，islandDragStep 每帧只是把这个展开尺寸原样落窗，
    // 岛全程保持展开（实机复现：从展开态拖，不收胶囊）。拖拽期 morph 必须
    // 继续步进，收起分支才能把弹簧目标落到胶囊尺寸。
    if (!idle) {
      // 审批到达宽限按帧注入状态机：morph 的收起分支据此拒绝到期。
      motion.pinned = permissionPinActive();
      motion.morph(now, dt);
      applySpringFrame(false);
      pushLayout(false);
    }
  }, 16);
}

function stopTicking(): void {
  if (!tickTimer) return;
  clearInterval(tickTimer);
  tickTimer = null;
  lastTickAt = 0;
}

/**
 * 全屏应用在前台时收起岛。
 *
 * 为什么不能只靠 tick：岛隐藏后没有重绘需求，tick 停掉省电；但「什么时候该回来」
 * 必须继续探测 —— 所以放在 100ms 的 poll 里。有待处理授权时无条件显示：
 * 用户可能正在全屏做别的事，但授权是阻塞性的，必须能看见。
 */
function updateFullscreenVisibility(): void {
  if (!win) return;
  if (getSetting("ISLAND_HIDE_FULLSCREEN") !== "1") {
    if (hiddenForFullscreen) showAfterFullscreen("setting");
    return;
  }
  // 授权是阻塞性的：只要有待处理项就强制显示，哪怕仍在前台全屏应用里。
  if (listPendingPermissions().length > 0) {
    if (hiddenForFullscreen) showAfterFullscreen("permission");
    // 显示回来后重申「展开钉住」：hideForFullscreen 会把 open/hover 清零。
    refreshPermissionHold();
    return;
  }
  const fullscreen = isForegroundFullscreen();
  if (fullscreen == null) return; // 平台不支持：保持现状
  if (fullscreen) hideForFullscreen();
  else if (hiddenForFullscreen) showAfterFullscreen("fullscreen-exit");
}

function hideForFullscreen(): void {
  if (!win || hiddenForFullscreen) return;
  hiddenForFullscreen = true;
  // 收起形态再隐藏：回来时是药丸，不会突然弹出一块上次展开的面板。
  motion.reset();
  lastCursor = null;
  cursorFailSince = null;
  cursorSpeed = 0;
  cursorOutward = 0;
  bodyW.snap(ISLAND_BAR.width);
  bodyH.snap(ISLAND_BAR.height);
  stopTicking();
  try {
    win.hide();
  } catch {
    // ignore
  }
  logEvent({
    level: "info",
    source: "app",
    event: "island.auto_hide",
    message: "前台全屏应用，自动收起灵动岛",
  });
}

function showAfterFullscreen(reason: string): void {
  if (!win || !hiddenForFullscreen) return;
  hiddenForFullscreen = false;
  try {
    win.showInactive();
  } catch {
    // ignore
  }
  applyGeometry(true);
  startTicking();
  notifyIslandNow();
  logEvent({
    level: "info",
    source: "app",
    event: "island.auto_show",
    message: "灵动岛恢复显示",
    detail: { reason },
  });
}

/** 位置 / 分辨率 / 缩放 / 显示器插拔兜底（比 tick 低频）。 */
function startPolling(): void {
  if (pollTimer) return;
  let ticks = 0;
  pollTimer = setInterval(() => {
    if (!win) return;
    // 全屏检测保持 100ms（决定岛藏/现，慢了会闪一下）；显示器兜底 500ms 一次即可，
    // 每次强制刷新缓存，拓扑变化最迟半秒内落到窗口上。
    ticks += 1;
    updateFullscreenVisibility();
    // B30c：500ms 一次的 ex-style 兜底自愈——悬停中不落位沿，样式被框架改写后
    // 最迟半秒修复（白边是静态视觉，瞬时不影响交互）。
    if (!hiddenForFullscreen && ticks % 5 === 0) {
      allDisplays(true);
      applySpringFrame(false);
      ensureIslandStyleGate("poll");
    }
  }, 100);
}

/**
 * B30c ex-style 自愈门禁：只读校验，漂移才重补。状态变化（ok↔repaired↔failed）
 * 才记日志，避免 tick/poll 双路高频刷日志。
 */
function ensureIslandStyleGate(source: string): void {
  if (!win?.ptr || !isIslandNativeAvailable()) return;
  const result = ensureIslandWindowStyle(win.ptr);
  if (result !== lastStyleGateResult) {
    lastStyleGateResult = result;
    if (result === "repaired") {
      // 首次补 = 预期路径，不是异常：建窗时应用内写 ex-style 会被系统拒绝
      // （err=87，B30d/B34 已定位到 Electrobun 进程内），所以每个新窗口都要靠
      // 外部 worker 补一次。原来这一次也记 warn，于是每次启动都有一条「漂移」，
      // 真正需要关注的「补好之后又漂」反而被淹掉。
      const expectedFirst = !styleGateRepairedOnce;
      styleGateRepairedOnce = true;
      logEvent({
        level: expectedFirst ? "info" : "warn",
        source: "app",
        event: "island.style_gate",
        message: expectedFirst
          ? "岛窗首次补 ex-style（建窗时应用内写入被系统拒绝，走外部 worker，属预期）"
          : "岛窗 ex-style 再次漂移，已 spawn 外部 worker 修复（TOOLWINDOW/NOACTIVATE/APPWINDOW）",
        detail: { source, diag: lastStyleDiag, expectedFirst },
      });
      return;
    }
    if (result === "failed") {
      logEvent({
        level: "error",
        source: "app",
        event: "island.style_gate",
        message: "岛窗 ex-style 修复失败",
        detail: { source, diag: lastStyleDiag },
      });
    }
  }
}

let lastStyleGateResult: "ok" | "repaired" | "failed" = "ok";
/** 当前窗口是否已经补过一次 ex-style（用于区分「预期首补」与「补好又漂」）。 */
let styleGateRepairedOnce = false;

function stopTimers(): void {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  if (tickTimer) {
    clearInterval(tickTimer);
    tickTimer = null;
  }
  if (hwndReadyTimer) {
    clearTimeout(hwndReadyTimer);
    hwndReadyTimer = null;
  }
  lastFrameKey = "";
  lastLayoutKey = "";
  lastDisplaySig = "";
  viewportMismatchStreak = 0;
  lastContentResyncAt = 0;
  viewportOnlineLogged = false;
}

export function destroyIslandWindow(reason: string): void {
  const target = win;
  if (!target) {
    stopTimers();
    setIslandSender(null);
    return;
  }
  win = null;
  lastFrame = null;
  motion.reset();
  lastCursor = null;
  cursorFailSince = null;
  cursorSpeed = 0;
  cursorOutward = 0;
  hiddenForFullscreen = false;
  stopTimers();
  // 挂载拖拽覆盖窗跟岛共生死：岛没了拖拽域也没了（中止会话 + 关覆盖窗）。
  shutdownMountDragOverlay();
  setIslandSender(null);
  try {
    target.close();
  } catch {
    // ignore
  }
  logEvent({
    level: "info",
    source: "app",
    event: "island.destroyed",
    message: "灵动岛窗口已销毁",
    detail: { reason },
  });
}

/** 设置页的显示器下拉。 */
export function listIslandDisplays(): IslandDisplayInfo[] {
  try {
    return Screen.getAllDisplays().map((d) => ({
      id: d.id,
      // label 只放硬件信息；「主显示器 / 显示器 N」由设置页按当前语言拼。
      label: `${d.bounds.width}×${d.bounds.height}${d.scaleFactor !== 1 ? ` @${Math.round(d.scaleFactor * 100)}%` : ""}`,
      width: d.bounds.width,
      height: d.bounds.height,
      scaleFactor: d.scaleFactor,
      isPrimary: d.isPrimary,
    }));
  } catch {
    return [];
  }
}
