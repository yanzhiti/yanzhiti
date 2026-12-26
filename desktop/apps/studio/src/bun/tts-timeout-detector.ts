/**
 * 模型97：TTS 合成超时检测器（规则模型）
 *
 * 替代 tts-local.ts 的固定 TTS_TIMEOUT_MS=300_000。
 *
 * 本地 TTS 合成时间受多个因素影响：
 * - 文本越长 → 合成时间越长（近似线性）
 * - 模型越大 → 加载和推理越慢（1.7b vs 100m）
 * - 声音克隆（voiceRef）→ 需要处理参考音频，额外开销
 * - instruct 模式 → 控制 token 增加推理开销
 * - emotion 控制 → 轻微额外开销
 *
 * 两处使用：
 * 1. runTTSLocal()：完整合成，有 voiceRef/instruct/emotion
 * 2. synthesizeCallOne()：通话模式短句合成，无 voiceRef/instruct/emotion
 */

export type TtsTimeoutInput = {
  /** 待合成文本长度 */
  textLength: number;
  /** 模型 ID（用于推断模型大小） */
  modelId: string;
  /** 是否使用声音克隆（参考音频） */
  hasVoiceRef?: boolean;
  /** 是否使用 instruct 模式 */
  hasInstruct?: boolean;
  /** 是否使用 emotion 控制 */
  hasEmotion?: boolean;
};

const BASE_MS = 270_000;
const CAP_MS = 600_000;
const FLOOR_MS = 60_000;
const BASE_TEXT_CHARS = 100;

export function detectTtsTimeoutMs(input: TtsTimeoutInput): number {
  const textFactor = (Math.max(0, input.textLength - BASE_TEXT_CHARS) / BASE_TEXT_CHARS) * 3_000;
  const voiceRefFactor = input.hasVoiceRef ? 60_000 : 0;
  const instructFactor = input.hasInstruct ? 30_000 : 0;
  const emotionFactor = input.hasEmotion ? 15_000 : 0;

  let modelFactor = 0;
  const id = input.modelId.toLowerCase();
  if (id.includes("1.7b") || id.includes("3b") || id.includes("index-tts")) modelFactor = 30_000;
  if (id.includes("0.6b")) modelFactor = 0;
  if (id.includes("100m") || id.includes("nano")) modelFactor = -60_000;

  return Math.max(
    FLOOR_MS,
    Math.min(
      BASE_MS + textFactor + voiceRefFactor + instructFactor + emotionFactor + modelFactor,
      CAP_MS,
    ),
  );
}
