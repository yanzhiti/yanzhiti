/**
 * 模型98：视频轮询超时检测器（规则模型）
 *
 * 替代 video-gen.ts 的固定 STALE_MS=30*60_000。
 *
 * 视频生成耗时取决于：
 * - 后端类型：云端（MiniMax/Seedance）有专用 GPU，通常较快；ComfyUI 本地取决于硬件
 * - 视频时长：越长 → 生成越久（近似线性）
 * - 分辨率：越高 → 越慢
 * - ComfyUI 步数（steps）：越多 → 越慢
 */

export type VideoStaleInput = {
  /** 后端类型：comfyui 为本地，其余为云端 */
  backend: string | null;
  /** 视频时长（秒） */
  duration: number | null;
  /** 分辨率描述（480P/768P/2k/480p/720p/1080p 或像素宽高） */
  resolution: string | null;
  /** ComfyUI 步数 */
  steps: number | null;
  /** 视频宽度（ComfyUI） */
  width: number | null;
  /** 视频高度（ComfyUI） */
  height: number | null;
};

const CLOUD_BASE_MS = 15 * 60_000;
const LOCAL_BASE_MS = 30 * 60_000;
const CAP_MS = 60 * 60_000;
const FLOOR_MS = 5 * 60_000;
const BASE_DURATION_SEC = 5;

export function detectVideoStaleMs(input: VideoStaleInput): number {
  // pixelle 同为本地管线（LLM+TTS+ffmpeg 全流程），超时基线与 comfyui 一致。
  const isLocal = input.backend === "comfyui" || input.backend === "pixelle";
  const base = isLocal ? LOCAL_BASE_MS : CLOUD_BASE_MS;

  const duration = input.duration ?? 5;
  const durationFactor =
    (Math.max(0, duration - BASE_DURATION_SEC) / BASE_DURATION_SEC) * 3 * 60_000;

  let resolutionFactor = 0;
  const res = (input.resolution ?? "").toLowerCase();
  if (res.includes("1080") || res.includes("2k")) resolutionFactor = 5 * 60_000;
  else if (res.includes("720") || res.includes("768")) resolutionFactor = 2 * 60_000;

  let stepsFactor = 0;
  if (isLocal && input.steps) {
    stepsFactor = (Math.max(0, input.steps - 20) / 10) * 5 * 60_000;
  }

  let pixelFactor = 0;
  if (isLocal && input.width && input.height) {
    const pixels = input.width * input.height;
    if (pixels >= 1280 * 720) pixelFactor = 10 * 60_000;
    else if (pixels > 800 * 600) pixelFactor = 5 * 60_000;
  }

  return Math.max(
    FLOOR_MS,
    Math.min(base + durationFactor + resolutionFactor + stepsFactor + pixelFactor, CAP_MS),
  );
}
