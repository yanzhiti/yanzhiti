/**
 * 独立宠物窗（岛宠一体 B6，docs/dynamic-island-pet-design.md §2）。
 *
 * B27 起岛启用期间就**预建一个隐藏窗口**：四只 GLB 各 33–38MB，拖出那一刻
 * 才建窗 + 解析模型必然来不及（实机：拖着跟空窗，过一会儿才冒出白泽）。
 * 拖出只是把它定位到光标并显示，回家/关岛才销毁；回家后立刻重建预热窗。
 * 窗口模型直接采用 Loomy pet-window 已验证的模式：
 * - 固定窗口模型：尺寸恒定（气泡预留带 + 精灵盒），气泡只在渲染层显隐；
 * - 主进程拖拽循环：16ms 读系统光标**增量**（物理 ÷ 实际窗口缩放比 → 逻辑）
 *   推进精灵位置，快速移动不脱离、DPI 缩放下不错位（坐标契约见 shared/pet.ts
 *   dragFrame）；
 * - 位置持久化，重启回到原地；销毁重建，不做 hide/show 复用。
 *
 * 硬约束（phase0 清单，island-native.ts 同款）：NOACTIVATE / TOOLWINDOW /
 * SetWindowRgn T 形命中区；「宠物离家不承担通知职责」——这里只发 petState
 * 形态/情绪，不转发任何业务通知。
 *
 * 依赖方向：本模块**不** import island-window / island-state（会成环）。
 * 岛窗 frame 由 index.ts 启动时注入（getIslandFrame）；Agent 运行态由
 * island-state 注入（setPetAutoHomeChecker）；离家状态变化经
 * setPetAwayChangedListener 回流岛快照。
 */

import { BrowserView, BrowserWindow, Screen } from "electrobun/bun";
import type { AppRPC } from "./rpc";
import { logEvent } from "./app-log";
import { getSetting, updateSettings } from "./db/settings";
import { listPendingPermissions } from "./agent-interactions";
import {
  ensurePetWindowStyle,
  isForegroundFullscreen,
  isIslandNativeAvailable,
  isMouseLeftDown,
  applyPetRegion,
  islandFrameScale,
  readCursorPoint,
  stylePetWindow,
} from "./island-native";
import {
  PET_CHEER_MS,
  PET_DRAG_TIMEOUT_MS,
  PET_HOME_RADIUS,
  PET_MARGIN,
  PET_SPRITE,
  PET_WIN_W,
  computePetBounds,
  cursorNearIsland,
  dragFrame,
  makePetState,
  normalizePetKind,
  petSpriteCenter,
  petSpriteOffset,
  resolvePetUiState,
  petWinSize,
  pickPetDisplay,
  type PetKind,
  type PetMood,
  type PetSpeech,
  type PetUiState,
} from "../shared/pet";

type Rect = { x: number; y: number; width: number; height: number };

type Config = {
  url: string;
  /** 岛窗当前 frame（逻辑像素）；岛未创建时为 null。 */
  getIslandFrame: () => Rect | null;
};

type PetWindow = BrowserWindow & {
  webview?: {
    rpc?: {
      send: { petState: (state: PetUiState) => void; petSpeak: (speech: PetSpeech) => void };
    };
  };
};

let config: Config | null = null;
let win: PetWindow | null = null;
let dragTimer: ReturnType<typeof setInterval> | null = null;
let dragGuardTimer: ReturnType<typeof setTimeout> | null = null;
let pollTimer: ReturnType<typeof setInterval> | null = null;
let hwndReadyTimer: ReturnType<typeof setTimeout> | null = null;
/**
 * 拖拽状态（岛窗 B15 同款坐标契约）：精灵期望左上角用**逻辑坐标**推进，
 * 原生光标（GetCursorPos，物理像素）只做增量基准 —— 不做物理→逻辑的绝对
 * 换算（多屏混合 DPI 无契约），偏移量 = (scale-1)×光标坐标的「越拖越偏」
 * 就是从这里根治的。
 */
let dragLogicalSprite: { x: number; y: number } | null = null;
/** 上一次原生光标位置（物理像素，增量基准）。 */
let lastDragCursor: { x: number; y: number } | null = null;
/** B27：上一帧已落下的窗口几何，位置没变就不重复 setFrame（少发原生窗口消息）。 */
let lastDragFrame: Rect | null = null;
let away = false;
let fullscreenHidden = false;
let lastState: PetUiState | null = null;
/** B27：窗口是否已显示（预热期 hidden、away=false；显示期 away=true）。 */
let windowVisible = false;
/** 启动顺序：applyIslandSettings 先于 configurePetWindow，预热请求先暂存。 */
let prewarmRequested = false;
/** 渲染层显式上报的「当前 kind 的 3D 模型已加载完」，切种类即作废。 */
let readyKind: PetKind | null = null;

/** Agent 是否在跑（island-state 注入，避免 island-state ↔ pet-window 成环）。 */
let autoHomeChecker: (() => boolean) | null = null;
/** 离家状态变化 → 岛快照回流（同上，注入）。 */
let awayListener: (() => void) | null = null;

export function configurePetWindow(next: Config): void {
  config = next;
  // applyIslandSettings() 在启动时先于 configurePetWindow 跑，那次预热请求
  // 因缺 config 被暂存；这里补齐，岛开着就一定有预热窗。
  if (prewarmRequested) {
    prewarmRequested = false;
    prewarmPetWindow();
  }
}

export function setPetAutoHomeChecker(fn: (() => boolean) | null): void {
  autoHomeChecker = fn;
}

export function setPetAwayChangedListener(fn: (() => void) | null): void {
  awayListener = fn;
}

/** 宠物是否离家（岛快照的 petAway 字段来源）。 */
export function isPetAway(): boolean {
  return away;
}

function setAway(next: boolean): void {
  if (away === next) return;
  away = next;
  try {
    awayListener?.();
  } catch {
    // 岛推送失败不影响宠物窗。
  }
}

/**
 * B20：跟身宠种类跟随 ISLAND_PET_KIND（设置里选谁，拖出来的就是谁）。
 * 每次推状态都现读设置——不缓存，设置页切换后下一帧就是新精灵。
 */
function currentKind(): PetKind {
  return normalizePetKind(getSetting("ISLAND_PET_KIND"));
}

/** B27：状态只由 mood + kind 决定，构造走单源出口，杜绝写死白泽 / peng。 */
function pushMood(mood: PetMood): void {
  pushState(makePetState(mood, currentKind()));
}

function definePetRPC() {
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
        // 渲染层按住精灵再拖：offset 为窗口内坐标（webview 客户区即窗口）。
        petDragStart: async ({ offsetX, offsetY }) => {
          startDrag({ x: offsetX, y: offsetY });
          return { ok: true };
        },
        petDragEnd: async () => {
          stopDrag(true);
          return { ok: true };
        },
        // 戳一戳 / 渲染层自发气泡出现时上报：主进程临时扩回 T 形命中区。
        petPokeBubble: async () => {
          petBubblePulse();
          return { ok: true };
        },
        // B27：webview 就绪后主动拉权威状态。建窗瞬间的 message 推送可能丢，
        // 渲染层拿到这条之前不画任何宠物（fail-closed）。
        petStateSync: async () => resolvePetUiState(lastState, currentKind()),
        // B27：当前 kind 的 3D 模型已加载完，预热窗才算真正可用。
        petReady: async ({ kind }) => {
          readyKind = normalizePetKind(kind);
          logEvent({
            level: "info",
            source: "app",
            event: "pet.prewarm_ready",
            message: "宠物窗模型已就绪",
            detail: { kind: readyKind, visible: windowVisible },
          });
          return { ok: true };
        },
      },
      messages: {},
    },
  });
}

function pushState(state: PetUiState): void {
  lastState = state;
  if (!win) return;
  try {
    win.webview?.rpc?.send.petState(state);
  } catch {
    // 窗口正在销毁，忽略。
  }
}

/**
 * 白泽开口推送（B8）：宠物离家时由 pet-speech 调用（文本 + 可空音频）。
 * 窗口不存在 / 正在销毁时静默忽略——语音不保证送达，绝不为此重建窗口。
 */
export function pushPetSpeech(speech: PetSpeech): void {
  if (!win) return;
  // 气泡画在精灵上方的预留带里，而预留带默认不在命中区（无气泡时不劫持桌面
  // 右键）。先扩回 T 形再推送，气泡才不会被 region 视觉裁掉、也才接得住点击。
  petBubblePulse();
  try {
    win.webview?.rpc?.send.petSpeak(speech);
  } catch {
    // ignore
  }
}

/**
 * 气泡命中带脉冲：气泡（语音 / 戳一戳）显示期间临时把命中区扩回 T 形
 * （含气泡预留带），到点收缩回精灵盒。重复调用幂等（只重置计时）。
 * 无气泡时不扩带——220×64 的隐形带会吞掉桌面右键，被用户当成「软件有问题」。
 */
let bubbleBandTimer: ReturnType<typeof setTimeout> | null = null;
const PET_BUBBLE_BAND_MS = 3000; // 渲染层气泡 2800ms + 收尾余量

function petBubblePulse(): void {
  if (!win) return;
  const hwnd = win.ptr;
  if (hwnd) applyPetRegion(hwnd, null, true);
  if (bubbleBandTimer) clearTimeout(bubbleBandTimer);
  bubbleBandTimer = setTimeout(() => {
    bubbleBandTimer = null;
    if (!win) return;
    const h = win.ptr;
    if (h) applyPetRegion(h, null, false);
  }, PET_BUBBLE_BAND_MS);
}

let cheerTimer: ReturnType<typeof setTimeout> | null = null;

/**
 * B20：设置里换了灵宠 → 宠物窗实时跟着换（不用拖回家重出）。
 * 窗口开着就按新种类重推当前情绪；关着则是空操作（下次拖出自然读新值）。
 */
export function refreshPetKind(): void {
  // 换种类 = 换 GLB，旧模型的 ready 立即作废（预热窗/在外窗一视同仁）。
  readyKind = null;
  if (!win || !lastState) return;
  pushState(makePetState(lastState.mood, currentKind()));
}

/**
 * B9.8 回合完成庆祝：宠物离家（宠物窗开着）时把白泽推成 cheer——
 * 桌面上的它也会为任务完成蹦一下（与岛上的 happy 蹦跳同源同义）。
 * 与 PET_TTS 门控无关（庆祝是视觉表达，不扰人）；拖拽中不庆祝；
 * PET_CHEER_MS 到点回落 wander。窗口不存在时是空操作。
 */
export function petCheer(): void {
  if (!win || dragTimer) return;
  pushMood("cheer");
  if (cheerTimer) clearTimeout(cheerTimer);
  cheerTimer = setTimeout(() => {
    cheerTimer = null;
    // 拖拽会打断回落（startDrag 已推 drag 态），回落只对仍处 cheer 的窗生效。
    if (win && !dragTimer && lastState?.mood === "cheer") {
      pushMood("wander");
    }
  }, PET_CHEER_MS);
}

function readSavedSprite(): { x: number; y: number } | null {
  try {
    const raw = getSetting("PET_SPRITE_POS");
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { x?: unknown; y?: unknown };
    if (typeof parsed.x !== "number" || typeof parsed.y !== "number") return null;
    return { x: parsed.x, y: parsed.y };
  } catch {
    return null;
  }
}

function persistSprite(spriteTopLeft: { x: number; y: number }): void {
  try {
    updateSettings({ PET_SPRITE_POS: JSON.stringify(spriteTopLeft) });
  } catch {
    // 持久化失败不影响本次闲逛；下次拖出用默认落点。
  }
}

function persistFromWindow(): void {
  if (!win) return;
  const off = petSpriteOffset();
  try {
    const rect = win.getFrame();
    persistSprite({ x: Math.round(rect.x + off.x), y: Math.round(rect.y + off.y) });
  } catch {
    // ignore
  }
}

/**
 * 由「精灵期望左上角」算窗口 frame：建窗与预热窗复用同一个几何出口。
 * pickPoint 默认取精灵左上角；拖出时传光标，保证与 dragTick 的选屏判定
 * 用同一个点（多屏边界上差 48×52px 就可能选到另一块屏）。
 */
function frameForSprite(
  spriteTopLeft: { x: number; y: number },
  pickPoint: { x: number; y: number } = spriteTopLeft,
): Rect {
  const display = pickPetDisplay(cachedDisplays(), pickPoint);
  const workArea = display?.workArea ?? { x: 0, y: 0, width: 1920, height: 1040 };
  const bounds = computePetBounds({ workArea, savedSprite: spriteTopLeft });
  const size = petWinSize();
  return { x: bounds.x, y: bounds.y, width: size.width, height: size.height };
}

/**
 * B27 预热：岛启用期间常驻一个**隐藏**宠物窗，WebGL 与当前种类的 GLB 提前
 * 就绪。visible=false 时窗口建好但不 showInactive，away 保持 false（宠物仍
 * 算在家，岛上的住民照常显示），因此也不会被全屏隐藏/自动奔回逻辑碰。
 */
export function prewarmPetWindow(): void {
  if (!config) {
    // 启动时 applyIslandSettings() 先于 configurePetWindow()，暂存请求。
    prewarmRequested = true;
    return;
  }
  if (win || away) return; // 已预热，或宠物正在外面（窗口已显示）。
  const anchor = readSavedSprite() ?? { x: PET_MARGIN, y: PET_MARGIN };
  ensureWindow(frameForSprite(anchor), false);
}

function ensureWindow(frame: Rect, visible: boolean): void {
  if (win || !config) return;
  fullscreenHidden = false;
  windowVisible = visible;
  readyKind = null;
  // 新窗状态从零建立，恒为当前选中种类的闲逛态；不复用 lastState（它可能
  // 带着上一次 drag 或旧种类）。渲染层首帧还会主动 petStateSync 重放一次。
  const initial = resolvePetUiState(null, currentKind());
  lastState = initial;
  try {
    const created = new BrowserWindow({
      title: "YANZHITI Pet",
      url: config.url,
      // 与岛同理：transport 绑定按 webview 走，宠物窗必须有自己的 RPC 实例。
      rpc: definePetRPC(),
      frame: { x: frame.x, y: frame.y, width: frame.width, height: frame.height },
      transparent: true,
      activate: false,
      hidden: true,
      titleBarStyle: "hidden",
      // B34 与岛同款：宠物窗是桌面挂件，不进任务栏 / Alt+Tab / 任务视图，
      // 不允许被系统侧单独关掉（B30d 实测事后 SetWindowLongPtrW 写不进去，
      // 样式位必须建窗时给）。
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
    }) as unknown as PetWindow;
    win = created;

    // B34 系统侧关闭拦截：任务视图 X / Alt+F4 一律拒绝。宠物窗的生命周期由
    // 岛开关与拖出 / 回家流程管理；自己的销毁走 BrowserWindow.close()（绕过
    // will-close），不受影响。
    created.on("will-close", (event: unknown) => {
      const e = event as { data?: { id?: number }; response?: { allow: boolean } };
      e.response = { allow: false };
      logEvent({
        level: "info",
        source: "app",
        event: "pet.close_blocked",
        message: "拒绝系统侧的宠物窗关闭请求",
        detail: { id: e.data?.id ?? null },
      });
    });

    const hwnd = created.ptr;
    if (hwnd) stylePetWindow(hwnd, null, bubbleBandTimer != null);
    else retryNativeChrome(created, 0);

    created.setAlwaysOnTop(true);
    if (visible) created.showInactive();
    startPolling();
    pushState(initial);

    logEvent({
      level: "info",
      source: "app",
      event: "pet.created",
      message: visible ? "宠物窗已创建（拖出）" : "宠物窗已预热（隐藏）",
      detail: { frame, visible, kind: initial.kind, native: isIslandNativeAvailable() },
    });
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "pet.create_failed",
      message: "宠物窗创建失败",
      detail: { error: String(e), visible },
    });
  }
}

function retryNativeChrome(target: PetWindow, attempt: number): void {
  if (win !== target || attempt > 20) return;
  const hwnd = target.ptr;
  if (hwnd) {
    stylePetWindow(hwnd, null, bubbleBandTimer != null);
    return;
  }
  if (hwndReadyTimer) clearTimeout(hwndReadyTimer);
  hwndReadyTimer = setTimeout(() => retryNativeChrome(target, attempt + 1), 50);
}

function destroyPetWindow(reason: string): void {
  stopLoops();
  const target = win;
  win = null;
  windowVisible = false;
  readyKind = null;
  fullscreenHidden = false;
  lastDragFrame = null;
  if (bubbleBandTimer) {
    clearTimeout(bubbleBandTimer);
    bubbleBandTimer = null;
  }
  if (target) {
    try {
      target.close();
    } catch {
      // ignore
    }
  }
  logEvent({
    level: "info",
    source: "app",
    event: "pet.destroyed",
    message: "宠物窗已关闭",
    detail: { reason },
  });
}

function stopLoops(): void {
  if (dragTimer) {
    clearInterval(dragTimer);
    dragTimer = null;
  }
  if (dragGuardTimer) {
    clearTimeout(dragGuardTimer);
    dragGuardTimer = null;
  }
  dragLogicalSprite = null;
  lastDragCursor = null;
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  if (hwndReadyTimer) {
    clearTimeout(hwndReadyTimer);
    hwndReadyTimer = null;
  }
  if (cheerTimer) {
    clearTimeout(cheerTimer);
    cheerTimer = null;
  }
}

// ---------------------------------------------------------------------------
// 拖拽（同一只被拎起）：主进程循环钉住光标；mouseup 由宠物窗渲染层回报。
// ---------------------------------------------------------------------------

function startDrag(_offset: { x: number; y: number }): void {
  // offset（webview 抓取点，窗口内逻辑坐标）不再参与几何：增量拖拽下抓取点
  // 相对宠物的位置天然保持。基线取「当前窗口里精灵的真实位置」（getFrame 是
  // 逻辑坐标权威）—— 用户按住的就是宠物本体，光标必然压在它身上，零跳变；
  // 物理光标只做增量基准，绝不做物理→逻辑的绝对换算（岛窗 B15 教训）。
  lastDragCursor = readCursorPoint();
  dragLogicalSprite = null;
  try {
    const frame = win?.getFrame();
    if (frame) {
      const off = petSpriteOffset();
      dragLogicalSprite = { x: frame.x + off.x, y: frame.y + off.y };
    }
  } catch {
    // 窗口正在销毁：dragTick 里 dragLogicalSprite 为 null 会自行停拖。
  }
  if (dragTimer) clearInterval(dragTimer);
  lastDragFrame = null;
  dragTimer = setInterval(dragTick, 16);
  pushMood("drag");
  // 拖拽安全超时：宠物窗丢了 mouseup（窗口被系统吞事件等）自动落地，不永久挂拖拽态。
  if (dragGuardTimer) clearTimeout(dragGuardTimer);
  dragGuardTimer = setTimeout(() => {
    if (dragTimer) stopDrag(true);
  }, PET_DRAG_TIMEOUT_MS);
}

function dragTick(): void {
  if (!win) {
    stopDrag(false);
    return;
  }
  // 松手判定首选物理左键（island-window 拖拽的同款兜底，注释见彼处）：岛宠
  // 一体拖出（petGrab）时宠物窗是**按住左键的半路**创建的，webview 从没见过
  // mousedown，mouseup 也就永远不会来——单靠 webview 回报放下，从岛上拖出的
  // 宠物松手后不会落地（B22 实机），只能等 20s 超时。按键已松 = 放下，
  // persist=true 走落地/拖回判定。null = 原生判不了按键，跳过（fail-open），
  // 仍由 webview mouseup + PET_DRAG_TIMEOUT_MS 兜底。
  if (isMouseLeftDown() === false) {
    stopDrag(true);
    return;
  }
  const cursor = readCursorPoint();
  if (!cursor) return;
  if (!lastDragCursor) {
    // 首帧只建物理基准，不平移（避免起手跳变）。
    lastDragCursor = cursor;
    return;
  }
  if (!dragLogicalSprite) return;
  // 物理 → 逻辑：增量 ÷ 实际窗口缩放比（岛窗 B15 同款）。跨显示器拖动时
  // 缩放比取当前窗口的，边界两侧各差一档 DPI 的误差只影响边界附近几帧。
  const rawScale = islandFrameScale(win.ptr, petWinSize().width);
  const scale = rawScale != null && rawScale > 0 ? rawScale : 1;
  const dx = (cursor.x - lastDragCursor.x) / scale;
  const dy = (cursor.y - lastDragCursor.y) / scale;
  lastDragCursor = cursor;
  if (dx === 0 && dy === 0) return;
  dragLogicalSprite = { x: dragLogicalSprite.x + dx, y: dragLogicalSprite.y + dy };
  // 选屏按精灵逻辑位置（与工作区同一个坐标域）；夹取交给 dragFrame。
  let workArea: Rect = { x: 0, y: 0, width: 1920, height: 1040 };
  try {
    const display = pickPetDisplay(cachedDisplays(), dragLogicalSprite);
    if (display) workArea = display.workArea;
  } catch {
    // 用兜底工作区。
  }
  const frame = dragFrame({ spriteTopLeft: dragLogicalSprite, workArea });
  // 夹取后的精灵位置回写：下一帧增量从夹取后的位置继续，不会「贴边时越拖越飘」。
  dragLogicalSprite = { x: frame.x + petSpriteOffset().x, y: frame.y + petSpriteOffset().y };
  // 光标没动（或已被工作区夹取到同一位置）就别再发一次原生 setFrame：
  // 每 16ms 一条窗口移动消息在 Windows 上会拖慢整个 UI 线程。
  if (
    lastDragFrame &&
    lastDragFrame.x === frame.x &&
    lastDragFrame.y === frame.y &&
    lastDragFrame.width === frame.width &&
    lastDragFrame.height === frame.height
  ) {
    return;
  }
  try {
    win.setFrame(frame.x, frame.y, frame.width, frame.height);
    lastDragFrame = frame;
  } catch {
    // 窗口正在销毁。
  }
}

/**
 * 显示器缓存（island-window 同款教训）：`Screen.getAllDisplays()` 每帧走一次
 * 原生枚举 + JSON 解析不可接受，拓扑只在插拔/改分辨率时变，500ms 缓存足够。
 * scaleFactor 一并缓存：物理→逻辑换算的无窗回落用。
 */
const DISPLAY_CACHE_MS = 500;
let displayCache: {
  at: number;
  list: Array<{ workArea: Rect; isPrimary?: boolean; scaleFactor?: number }>;
} | null = null;

function cachedDisplays(): Array<{ workArea: Rect; isPrimary?: boolean; scaleFactor?: number }> {
  const now = performance.now();
  if (displayCache && now - displayCache.at < DISPLAY_CACHE_MS) return displayCache.list;
  try {
    const list = Screen.getAllDisplays() as unknown as Array<{
      workArea: Rect;
      isPrimary?: boolean;
      scaleFactor?: number;
    }>;
    displayCache = { at: now, list };
    return list;
  } catch {
    displayCache = null;
    return [];
  }
}

/**
 * 物理→逻辑的缩放比估计（拖出瞬间用）：优先当前窗口的实际缩放
 * （islandFrameScale 按真实像素反推），无窗 / 拿不到时回落岛侧显示器的
 * scaleFactor（拖出点必在岛附近），再回落 1（DPI 100% 本来就一致）。
 * darwin 不走这条路：readCursorPoint 在 mac 上已是逻辑坐标
 * （Screen.getCursorScreenPoint），再按 Retina scaleFactor 除会把宠物
 * 错位冒出（拖出点跑到半个屏幕外），直接 1。
 */
function dragScaleHint(): number {
  if (process.platform !== "win32") return 1;
  if (win) {
    try {
      const raw = islandFrameScale(win.ptr, petWinSize().width);
      if (raw != null && raw > 0) return raw;
    } catch {
      // ignore
    }
  }
  const islandFrame = config?.getIslandFrame() ?? null;
  const point = islandFrame ? { x: islandFrame.x, y: islandFrame.y } : null;
  const display = pickPetDisplay(cachedDisplays(), point);
  const sf = display?.scaleFactor;
  return typeof sf === "number" && sf >= 0.5 && sf <= 4 ? sf : 1;
}

/**
 * 停止拖拽。persist=true（真实松手）：靠近岛体 → 回家销毁；否则落地闲逛
 * （当前选中种类）并持久化位置。persist=false 仅清循环（窗口即将销毁）。
 */
function stopDrag(persist: boolean): void {
  // 清空拖拽态前先暂存精灵中心（逻辑坐标域）：回岛判定要用。dragLogicalSprite
  // 是精灵左上角（startDrag / dragTick 的回写都是），中心 = + 精灵盒半宽半高。
  const spriteCenter = dragLogicalSprite ? petSpriteCenter(dragLogicalSprite) : null;
  if (dragTimer) {
    clearInterval(dragTimer);
    dragTimer = null;
  }
  if (dragGuardTimer) {
    clearTimeout(dragGuardTimer);
    dragGuardTimer = null;
  }
  lastDragFrame = null;
  dragLogicalSprite = null;
  lastDragCursor = null;
  if (!persist || !win) return;
  const frame = config?.getIslandFrame() ?? null;
  /**
   * 回岛判定用**精灵中心**（逻辑域），不再用系统光标：GetCursorPos 是物理
   * 像素，岛 frame 是逻辑像素，DPI ≠ 100% 的机器上偏差 = (scale-1)×光标坐标，
   * 岛附近松手永不命中（实机 200% 缩放：20 次拖拽只有 1 次手动回岛成功，
   * 其余全靠 auto_agent_running 兜底；60 次 landed 全部 nearIsland:false）。
   * 松手瞬间精灵中心就钉在光标下（dragTick 增量跟随），语义等价；且不依赖
   * 原生光标 API（mac / FFI 失效时 readCursorPoint 返回 null 的路径也顺带修好）。
   */
  if (spriteCenter && cursorNearIsland(spriteCenter, frame, PET_HOME_RADIUS)) {
    returnHome("drop_near_island");
    return;
  }
  // 落地：按当前种类落地闲逛（B20 跟身宠随灵宠）。精灵左上角持久化（重启回原地）。
  persistFromWindow();
  pushMood("wander");
  logEvent({
    level: "info",
    source: "app",
    event: "pet.landed",
    message: "宠物落地闲逛",
    detail: {
      nearIsland: Boolean(
        spriteCenter && cursorNearIsland(spriteCenter, frame, PET_HOME_RADIUS * 3),
      ),
    },
  });
}

/** 回家：销毁宠物窗 + 离家状态复位（岛上的空窝换回住民）。 */
function returnHome(reason: string): void {
  destroyPetWindow(reason);
  setAway(false);
  // B27：回家后立刻重建隐藏预热窗，下一次拖出仍是零等待、同一只 3D 宠。
  prewarmPetWindow();
  logEvent({
    level: "info",
    source: "app",
    event: "pet.home",
    message: "宠物回到岛上",
    detail: { reason },
  });
}

/**
 * 岛被关掉时调用（applyIslandSettings 总开关分支）：跟身宠随之退场。
 * 岛是宠物隐喻的锚——窝、回家、自动奔回全都指向岛，岛不在了宠物窗就是
 * 收不到任何信的孤儿（B22 实机：关灵动岛宠物还挂在桌面上）。
 * 窗口不在且宠物在家 = 空操作；反之销毁窗口并复位离家状态（岛重开后住民在家）。
 */
export function removePetForIslandOff(): void {
  // 岛关了就不再预热（包括启动期暂存的请求），否则会留一个孤儿隐藏窗。
  prewarmRequested = false;
  if (!win && !away) return;
  destroyPetWindow("island_disabled");
  setAway(false);
}

// ---------------------------------------------------------------------------
// 低频兜底轮询：自动奔回（Agent 开跑）+ 全屏隐藏（与岛同一套规则）。
// ---------------------------------------------------------------------------

function startPolling(): void {
  if (pollTimer) return;
  pollTimer = setInterval(() => {
    if (!win || !away) return;
    // 自动奔回：工作发生在家里是整个隐喻的核心（设计稿 §2，默认开、可关）。
    // 拖拽中不打断——用户手上还捏着它呢。
    if (!dragTimer && autoHomeChecker?.() && getSetting("PET_AUTO_HOME") !== "0") {
      returnHome("auto_agent_running");
      return;
    }
    // 全屏隐藏：与岛同款判定（授权待处理时强制显示——虽然宠物不承担通知，
    // 但授权卡片在岛上，岛自己会强制显示；宠物跟隐藏规则走即可）。
    if (getSetting("ISLAND_HIDE_FULLSCREEN") === "1" && !dragTimer) {
      const pending = listPendingPermissions().length > 0;
      const fullscreen = isForegroundFullscreen();
      if (fullscreen === true && !pending) {
        if (!fullscreenHidden) {
          fullscreenHidden = true;
          try {
            win.hide();
          } catch {
            // ignore
          }
        }
        return;
      }
      if (fullscreen === false && fullscreenHidden) {
        fullscreenHidden = false;
        try {
          win.showInactive();
        } catch {
          // ignore
        }
      }
    }
    // B34 ex-style 门禁（与岛同款）：漂移（APPWINDOW 回来 / TOOLWINDOW 丢失）
    // 时 spawn 外部 worker 修复——应用内写入被系统拒绝（B34），外部进程有效。
    // 只在宠物可见时检查：隐藏窗本就不出现在任务栏/Alt+Tab，无需修复。
    if (!dragTimer) {
      ensurePetWindowStyle(win.ptr);
    }
  }, 500);
}

/**
 * 从岛上拖出（island RPC `petGrab` 的落点）。B27：优先复用预热窗 —— 窗口与
 * 3D 模型早已就绪，拖出只需「定位到光标 + 显示 + 进拖拽循环」，临界路径上
 * 不再有建窗 / 35MB GLB 解析（实机卡顿与「过一会才冒出白泽」的根因）。
 */
export function releasePetFromIsland(): { ok: boolean; reason?: string } {
  if (!config) return { ok: false, reason: "no_config" };
  if (away) return { ok: true }; // 已经在外，幂等。
  const cursor = readCursorPoint();
  if (!cursor) return { ok: false, reason: "no_cursor" };
  // 物理 → 逻辑：拖出点必在岛附近，缩放比优先取预热窗自身的实际窗口缩放
  // （islandFrameScale），无窗时回落岛侧显示器的 scaleFactor。直接把物理
  // 光标当逻辑坐标用，DPI 缩放下宠物会错位地冒出来（与拖拽越拖越偏同根）。
  const scale = dragScaleHint();
  const cursorLogical = { x: cursor.x / scale, y: cursor.y / scale };
  const spriteTopLeft = {
    x: cursorLogical.x - PET_SPRITE.w / 2,
    y: cursorLogical.y - PET_SPRITE.h / 2,
  };
  const frame = frameForSprite(spriteTopLeft, cursorLogical);
  const reused = win != null;
  if (reused && win) {
    // 首帧必须已经落在光标下：不能等 16ms tick，否则窗口会从预热位闪一下。
    try {
      win.setFrame(frame.x, frame.y, frame.width, frame.height);
      win.showInactive();
      windowVisible = true;
    } catch {
      // 窗口正在销毁：按无窗路径重建，不让拖拽哑掉。
      destroyPetWindow("grab_reuse_failed");
    }
  }
  if (!win) ensureWindow(frame, true);
  if (!win) return { ok: false, reason: "no_window" };
  // 顺序是刻意的：先让桌面出现**同一只**已就绪的 3D 宠，再撤岛上住民。
  // 反过来（旧实现）会有一段「岛上鲲鹏 + 桌面白泽」两只同屏的断档。
  setAway(true);
  startDrag({ x: PET_WIN_W / 2, y: petSpriteOffset().y + PET_SPRITE.h / 2 });
  logEvent({
    level: readyKind === currentKind() ? "info" : "warn",
    source: "app",
    event: "pet.grabbed",
    message: "宠物从岛上拖出",
    detail: {
      reused,
      prewarmReady: readyKind === currentKind(),
      kind: currentKind(),
    },
  });
  return { ok: true };
}
