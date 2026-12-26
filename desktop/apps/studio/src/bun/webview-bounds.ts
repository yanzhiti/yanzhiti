/**
 * WebView2 内容层（webview bounds）与窗口几何的同步判定。
 *
 * **根因**（2026-10-14 实测定位）：ElectroBun 只在自己的 `setWindowFrame` 路径里
 * 更新 WebView2 内容尺寸；任何"绕过 setFrame"的窗口尺寸变化（用户拖边框、Aero Snap、
 * 外部 SetWindowPos、任务栏变化等）都不会让内容层跟随 —— 内容子窗口保持旧尺寸，
 * 超出客户区的部分被窗口裁掉。页面视口（innerHeight）随之大于可见区域，
 * 底部锚定的输入区（composer-dock）、系统监控卡（fixed bottom-3）被推出屏幕外，
 * 用户看到的就是"输出框显示不全"。
 *
 * **修复**：主进程看门狗轮询真实窗口帧，几何一旦变化就重发一次
 * `setFrame(当前帧)` —— 实测即便帧与当前完全相同，ElectroBun 也会重算内容尺寸，
 * 内容层随即对齐（纯函数部分在这里，可单测；轮询在 window-controls.ts）。
 */

export type Frame = { x: number; y: number; width: number; height: number };

/** Windows 把最小化窗口放到 -32000：这个状态下做 bounds 同步没有意义。 */
const MINIMIZED_COORD = -30000;

export function isMinimizedFrame(frame: Frame): boolean {
  return frame.x <= MINIMIZED_COORD || frame.y <= MINIMIZED_COORD;
}

export function framesEqual(a: Frame, b: Frame): boolean {
  return a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
}

/**
 * 是否需要重发 setFrame 来对齐内容层。
 *
 * - `last === null`：首轮只记录基准，不同步（窗口刚建好时 ElectroBun 自己设过）；
 * - 最小化中：跳过（还原时帧与记录不同，会自然触发一次同步）；
 * - 其余：几何有任何字段变化就同步。
 */
export function shouldResyncWebviewBounds(last: Frame | null, current: Frame): boolean {
  if (isMinimizedFrame(current)) return false;
  if (!last) return false;
  return !framesEqual(last, current);
}

/**
 * WebView2 页面视口对账（输入门禁的纯判定，所有窗口通用）。
 *
 * **为什么要对账**：ElectroBun 的 `setFrame` 改的是窗口几何，WebView2 的
 * 内容 / 输入面另由容器窗口过程收到 WM_SIZE 时重排（`nudgeIslandWebViewSize`）。
 * 岛展开动画 60fps 连续 resize 时两条链路可能脱节，且子窗边界可能停在中间
 * 一帧：只查「几何数据」完全看不出来 —— HWND rect、GetWindowRgn、PtInRegion
 * 全部对齐时，浏览器真正接收鼠标的页面视口仍可能停在旧尺寸。
 * 实机表现：灵动岛展开到 440×240 后，只有 y≤32（收起态高度）收得到
 * pointerdown，页码点 / 箭头 / 住民警全部零事件。
 *
 * 唯一可信的判据是 webview 自己上报的 `innerWidth/innerHeight` 和舞台命中
 * 矩形，与窗口客户区尺寸对账；不一致就重发一次 `setFrame(当前帧)`（见
 * island-window.ts 的 resyncIslandContentBounds）。查询原生几何不能替代它。
 */
export type ContentViewportReport = {
  innerW: number;
  innerH: number;
  stageW: number;
  stageH: number;
};

/** 页面视口 / 舞台命中矩形是否落后于窗口客户区（需要重发 setFrame）。 */
export function shouldResyncContentBounds(
  report: ContentViewportReport,
  expected: { width: number; height: number },
  tolerance = 4,
): boolean {
  const values = [report.innerW, report.innerH, report.stageW, report.stageH];
  if (!values.every((n) => Number.isFinite(n) && n > 0)) return false;
  if (!(expected.width > 0) || !(expected.height > 0)) return false;
  return (
    Math.abs(report.innerW - expected.width) > tolerance ||
    Math.abs(report.innerH - expected.height) > tolerance ||
    Math.abs(report.stageW - expected.width) > tolerance ||
    Math.abs(report.stageH - expected.height) > tolerance
  );
}

/**
 * 把窗口逻辑帧换算成 **页面 CSS 像素** 里的期望视口尺寸。
 *
 * **为什么必须换算**（2026-11-19 用户日志定位）：ElectroBun 建窗用 `Display.scaleFactor`
 * 把逻辑帧换算成物理像素，而页面 CSS 视口 = 物理客户区 / Chromium 自己测到的真实
 * `devicePixelRatio`。两者在非整数缩放的屏幕上不相等 —— 210% 缩放屏上 scaleFactor
 * 是取整后的 2、dpr 是 2.1，页面视口恒等于逻辑帧 × 2/2.1 ≈ 0.952：176→168、
 * 440→419。不换算的话 `shouldResyncContentBounds` 每轮都判"不一致"，重发
 * setFrame（同值，物理尺寸不变）永远不会收敛 —— 用户日志里 streak 一路涨到 47。
 * 换算后按真实比例比对，只有"内容层真的停在旧尺寸"（差值上百 px）才会触发重发。
 */
export function expectedCssViewport(
  frame: { width: number; height: number },
  scaleFactor: number,
  dpr: number,
): { width: number; height: number } {
  // 比例 = 建窗用的物理缩放 / 页面真实 dpr。任一非法时退回另一个（比值 1，
  // 即旧行为：拿逻辑帧直接当 CSS 期望值），宁可保守也不要把对账门禁变成误报源。
  const s = Number.isFinite(scaleFactor) && scaleFactor > 0 ? scaleFactor : 0;
  const d = Number.isFinite(dpr) && dpr > 0 ? dpr : 0;
  const ratio = (s || d || 1) / (d || s || 1);
  return {
    width: Math.round(frame.width * ratio),
    height: Math.round(frame.height * ratio),
  };
}

/** 窗口非客户区边框的内缩量（客户区比窗口帧窄出来的部分），逻辑坐标。 */
export type FrameInsets = { left: number; top: number; right: number; bottom: number };

/**
 * 「最大化」的目标帧 = 工作区按非客户区边框外扩。
 *
 * **根因**（2026-11-04 实测定位）：ElectroBun 的 hiddenInset 窗口用 WM_NCCALCSIZE
 * 只去掉了顶部标题栏，左右各 8px、底部 8px 的 WS_THICKFRAME 边框仍然保留 ——
 * 客户区 = 帧减去这些边框。伪最大化若只把帧设到工作区，客户区（=WebView2 内容）
 * 就比工作区小一圈：1920×1032 工作区下内容只有 1904×1024，四周 8px 非客户区露出
 * DWM 底下的杂色（用户报障"最大化后内容没铺满、窗口底部一条彩带"的根因）。
 *
 * 与 Windows 原生最大化一致的做法：把帧向外扩出边框宽度，让**客户区**恰好覆盖
 * 工作区，边框留在屏幕外 / 任务栏后面（原生最大化的 GetWindowRect 就是
 * 工作区外扩 8px 的形式）。insets 为 null（拿不到边框度量）时退回旧目标（帧=工作区），
 * 属降级不属修复失效 —— 内容小一圈但窗口仍然可用。
 */
export function maximizedTargetFrame(area: Frame, insets: FrameInsets | null): Frame {
  if (!insets) return area;
  const { left, top, right, bottom } = insets;
  const parts = [left, top, right, bottom];
  if (!parts.every((n) => Number.isFinite(n) && n >= 0 && n <= 64)) return area;
  return {
    x: area.x - left,
    y: area.y - top,
    width: area.width + left + right,
    height: area.height + top + bottom,
  };
}
