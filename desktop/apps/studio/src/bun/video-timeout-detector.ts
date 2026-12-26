/**
 * 模型114：视频生成超时检测器（规则模型）
 *
 * 替代 media-tools.ts 的固定 DEFAULT_VIDEO_TIMEOUT_MS=600_000。
 *
 * 超时取决于提示词长度：
 * - 短提示（<500字）：600s（默认）
 * - 长提示（≥500字）：900s（复杂场景需要更多生成时间）
 */

export function detectVideoTimeoutMs(promptLength: number): number {
  if (promptLength >= 500) return 900_000;
  return 600_000;
}
