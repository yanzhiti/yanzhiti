/**
 * 灵动岛（Dynamic Island）的共享契约。
 *
 * 主进程与岛 webview 都要读这些类型 / 常量：岛的窗口尺寸、可勾选的内容项、
 * 一次推送的完整快照。放在 shared 是因为两边都要用，而 shared 里不能 import
 * electrobun。
 */

import { isNightAt, type Daylight, type SolarLocation } from "./solar";
import { WEATHER_TTL_MS, type IslandSkyCategory, type IslandWeather } from "./weather";

/** 岛上可勾选的内容（与设置页的开关一一对应；顺序即展开后的页面顺序）。 */
export const ISLAND_WIDGET_KEYS = [
  "agent",
  "permission",
  "mail",
  "hitl",
  "server",
  "downloads",
  "tasks",
  "notifications",
] as const;
export type IslandWidgetKey = (typeof ISLAND_WIDGET_KEYS)[number];
export type IslandWidgets = Record<IslandWidgetKey, boolean>;

/**
 * 岛形几何 —— 全部取自参考实现 `E:\GIT code\WINdao\xiaotang-daozai`
 * （`src/app.rs` 顶部常量 + `src/shape.rs` 的轮廓采样），不是凭印象估的。
 *
 * 参考画布是 960×270 的透明窗口（WIN_W=640 用来定位岛体、右侧 320 留给通知/阴影）；
 * 我们不照搬整块画布 —— 岛窗口始终贴合岛形包围盒，再用 `SetWindowRgn` 按同一份
 * 轮廓裁形。这样「看得见的形状」和「点得到的区域」由同一个函数生成，不可能错位。
 */
export const ISLAND_CANVAS = { width: 960, height: 270 } as const; // 参考画布（只用于对拍）
export const ISLAND_CANVAS_CORE_W = 640; // 参考里岛体定位宽度

/**
 * 尺寸按 YANZHITI DESK 的字号体系重算，不沿用参考项目的 163×30：
 * 中文最小 11px + Lucide 14px 图标，需要 32px 高才不挤。
 */
export const ISLAND_BAR = { width: 168, height: 32 } as const;
/**
 * 展开（B14 双带布局 → B17 左厢宠物）：岛高回到 240 = 32 header + 208 body。
 * B14 曾给世界层独占底部 120px 横带，B16 试过 300 高（32+148+120）——实机反馈
 * 「太长了」；B17 改为**竖向分厢**：展开体 flex 行布局，左厢 = 世界竖条
 * （132px 宽 × 208px 高，上空云月/中部草坡白泽+树+火山/底部海湾停船），
 * 右厢 = 内容区（288×208，整高放行卡片，白泽图页 4 行完整可见）。
 * 规则不变：世界厢与内容厢互不重叠，白泽/气泡/树/火山任何时刻完整可见。
 */
export const ISLAND_PANEL = { width: 420, height: 240 } as const;

/**
 * 轮廓参数（两端插值，progress 0 → 1）：
 * - 顶部外翻「肩」：flare 4 → 10，收敛高度 6 → 12（曲线 (1-t)^2.4）
 * - 底部圆角：16（= 收起高度的一半）→ 20（面板圆角）
 */
export const ISLAND_SHAPE = {
  flareMin: 4,
  flareMax: 10,
  flareHMin: 6,
  flareHMax: 12,
  radiusMin: 16,
  radiusMax: 20,
  shoulderExp: 2.4,
  panelWidth: 420,
  flareSteps: 14,
  cornerSteps: 20,
} as const;

/**
 * 动效参数（工具软件节奏：更快、不回弹、尾巴干净）。
 * 弹簧是 `{stiffness, zeta}`：ω=√k，阻尼比 ζ；ζ<1 才有回弹。
 *
 * 收敛策略：展开 / 收起都取临界阻尼（ζ=1，纯过冲 = 0），再用 `settleEps`
 * 把「最后 1~2px 的渐近尾巴」直接吸附到目标 —— 不靠堆刚度换速度，所以
 * 峰值速度与减速度仍在「软弹簧」量级，不会发脆。
 */
export const ISLAND_MOTION = {
  /** 悬停意图缓冲：指针停留 0.16s 才展开。 */
  hoverIntent: 0.16,
  /** 离开延迟：移出后 0.10s 才收起，避免边界抖动（沿边徘徊 / 光标几乎停住时用这一档）。 */
  leaveDelay: 0.1,
  /** 明确离开时的短延迟。 */
  leaveDelayFast: 0.04,
  /** 判「快速移走」的光标速度阈值，单位物理像素/秒。 */
  leaveSpeedThreshold: 160,
  /**
   * 判「明确朝岛外走」的法向速度阈值（物理像素/秒）。
   * 只要光标速度在最近一条边的外法线方向上的分量超过它，就算真离开 ——
   * 哪怕整体速度很慢（例如 100px/s 原路退出），也不该再等 0.1s；
   * 反过来说，沿边滑行 / 停在边界外微抖（法向分量≈0）仍保留长延迟。
   */
  leaveEscapeSpeed: 24,
  /** 展开途中（进度低于此值）指针离开 = 真中断：立即收回，不再继续长到全尺寸。 */
  interruptProgress: 0.92,
  /** 等待展开时的轻微胀大（宽 ×1.04、厚 ×1.06）。 */
  swellW: 1.04,
  swellH: 1.06,
  swell: { stiffness: 380, zeta: 0.9 },
  openW: { stiffness: 660, zeta: 1.0 },
  openH: { stiffness: 660, zeta: 1.0 },
  close: { stiffness: 660, zeta: 1.0 },
  /**
   * 剩余位移吸附阈值（逻辑像素）：与目标距离进入该范围即落位。
   * 展开时宽度要走 168→420（252px），尾巴比高度长，阈值略大一点；
   * 2.5px 的落位发生在速度已降到 ~80px/s 时，观感是「停住」。
   */
  settleEps: { open: 2.5, close: 2.0 },
  /** 内容显现：展开 smoothstep(0.55, 0.98)，收起 smoothstep(0.60, 0.95)。 */
  revealOpen: { from: 0.55, to: 0.98 },
  revealClose: { from: 0.6, to: 0.95 },
} as const;

/** 弹簧状态（主进程逐帧积分；webview 只读结果）。 */
export type IslandSpringConfig = { stiffness: number; zeta: number };

export type IslandShapeParams = {
  flare: number;
  flareH: number;
  radius: number;
};

export function clamp01(v: number): number {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

export function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

/** smoothstep：参考实现里的 smoothstep(from, to, x)。 */
export function smoothstep(from: number, to: number, x: number): number {
  if (to <= from) return x >= to ? 1 : 0;
  const t = clamp01((x - from) / (to - from));
  return t * t * (3 - 2 * t);
}

/** 当前 body 尺寸 + 展开进度对应的轮廓参数（与绘制端同一套插值）。 */
export function islandShapeParams(bodyWidth: number, progress: number): IslandShapeParams {
  const p = clamp01(progress);
  const k = Math.min(1.1, Math.max(0.3, bodyWidth / ISLAND_SHAPE.panelWidth));
  return {
    flare: lerp(ISLAND_SHAPE.flareMin, ISLAND_SHAPE.flareMax, p),
    flareH: lerp(ISLAND_SHAPE.flareHMin, ISLAND_SHAPE.flareHMax, p),
    radius: lerp(ISLAND_SHAPE.radiusMin, ISLAND_SHAPE.radiusMax * Math.min(1, k), p),
  };
}

/**
 * 轮廓采样行 `[y, 左 x, 右 x]`（贴顶坐标系，body 左上角 = 0,0）。
 * 直接翻译 `shape.rs::sections`，行数/曲线指数一致。
 */
function outlineRows(
  bodyWidth: number,
  bodyHeight: number,
  params: IslandShapeParams,
): Array<[number, number, number]> {
  const x0 = 0;
  const x1 = bodyWidth;
  const y1 = bodyHeight;
  const r = Math.max(0, Math.min(params.radius, bodyHeight * 0.5, bodyWidth * 0.5));
  const fh = Math.max(0.5, Math.min(params.flareH, bodyHeight * 0.5));
  const rows: Array<[number, number, number]> = [];
  for (let i = 0; i <= ISLAND_SHAPE.flareSteps; i += 1) {
    const t = i / ISLAND_SHAPE.flareSteps;
    const wing = params.flare * Math.pow(1 - t, ISLAND_SHAPE.shoulderExp);
    rows.push([fh * t, x0 - wing, x1 + wing]);
  }
  if (y1 - r > fh) rows.push([y1 - r, x0, x1]);
  for (let i = 1; i <= ISLAND_SHAPE.cornerSteps; i += 1) {
    const a = (i / ISLAND_SHAPE.cornerSteps) * (Math.PI / 2);
    rows.push([y1 - r + r * Math.sin(a), x0 + r - r * Math.cos(a), x1 - r + r * Math.cos(a)]);
  }
  return rows;
}

/**
 * 窗口局部坐标下的闭合轮廓（顺时针：右侧自上而下，再左侧自下而上）。
 *
 * `dock` 与参考实现的 `EdgeMap` 一致：左右停靠时轮廓沿屏幕边缘展开，
 * 窗口尺寸随之变成「厚度 × 长边+肩宽」。
 */
export function islandOutline(
  dock: IslandDock,
  bodyWidth: number,
  bodyHeight: number,
  progress: number,
): Array<{ x: number; y: number }> {
  const params = islandShapeParams(bodyWidth, progress);
  const flare = params.flare;
  const rows = outlineRows(bodyWidth, bodyHeight, params);
  const map = (x: number, y: number): { x: number; y: number } => {
    switch (dock) {
      case "left":
        // screen = (edge + y, top + x)：局部 x 取深度 y，局部 y 取长边 x（加肩宽偏移）
        return { x: y, y: x + flare };
      case "right":
        // screen = (edge - y, top + x)：局部 x 从厚度端反向
        return { x: bodyHeight - y, y: x + flare };
      default:
        // 窗口局部原点 = 轮廓包围盒左上角，而 sections 以 body 左上角为 0 —— 补上肩宽。
        return { x: x + flare, y };
    }
  };
  const pts = rows
    .map(([y, , right]) => map(right, y))
    .concat(
      rows
        .slice()
        .reverse()
        .map(([y, left]) => map(left, y)),
    );
  return pts;
}

/** 给定 body 尺寸 / 停靠边，窗口（= 轮廓包围盒）应有多大。 */
export function islandWindowSize(
  dock: IslandDock,
  bodyWidth: number,
  bodyHeight: number,
  progress: number,
): { width: number; height: number } {
  const { flare } = islandShapeParams(bodyWidth, progress);
  if (dock === "left" || dock === "right") {
    return { width: bodyHeight, height: bodyWidth + flare * 2 };
  }
  return { width: bodyWidth + flare * 2, height: bodyHeight };
}

/** 逐帧下发的布局（岛据此摆放内容，不重复算弹簧）。 */
export type IslandLayout = {
  /** body（不含肩宽）尺寸，逻辑像素。 */
  bodyWidth: number;
  bodyHeight: number;
  /** 0 = 收起，1 = 完全展开。 */
  progress: number;
  open: boolean;
  dock: IslandDock;
  /** 内容显现度（已过 smoothstep）。 */
  reveal: number;
};

/** 停靠边：默认顶部居中；左右两侧是竖条。 */
export type IslandDock = "top" | "left" | "right";
export const ISLAND_DOCKS: IslandDock[] = ["top", "left", "right"];

/**
 * B15 拖拽：岛中心拖近屏幕工作区哪条边，就停靠到哪条边（像素阈值）。
 * 左右优先于顶部 —— 顶部停靠的岛中心永远离顶边只有十几 px，若顶优先，
 * 左右停靠永远进不去。36px：小于岛半宽（收起 ~26px 也不会误触发回顶），
 * 大于一次轻微手抖的位移。
 */
export const ISLAND_DOCK_SNAP_PX = 36;

/**
 * B15 拖拽：把「窗口中心应该在哪」换算成沿停靠轴的百分比偏移（-50~50）。
 * 与 computeFrame 的正变换严格互逆：top 时 offset 相对 wa.width，左右时相对
 * wa.height —— 拖拽期间窗口中心始终钉在光标抓取点下。
 */
export function dragOffsetPct(
  dock: IslandDock,
  center: { x: number; y: number },
  workArea: { x: number; y: number; width: number; height: number },
): number {
  const axis =
    dock === "top"
      ? { size: workArea.width, pos: center.x, origin: workArea.x }
      : { size: workArea.height, pos: center.y, origin: workArea.y };
  const pct = ((axis.pos - axis.origin - axis.size / 2) / axis.size) * 100;
  return Math.min(Math.max(pct, -50), 50);
}

/**
 * B15 拖拽：按岛中心点选停靠边。左右先判（阈值语义见 ISLAND_DOCK_SNAP_PX），
 * 都不命中才回顶部 —— top 停靠本身贴顶，中心恒在阈值内。
 */
export function dragDockPick(
  center: { x: number; y: number },
  workArea: { x: number; y: number; width: number; height: number },
  edge = ISLAND_DOCK_SNAP_PX,
): IslandDock {
  if (center.x <= workArea.x + edge) return "left";
  if (center.x >= workArea.x + workArea.width - edge) return "right";
  return "top";
}

// ---------------------------------------------------------------------------
// 岛贴边锚定（island-anchor-spec.md）。
//
// 平台语义差异：ElectroBun 的 workArea 在 Windows = 显示器 - 任务栏（任务栏
// 多在底部，顶边即屏幕顶边），在 macOS = NSWindow visibleFrame 语义 —— 顶部
// 挖掉菜单栏、底部挖掉 Dock。原实现「顶部停靠贴 workArea 顶边」在 mac 上把
// 岛悬在菜单栏下方（实测外接屏 y=30），表现为「灵动岛没有贴住屏幕边缘」。
//
// 全部几何使用框架逻辑坐标（DIP，左上原点）：菜单栏 / Dock / 刘海高度随系统
// 缩放与机型变化时，锚定 display.bounds 即天然吸收，禁止应用层按 scaleFactor
// 手动换算像素（框架 setFrame 与 Display 数据同处一个逻辑坐标系，换算反而
// 引入双倍缩放）。
// ---------------------------------------------------------------------------

/** 框架逻辑坐标下的矩形（与 ElectroBun Display.bounds / workArea 同构）。 */
export type IslandRectLike = { x: number; y: number; width: number; height: number };

/** 锚定取数：DisplayLike + 可选 bounds（框架兜底 / 异常环境可能没有）。 */
export type IslandDisplayGeometry = {
  bounds?: IslandRectLike | null;
  workArea: IslandRectLike;
};

/**
 * 岛贴边用的锚定矩形（规范 §A1）：
 * - darwin + top：垂直贴 display.bounds 顶边（盖入菜单栏区域，参照真刘海），
 *   水平仍取 workArea（避开可能在左右侧的 macOS Dock）；垂直范围覆盖整屏
 *   （钳制基准），高度取 bounds 高。
 * - 其余（darwin 左右 / 非 darwin 全部）：workArea，历史行为不变。
 * - bounds 缺失 / 宽高非正：一律回退 workArea（§A1.3），绝不把岛扔出屏幕。
 */
export function islandAnchorRect(
  platform: string,
  dock: IslandDock,
  display: IslandDisplayGeometry,
): IslandRectLike {
  const wa = display.workArea;
  const b = display.bounds;
  if (platform === "darwin" && dock === "top" && b && b.width > 0 && b.height > 0) {
    return { x: wa.x, y: b.y, width: wa.width, height: b.height };
  }
  return wa;
}

/**
 * 锚定矩形内的落位正变换（未钳制）：offset 百分比沿停靠轴相对锚定矩形尺寸
 * 换算（§A2.1）。macOS 顶部停靠锚定宽 = workArea 宽，历史持久化的 pct 值
 * 无需迁移；与 dragOffsetPct 的逆变换严格互逆。
 */
export function islandFrameUnclamped(
  size: { width: number; height: number },
  anchor: IslandRectLike,
  dock: IslandDock,
  pct: number,
): { x: number; y: number; width: number; height: number } {
  const offset = Math.round((pct / 100) * (dock === "top" ? anchor.width : anchor.height));
  if (dock === "left") {
    return {
      x: anchor.x,
      y: anchor.y + (anchor.height - size.height) / 2 + offset,
      width: size.width,
      height: size.height,
    };
  }
  if (dock === "right") {
    return {
      x: anchor.x + anchor.width - size.width,
      y: anchor.y + (anchor.height - size.height) / 2 + offset,
      width: size.width,
      height: size.height,
    };
  }
  return {
    x: anchor.x + (anchor.width - size.width) / 2 + offset,
    y: anchor.y,
    width: size.width,
    height: size.height,
  };
}

/**
 * 落位 + 钳制（§A2.2）：岛不得被推出锚定矩形。上界再 max 一次防翻转 ——
 * 岛比锚定区还大时（极小屏 / 高缩放）「上界」会小于下界，Math.min 反而把
 * 岛推到锚定区外。
 */
export function islandPlacement(
  size: { width: number; height: number },
  platform: string,
  dock: IslandDock,
  pct: number,
  display: IslandDisplayGeometry,
): { x: number; y: number; width: number; height: number } {
  const anchor = islandAnchorRect(platform, dock, display);
  const frame = islandFrameUnclamped(size, anchor, dock, pct);
  const maxX = Math.max(anchor.x, anchor.x + anchor.width - size.width);
  const maxY = Math.max(anchor.y, anchor.y + anchor.height - size.height);
  return {
    x: Math.round(Math.min(Math.max(anchor.x, frame.x), maxX)),
    y: Math.round(Math.min(Math.max(anchor.y, frame.y), maxY)),
    width: size.width,
    height: size.height,
  };
}

// ---------------------------------------------------------------------------
// 挂载文件「拖出销毁」：出岛武装判定。
// 长按挂载行 → 文件片 ghost 跟随光标 → 拖出岛窗矩形外松手 = 销毁，岛内松手
// = 取消归位。判定在主进程逐帧做（webview 出岛后收不到指针事件），cursor 与
// rect 都是物理像素（GetCursorPos / GetWindowRect 直出），shared 层只出纯函数。
// ---------------------------------------------------------------------------

/** 默认缓冲：越过岛窗矩形这么多个物理像素才算「拖出」，贴合边缘不算。 */
export const MOUNT_DRAG_ARM_CUSHION = 4;

/** 窗口矩形（物理像素；主进程 GetWindowRect 直出，读不到时传 null）。 */
export type IslandRectPhys = { left: number; top: number; right: number; bottom: number };

/**
 * 光标是否已拖出岛窗（armed = 松手即销毁）。rect 为 null（读不到岛窗）
 * 按「已出岛」处理 —— 岛窗异常时销毁仍可用，而不是永远无法武装。
 */
export function isMountDragArmed(
  cursor: { x: number; y: number },
  rect: IslandRectPhys | null,
  cushion = MOUNT_DRAG_ARM_CUSHION,
): boolean {
  if (!rect) return true;
  return (
    cursor.x < rect.left - cushion ||
    cursor.y < rect.top - cushion ||
    cursor.x > rect.right + cushion ||
    cursor.y > rect.bottom + cushion
  );
}

/** 拖拽覆盖窗的渲染阶段：跟随中 / 已出岛（红 + 销毁提示）/ 松手爆炸。 */
export type MountDragPhase = "drag" | "armed" | "explode";

/** 主进程 → 覆盖窗 webview 的 phase 推送（mountDragPhase / mountDragSync 共用）。 */
export type MountDragPhasePayload = {
  phase: MountDragPhase;
  name: string;
  size: number;
  /** 主进程本地化好的提示文案（armed 态显示，如「松手销毁」）。 */
  hint: string;
};

/**
 * B15 拖拽：按点就近选显示器（跨屏拖动的落屏依据）。包含优先；都不包含时
 * 取工作区中心距该点最近的屏 —— 岛被拖出屏幕边界外的一瞬也要有确定归属。
 * 结构化类型：不 import electrobun 的 Display（shared 层保持零依赖），
 * 主进程的 Display 结构天然兼容。
 */
export type DisplayLike = {
  id: string | number;
  isPrimary?: boolean;
  workArea: { x: number; y: number; width: number; height: number };
};

export function displayForPoint(
  point: { x: number; y: number },
  displays: DisplayLike[],
): DisplayLike | null {
  if (displays.length === 0) return null;
  const hit = displays.find(
    (d) =>
      point.x >= d.workArea.x &&
      point.x < d.workArea.x + d.workArea.width &&
      point.y >= d.workArea.y &&
      point.y < d.workArea.y + d.workArea.height,
  );
  if (hit) return hit;
  let best = displays[0]!;
  let bestDist = Infinity;
  for (const d of displays) {
    const cx = d.workArea.x + d.workArea.width / 2;
    const cy = d.workArea.y + d.workArea.height / 2;
    const dist = Math.hypot(point.x - cx, point.y - cy);
    if (dist < bestDist) {
      bestDist = dist;
      best = d;
    }
  }
  return best;
}

/** 岛上展示的 Agent 运行态。 */
export type IslandAgentInfo = {
  running: boolean;
  conversationId: number | null;
  title: string;
  /** 本轮开始时间（ms），用于展示已运行时长。 */
  since: number | null;
};

/**
 * 挂起的工具授权请求。
 *
 * 岛上给三个动作：允许一次（reply="once"）、本会话总是（reply="session"）与
 * 拒绝（reply="deny"）；workspace 级授权留给主窗口，避免岛变成高密度表单。
 *
 * count = 全部挂起授权的总数（跨会话）：岛一次只展示最早的一条，多请求并行时
 * 靠它告诉用户"还有没看见的"；「去处理」跳主窗会话，由聚焦授权弹窗逐条处理。
 */
export type IslandPermissionInfo = {
  id: string;
  conversationId: number;
  /** 权限名（external_directory / bash / edit / …），前端据此调整按钮优先级。 */
  permission: string;
  /** 工具名（bash / write_file / …）。 */
  tool: string;
  /** 人类可读的动作摘要（命令文本 / 文件路径）。 */
  title: string;
  /** 全部挂起授权的总数（含本条），恒 >= 1。 */
  count: number;
  createdAt: number;
  expiresAt: number;
};

/** 本地推理服务灯。 */
export type IslandServerInfo = {
  status: "stopped" | "starting" | "downloading" | "running" | "error";
  modelLabel: string | null;
  port: number | null;
};

/** 下载任务（只保留岛需要展示的字段）。 */
export type IslandDownloadInfo = {
  id: string;
  repo: string;
  fileName: string;
  status: "queued" | "downloading" | "paused" | "failed";
  percent: number | null;
  received: number;
  total: number | null;
  speed: number;
};

/** 最近一次回合结束提示（岛收起时也会短暂显示）。 */
export type IslandTurnCompleted = {
  conversationId: number;
  title: string;
  at: number;
} | null;

/**
 * 岛拖入文件的结果。岛上拿不到本地路径，所以「拖入」只承诺把用户带到主窗的
 * 导入面板，不承诺入库：`no_kb` = 还没有知识库（主窗落到新建态），
 * `no_window` = 主窗唤不出来，`error` = 其它异常。
 */
export type IslandKbImportReason = "no_kb" | "no_window" | "error";

/** 灵动岛文件挂载项的精简信息（岛上展示 + 会话药丸组件共用）。 */
export type IslandMountInfo = {
  mountId: string;
  name: string;
  size: number;
  type: string;
  originalPath: string;
  mountedAt: number;
  /** Agent 读取用的虚拟路径：/mounts/<mountId>/<filename> */
  virtualPath: string;
};

/** 通知中心在岛上展示的精简条目。 */
export type IslandNotificationInfo = {
  id: string;
  kind: "run_finished" | "permission" | "automation" | "error" | "info" | "update";
  title: string;
  body: string | null;
  conversationId: number | null;
  read: boolean;
  createdAt: number;
};

/**
 * 失败聚合：只收「能点进去处理」的三类系统错误（推理服务 / 下载 / 网关）。
 * 岛不解析日志文本 —— 那会变成噪音，且分不清哪条值得点。
 */
export type IslandIssueKind = "server" | "download" | "gateway";

export type IslandIssue = {
  /** 去重键（同类只留一条）。 */
  id: string;
  kind: IslandIssueKind;
  /** 补充信息：下载失败的文件名这类。 */
  detail: string | null;
  at: number;
  /** 深链目标，取值必须是 `navigate` 能识别的 path。 */
  app: string;
};

/** 上下文建议：本地模型已配置但服务没起，收起态也要能直接点「启动」。 */
export type IslandSuggestion = "start_server" | null;

/**
 * 邮件在岛上展示的精简条目（最近几封，未读置顶）。
 * `from` 原样取库里的发件人字符串（可能是 "Name <addr>"），由 CSS 截断。
 */
export type IslandMailInfo = {
  id: number;
  accountId: number;
  from: string;
  subject: string;
  date: number;
  read: boolean;
};

/**
 * HITL 待审核项在岛上的精简条目。
 * 只给「批准 / 拒绝」两个动作，纠错（correct）留在主窗 HITL 页 —— 岛不输入文本。
 */
export type IslandHitlInfo = {
  itemId: string;
  kind:
    | "pr_merge"
    | "sensitive_command"
    | "agent_type_register"
    | "org_asset_submit"
    | "destructive_delete";
  risk: "high" | "medium" | "low";
  conversationId: number | null;
  /** 超时时间戳（ms）；已过期为 null/过去值时 UI 标红提示。 */
  timeout: number | null;
  createdAt: number;
};

/**
 * 长任务：备份/恢复、分批翻译、技能安装。
 *
 * 这三类的共同点是「用户会等几分钟，且离开页面后没有任何其它提示」。
 * `percent: null` 表示数据源本身没有百分比（技能安装只有阶段），
 * UI 必须显示不确定进度条而不是编一个数字。
 */
export type IslandTaskKind = "backup" | "restore" | "download" | "translate" | "skill";

export type IslandTaskInfo = {
  /** 去重键：backup:<taskId> / translate:<batchId> / skill:<ref>。 */
  id: string;
  kind: IslandTaskKind;
  /** 具体对象（备份文件名 / 技能 ref）；没有就为 null，由 UI 用 kind 的文案兜底。 */
  subject: string | null;
  /** 阶段说明或已处理量（如 "3/12 段"），原样来自事件源。 */
  detail: string | null;
  percent: number | null;
  status: "running" | "done" | "failed";
  /** 只有运行中的任务才可能可取消。 */
  cancelable: boolean;
  /** 深链目标，取值必须是 `navigate` 能识别的 path。 */
  app: string;
  error: string | null;
  updatedAt: number;
};

/** 岛的一次完整状态快照：创建 / 设置变化 / 数据变化都推这一份。 */
export type IslandSnapshot = {
  enabled: boolean;
  /**
   * UI_LANG 设置原值（system / zh / en）。**由岛在自己的 webview 里解析**：
   * 主进程（Bun）没有 navigator.language，跟随系统时算出来的语言会和主 UI 不一致。
   */
  langSetting: string;
  widgets: IslandWidgets;
  agent: IslandAgentInfo;
  /** 所有正在运行的会话（多实例时岛上展示列表）；agent 字段保留最活跃的一个向后兼容。 */
  agents: IslandAgentInfo[];
  permission: IslandPermissionInfo | null;
  server: IslandServerInfo;
  downloads: IslandDownloadInfo[];
  tasks: IslandTaskInfo[];
  turnCompleted: IslandTurnCompleted;
  notifications: IslandNotificationInfo[];
  unreadNotifications: number;
  /** 最近邮件（含未读），配合 unreadMail 一起展示。 */
  mails: IslandMailInfo[];
  unreadMail: number;
  /** HITL 待审核项。 */
  hitl: IslandHitlInfo[];
  issues: IslandIssue[];
  suggestion: IslandSuggestion;
  /** 知识库文档总数（树开花 = 每 10 篇一朵）；查询失败为 null，UI 按 0 处理。 */
  kbDocCount: number | null;
  /** 最近一次推理服务器空闲自动卸载（PERF-01）的时间戳；萤火虫按它在 TTL 内显示。 */
  idleUnloadAt: number | null;
  /** 岛宠一体 B6：白泽是否被拖出家门（true = 岛上画空窝）。 */
  petAway: boolean;
  /**
   * B19 灵宠选择：岛上住民种类（ISLAND_PET_KIND 原值，webview 里 normalize；
   * 主进程不引入 shared/pet 的语义依赖）。缺省 / 认不出 = 白泽。
   */
  petKind: string;
  /**
   * 岛昼夜用的本机位置（东经/北纬，度）。null = 拿不到坐标，岛 webview 回退
   * 固定 6:00–18:00。位置只在主进程内存里，不落盘、不联网；见 bun/island-location.ts。
   * 当天日出/日落由岛 webview 自己用 `solarDaylight()` 现算 —— 主进程与 webview
   * 的本地时区未必一致，且跨零点必须自动换日。
   */
  solarLocation: SolarLocation | null;
  /**
   * 真实天气（wttr.in，见 bun/island-weather.ts）。null = 未拉到 / 已过期 /
   * 用户关闭 ISLAND_WEATHER —— 世界层只画昼夜天色，不画天象（无事件不渲染）。
   */
  weather: IslandWeather | null;
  /**
   * 皮影戏（B7 §1.B）：宠物正在表演的真实工作。来自 Agent 工具事件的运行时
   * 订阅（island-state），回合结束 / 工具结束即清空 —— 无事件不演。
   */
  activity: IslandActivity | null;
  /** 白泽图图鉴（B7 §1.C）：真实成果统计，只随真实成果变化，不做虚荣数值。 */
  growth: IslandGrowth;
  /** 文件挂载列表（灵动岛拖入的文件，Agent 可通过 /mounts/ 读取）。 */
  mounts: IslandMountInfo[];
  updatedAt: number;
};

/** 皮影戏的表演类别（分镜脚本 = 工具调用事件流）。 */
export type IslandActivityCategory = "edit" | "browse" | "search" | "task" | "download";

export type IslandActivity = {
  category: IslandActivityCategory;
  /** 触发表演的工具名（原样展示，不做翻译）。 */
  toolName: string;
  startedAt: number;
};

/** 白泽图图鉴的真实成果统计（全部来自既有落库数据 / 真实事件旗标）。 */
export type IslandGrowth = {
  /** 知识库文档总数（精卫·衔石页）。查询失败为 null，按 0 处理。 */
  kbDocs: number | null;
  /** 成功完成的回合数（鲲鹏·九万里页；usage_turns 表 success=1 计数）。 */
  successTurns: number | null;
  /** 推理服务器点火过至少一次（毕方·火页；真实运行事件置位，持久化）。 */
  serverIgnited: boolean;
};

/**
 * 工具名 → 表演类别（皮影戏分镜）。
 *
 * 按工具名的词根做保守匹配：认不出的工具返回 null —— 宠物保持「专注」表情、
 * 不拿出道具（没有事件就不演，绝不发明动作）。
 */
export function categorizeTool(toolName: string): IslandActivityCategory | null {
  const n = toolName.toLowerCase();
  if (/(edit|write|patch|replace|insert|notebook)/.test(n)) return "edit";
  if (/(browser|navigate|web_|screenshot)/.test(n)) return "browse";
  if (/(search|grep|glob|retrieve|read|kb_)/.test(n)) return "search";
  if (/(^task$|subagent|spawn)/.test(n)) return "task";
  if (/(download|fetch|wget|curl|install)/.test(n)) return "download";
  return null;
}

/** 图鉴页 id（一兽/一景一页，对应神话考据见设计稿 §1.5）。 */
export type IslandAlbumPageId = "baize" | "jingwei" | "kunpeng" | "bifang";

export type IslandAlbumPage = {
  id: IslandAlbumPageId;
  unlocked: boolean;
};

/** 白泽图：固定页序，解锁条件全部来自 IslandGrowth 的真实统计。 */
export function deriveAlbum(growth: IslandGrowth): IslandAlbumPage[] {
  return [
    // 本尊页永远解锁：白泽是助手本尊的神话化身，有助手就有它。
    { id: "baize", unlocked: true },
    { id: "jingwei", unlocked: (growth.kbDocs ?? 0) >= 1 },
    { id: "kunpeng", unlocked: (growth.successTurns ?? 0) >= ISLAND_WORLD.albumSuccessTurns },
    { id: "bifang", unlocked: growth.serverIgnited },
  ];
}

/** 设置页展示用的显示器信息（逻辑像素，与 Screen API 一致）。 */
export type IslandDisplayInfo = {
  id: number;
  label: string;
  width: number;
  height: number;
  scaleFactor: number;
  isPrimary: boolean;
};

export const DEFAULT_ISLAND_WIDGETS: IslandWidgets = {
  agent: true,
  permission: true,
  mail: true,
  hitl: true,
  server: true,
  downloads: true,
  tasks: true,
  notifications: true,
};

// ---------------------------------------------------------------------------
// 岛民世界（B5，docs/dynamic-island-pet-design.md §1.A）
//
// 系统状态 = 岛上自然物。这里只做**纯推导**：快照进、世界状态出，渲染层
// （mainview/island/island-world.tsx）据此绘制。铁律：**无事件不渲染**——
// 没有对应的真实事件时元素一律为 null/false，绝不假装进度。
// ---------------------------------------------------------------------------

/** 岛民世界的可调参数（渲染层与推导共用，不散落魔法数）。 */
export const ISLAND_WORLD = {
  /** 每 N 篇知识库文档开一朵花。 */
  docsPerFlower: 10,
  /** 花朵上限：再多的文档也不加花（树只有这么大）。 */
  maxFlowers: 6,
  /** 空闲卸载后萤火虫保留的时长（宠物睡一觉的时间）。 */
  firefliesTtlMs: 5 * 60_000,
  /** 鲲鹏·九万里页的解锁线：成功完成的回合数。 */
  albumSuccessTurns: 10,
  /**
   * B33 草坡溜达：住民相对家（身体中心 x=64）的水平位移范围（viewBox px）。
   * 左端 -14：再往左草坡面已低于站线（脚会悬在海面上方）；右端 +18：
   * 精灵右缘 90+18=108，不撞树干（104 以内）与火山（114 起）。
   */
  wanderMinDx: -14,
  wanderMaxDx: 18,
  /** 溜达步速（px/s）：慢悠悠散步，不是跑——跑起来就抓不住了。 */
  wanderSpeedPxS: 8,
  /** 两次迈步之间的驻足时长（ms，随机取区间内）：走走停停才像遛弯。 */
  wanderPauseMinMs: 1400,
  wanderPauseMaxMs: 3800,
  /** 相邻两个散步目标的最小间隔（px）：小于它像原地小碎步卡带。 */
  wanderMinLegPx: 10,
} as const;

/**
 * B33 草坡溜达：挑下一个散步目标（相对家的水平偏移，viewBox px）。
 * 目标恒在 [wanderMinDx, wanderMaxDx] 内；与当前位置不足 wanderMinLegPx 时
 * 直接折返到较远的对侧端点——保证来回溜达而不是原地打转。
 */
export function pickIslandWanderTarget(cur: number, roll: number = Math.random()): number {
  const { wanderMinDx: lo, wanderMaxDx: hi, wanderMinLegPx } = ISLAND_WORLD;
  const mid = (lo + hi) / 2;
  let target = lo + Math.min(Math.max(roll, 0), 1) * (hi - lo);
  if (Math.abs(target - cur) < wanderMinLegPx) {
    target = cur > mid ? lo : hi;
  }
  return target;
}

/** 一段路要走多久（ms）：距离 / 步速。原地（距离 0）为 0。 */
export function islandWanderLegMs(from: number, to: number): number {
  return Math.round((Math.abs(to - from) / ISLAND_WORLD.wanderSpeedPxS) * 1000);
}

/**
 * 夜间层（B11 烛龙）不再是一个「作息窗口」：岛画的是**自然天色**，判定在
 * shared/solar.ts（真实日出/日落，拿不到位置时回退固定 6:00–18:00）。
 *
 * 桌宠窗夜景 / TTS 深夜静音 / 拖岛台词静音仍用 pet.ts 的 22–08 窗口 ——
 * 那是「声音会不会吵到人」，与「外面天黑没黑」不是一回事。两处刻意解耦，
 * 不要把 isPetQuietHour 再接回来。
 */

/** 白泽的表情 = 状态机出口：不发明情绪，每个表情对应一种真实状态。 */
export type IslandWorldPet = "calm" | "focus" | "happy" | "surprised" | "sleep";

export type IslandWorldState = {
  /**
   * 白泽的表情；null = 宠物离家（拖出岛了），岛上画空窝。
   * 离家是真实状态（不是情绪），所以放 null 而不是造一个「伤心」表情。
   */
  pet: IslandWorldPet | null;
  /** 帆船：null = 没有任务事件，不渲染船。 */
  boat: null | { sail: "blue" | "green" | "red" };
  /** 云雨 + 水库：null = 没有下载任务。percent 为 null 时 UI 画不确定雨量。 */
  rain: null | { percent: number | null };
  /** 火山：off = 熄灭（锥体仍在，烟/火不渲染）。 */
  volcano: "off" | "smoke" | "fire";
  /** 树上的花（0 = 光树）。 */
  flowers: number;
  /** 纸飞机信使（待授权）。 */
  plane: null | { conversationId: number | null };
  /** 萤火虫（空闲卸载后，宠物睡着）。 */
  fireflies: boolean;
  /** 皮影戏：宠物正在表演的真实工作（null = 没有事件，不拿道具）。 */
  activity: IslandActivity | null;
  /** 夜间层（B11 烛龙）：真实日出前 / 日落后（见 shared/solar.ts）。 */
  night: boolean;
  /**
   * 天空层：昼夜（day = !night）+ 真实天象分类。condition 为 null 表示
   * 没有可用的天气数据 —— 只画昼夜天色底，不画云雨雪雾（无事件不渲染）。
   */
  sky: { day: boolean; condition: IslandSkyCategory | null };
};

/** deriveIslandWorld 的输入：IslandSnapshot 里与世界相关的字段子集（便于单测）。 */
export type IslandWorldInput = {
  agent: { running: boolean };
  turnCompleted: { at: number } | null;
  permission: { conversationId: number | null } | null;
  server: { status: IslandServerInfo["status"] };
  downloads: Array<Pick<IslandDownloadInfo, "status" | "percent">>;
  tasks: Array<Pick<IslandTaskInfo, "status">>;
  issues: unknown[];
  kbDocCount: number | null;
  idleUnloadAt: number | null;
  /** 白泽是否离家（拖出岛）。缺省 = 在家。 */
  petAway?: boolean;
  /** 皮影戏：当前正在表演的真实工作。缺省 = 无（不表演）。 */
  activity?: IslandActivity | null;
  /**
   * 当地当天的日出/日落（岛 webview 按 solarLocation 现算）。
   * null / 缺省 = 无位置信息，回退固定 6:00–18:00。
   */
  daylight?: Daylight | null;
  /** 真实天气快照。null / 缺省 / 过期 = 只画昼夜天色，不画天象。 */
  weather?: IslandWeather | null;
};

/**
 * 快照 → 岛民世界状态。
 *
 * 优先级（后算不覆盖先算）：
 * - 表情：惊讶（有失败）> 开心（回合完成）> 专注（运行中）> 睡（萤火虫/夜间）
 *   > 平静——夜里没活儿就打盹值守（烛龙「瞑为夜」），有活儿照常睁眼；
 * - 船帆：蓝（运行中）> 绿（回合完成）> 红（有失败）；三者皆无 → 不渲染船。
 */
export function deriveIslandWorld(
  input: IslandWorldInput,
  now: number = Date.now(),
): IslandWorldState {
  const failed =
    input.issues.length > 0 ||
    input.tasks.some((t) => t.status === "failed") ||
    input.downloads.some((d) => d.status === "failed");
  const fireflies =
    input.idleUnloadAt != null &&
    now - input.idleUnloadAt < ISLAND_WORLD.firefliesTtlMs &&
    !input.agent.running &&
    input.server.status === "stopped";

  // B11 烛龙夜间层：自然天色（非业务状态），由真实日出/日落推导；运行中不兜底睡
  // ——白泽夜里也要值守（瞑为夜，但有活儿就得睁眼）。daylight 缺省走 6–18 兜底。
  const night = isNightAt(now, input.daylight ?? null);

  // 天空层：昼夜跟随 solar（与 night 同源，绝不跟应用主题走）；天象分类只在
  // 天气数据新鲜时给出（过期 = 没有数据 = 不画天象，退回纯昼夜天色）。
  const weather =
    input.weather != null &&
    Number.isFinite(input.weather.fetchedAt) &&
    now - input.weather.fetchedAt <= WEATHER_TTL_MS
      ? input.weather
      : null;
  const sky = {
    day: !night,
    // 分类由取数适配层算好随快照下发（shared/weather.ts）；这里只判新鲜度。
    condition: weather ? weather.category : null,
  };

  const pet: IslandWorldPet | null = input.petAway
    ? null
    : failed
      ? "surprised"
      : input.turnCompleted != null && !input.agent.running
        ? "happy"
        : input.agent.running
          ? "focus"
          : fireflies
            ? "sleep"
            : night
              ? "sleep"
              : "calm";

  const boat: IslandWorldState["boat"] = input.agent.running
    ? { sail: "blue" }
    : input.turnCompleted != null
      ? { sail: "green" }
      : failed
        ? { sail: "red" }
        : null;

  const downloading = input.downloads.filter((d) => d.status === "downloading");
  const rain: IslandWorldState["rain"] =
    downloading.length > 0
      ? { percent: downloading.find((d) => d.percent != null)?.percent ?? null }
      : null;

  const volcano: IslandWorldState["volcano"] =
    input.server.status === "error" ? "fire" : input.server.status === "stopped" ? "off" : "smoke";

  const flowers =
    input.kbDocCount != null && input.kbDocCount > 0
      ? Math.min(ISLAND_WORLD.maxFlowers, Math.floor(input.kbDocCount / ISLAND_WORLD.docsPerFlower))
      : 0;

  const plane: IslandWorldState["plane"] = input.permission
    ? { conversationId: input.permission.conversationId }
    : null;

  return {
    pet,
    boat,
    rain,
    volcano,
    flowers,
    plane,
    fireflies,
    night,
    sky,
    // 皮影戏：只在 Agent 真的在跑时表演（事件本身就来自运行中的回合；这里
    // 再兜一层底：回合结束后 activity 清空前的间隙不演戏）。
    activity: input.agent.running ? (input.activity ?? null) : null,
  };
}
