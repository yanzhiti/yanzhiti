/**
 * vLLM 重试策略模型 — 线性回归（6特征→2输出）
 *
 * 替代 vllm.ts:118-119 的固定 retryTempStep=0.2 + topP=0.95。
 *
 * 模型预测温度步长和 topP，调用方用 min(base + step * attempt, max) 应用钳位。
 * 这样线性模型只需学习「不同错误类型用不同步长/topP」，无需拟合 min() 钳位。
 *
 * 策略差异：
 * - 重复 token：step=0.30（激进升温打破重复），topP≈0.97
 * - 超时错误：step=0.10（超时不是多样性问题），topP≈0.90
 * - 连接错误：step=0.15（中等），topP≈0.92
 * - 其他错误：step=0.20（标准），topP≈0.95
 *
 * 训练: scripts/silence-detector/train_vllm_retry_model.py
 * MAE: step=0.0000, topp=0.0010
 */

const WEIGHTS_STEP = [0.15, -0.05, 0.0, 0.05, 0.0, 0.0];
const BIAS_STEP = 0.15;

const WEIGHTS_TOPP = [
  0.22467446301462662, 0.1466917176117174, 0.1666592708922675, 0.19663186096646504,
  0.027755033977002824, 9.351758083869788e-5,
];
const BIAS_TOPP = 0.7346573124850766;

const MAX_RETRIES = 6;

export type RetryReason = "repeat" | "timeout" | "connect" | "other";

function extractFeatures(reason: RetryReason, attempt: number, baseTemp: number): number[] {
  return [
    reason === "repeat" ? 1.0 : 0.0,
    reason === "timeout" ? 1.0 : 0.0,
    reason === "connect" ? 1.0 : 0.0,
    reason === "other" ? 1.0 : 0.0,
    attempt / MAX_RETRIES,
    baseTemp / 0.8,
  ];
}

/**
 * 从错误消息推断重试原因。
 */
export function classifyRetryReason(
  isError: boolean,
  isRepeatToken: boolean,
  errorMessage?: string,
): RetryReason {
  if (!isError && isRepeatToken) return "repeat";
  if (!isError) return "other";
  const msg = (errorMessage ?? "").toLowerCase();
  if (msg.includes("timeout") || msg.includes("abort") || msg.includes("timed out")) {
    return "timeout";
  }
  if (
    msg.includes("econnrefused") ||
    msg.includes("connect") ||
    msg.includes("fetch") ||
    msg.includes("socket")
  ) {
    return "connect";
  }
  return "other";
}

/**
 * 预测 vLLM 重试的温度步长和 topP。
 *
 * @param reason     重试原因
 * @param attempt    当前重试次数（1-based）
 * @param baseTemp   profile 的基础温度
 * @returns { tempStep, topP }
 */
export function predictRetryParams(
  reason: RetryReason,
  attempt: number,
  baseTemp: number,
): { tempStep: number; topP: number } {
  const features = extractFeatures(reason, attempt, baseTemp);
  const tempStep = Math.max(
    0.05,
    Math.min(
      0.5,
      WEIGHTS_STEP.reduce((sum, w, j) => sum + w * features[j]!, BIAS_STEP),
    ),
  );
  const topP = Math.max(
    0.85,
    Math.min(
      0.98,
      WEIGHTS_TOPP.reduce((sum, w, j) => sum + w * features[j]!, BIAS_TOPP),
    ),
  );
  return { tempStep, topP };
}
