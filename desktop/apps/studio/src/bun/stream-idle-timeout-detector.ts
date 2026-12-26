/**
 * 模型94：流式推理空闲超时自适应。
 *
 * 原固定常量 STREAM_IDLE_TIMEOUT_MS = 5 分钟。
 * 但空闲超时应随部署模式和上下文窗口伸缩：
 * - 本地模型冷启动/推理慢，需要更长空闲容忍
 * - 大上下文窗口处理更慢，单次推理间隔更长
 *
 * 规则：base 5 分钟，按本地/窗口加减，夹紧 [2 分钟, 10 分钟]
 */
export interface StreamIdleTimeoutFeatures {
  /** 是否本地推理。 */
  isLocal: boolean;
  /** 模型上下文窗口大小（token 数）。 */
  contextWindow: number;
}

const BASE_MS = 5 * 60_000;
const MIN_MS = 2 * 60_000;
const MAX_MS = 10 * 60_000;

export function detectStreamIdleTimeoutMs(features: StreamIdleTimeoutFeatures): number {
  let ms = BASE_MS;

  if (features.isLocal) {
    ms += 2 * 60_000;
  }

  if (features.contextWindow > 32_768) {
    ms += 60_000;
  }
  if (features.contextWindow > 65_536) {
    ms += 60_000;
  }

  return Math.max(MIN_MS, Math.min(MAX_MS, ms));
}

/**
 * 首字（或首个工具调用）之前的预填充阶段单独用更长的超时。
 *
 * 生成中途 5–10 分钟没新 token 基本等于卡死；但本地模型在长提示词下，光 prefill
 * 就可能要十几分钟（本机实测 5600 token ≈ 85s，90K 上下文满负载更久），而且
 * 这段时间内 SSE 只会先发响应头、不会有任何正文事件。用「生成空闲」的阈值去砍
 * 预填充，会把正常任务误杀成「已停止」，用户完全看不到原因。
 */
export function detectPrefillIdleTimeoutMs(features: StreamIdleTimeoutFeatures): number {
  const idle = detectStreamIdleTimeoutMs(features);
  if (!features.isLocal) return idle;
  return Math.max(idle, 30 * 60_000);
}
