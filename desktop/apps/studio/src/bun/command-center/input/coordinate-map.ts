/**
 * CommandCenter: 坐标映射。
 *
 * 指挥端画面坐标 → 被控端真实分辨率坐标（等比换算）。
 */
export type ScreenMapping = {
  /** 指挥端显示区域的宽度。 */
  viewWidth: number;
  /** 指挥端显示区域的高度。 */
  viewHeight: number;
  /** 被控端屏幕真实宽度。 */
  screenWidth: number;
  /** 被控端屏幕真实高度。 */
  screenHeight: number;
};

/**
 * 将指挥端视图坐标映射到被控端屏幕坐标。
 */
export function mapCoordinates(
  viewX: number,
  viewY: number,
  mapping: ScreenMapping,
): { x: number; y: number } {
  if (mapping.viewWidth === 0 || mapping.viewHeight === 0) return { x: 0, y: 0 };
  const scaleX = mapping.screenWidth / mapping.viewWidth;
  const scaleY = mapping.screenHeight / mapping.viewHeight;

  return {
    x: Math.round(viewX * scaleX),
    y: Math.round(viewY * scaleY),
  };
}

/**
 * 反向映射：被控端屏幕坐标 → 指挥端视图坐标（用于鼠标位置同步）。
 */
export function reverseMap(
  screenX: number,
  screenY: number,
  mapping: ScreenMapping,
): { x: number; y: number } {
  if (mapping.screenWidth === 0 || mapping.screenHeight === 0) return { x: 0, y: 0 };
  const scaleX = mapping.viewWidth / mapping.screenWidth;
  const scaleY = mapping.viewHeight / mapping.screenHeight;

  return {
    x: Math.round(screenX * scaleX),
    y: Math.round(screenY * scaleY),
  };
}
