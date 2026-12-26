/**
 * 模型109：语音切句秒数上限检测器（规则模型）
 *
 * 替代 voice-call.ts 的固定 MAX_UTTERANCE_BYTES = SAMPLE_BYTES_PER_SEC * 30。
 *
 * 切句上限取决于 ASR 提供方：
 * - local：30 秒（whisper 原生支持 30s，更长需分块且延迟增加）
 * - cloud：45 秒（云端 ASR 容量更大，且网络往返使强制切句更打断对话）
 */

export function detectMaxUtteranceSeconds(provider: "local" | "cloud"): number {
  if (provider === "cloud") return 45;
  return 30;
}
