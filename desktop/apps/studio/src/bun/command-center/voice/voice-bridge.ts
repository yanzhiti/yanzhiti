/**
 * CommandCenter: 语音桥接。
 *
 * 复用 03 的 use-voice-call 设计模式：
 * - VAD 自动断句（680ms 静音 = 一句话完毕）
 * - 增量 PCM16 16k 推流
 * - 指挥端持续监听，被控端按钮按下发言
 *
 * MVP 走信令服务器的 voice-audio 消息转发，
 * 不引入 WebRTC audio track（后续优化）。
 */
import { logEvent } from "../../app-log";

/** VAD 参数（移植自 03 的 use-voice-call.ts）。 */
const VAD_SILENCE_END_CHUNKS = 5; // ≈430ms 连续低电平 → 一句话结束
const VAD_SPEECH_START_CHUNKS = 2;

export type VoiceFrame = {
  /** PCM16 base64 编码。 */
  data: string;
  /** 采样率。 */
  rate: number;
  /** 是否是话语开始。 */
  speechStart: boolean;
  /** 是否是话语结束。 */
  speechEnd: boolean;
  /** 时间戳。 */
  timestamp: number;
};

/**
 * VAD 状态机（简化版，实际音频采集在 webview 侧）。
 */
export class VadState {
  speaking = false;
  speechStreak = 0;
  silenceStreak = 0;
  utteranceStart = 0;

  /** 处理一帧音频，返回是否检测到语音活动。 */
  processFrame(samples: Float32Array): { speechStart: boolean; speechEnd: boolean } {
    // 计算 RMS 能量
    let sum = 0;
    for (let i = 0; i < samples.length; i++) sum += (samples[i] ?? 0) * (samples[i] ?? 0);
    const rms = Math.sqrt(sum / samples.length);
    const threshold = 0.01; // 能量阈值

    const isVoice = rms > threshold;
    let speechStart = false;
    let speechEnd = false;

    if (isVoice) {
      this.speechStreak++;
      this.silenceStreak = 0;
      if (!this.speaking && this.speechStreak >= VAD_SPEECH_START_CHUNKS) {
        this.speaking = true;
        this.utteranceStart = Date.now();
        speechStart = true;
      }
    } else {
      this.silenceStreak++;
      this.speechStreak = 0;
      if (this.speaking && this.silenceStreak >= VAD_SILENCE_END_CHUNKS) {
        const duration = Date.now() - this.utteranceStart;
        if (duration > 80) {
          // 最短话语 80ms
          this.speaking = false;
          speechEnd = true;
        } else {
          this.speaking = false; // 太短，丢弃
        }
      }
    }

    return { speechStart, speechEnd };
  }
}

/**
 * 语音会话管理。
 */
const activeVoiceSessions = new Map<string, { startedAt: number; frameCount: number }>();

export function startVoiceSession(sessionId: string): void {
  activeVoiceSessions.set(sessionId, { startedAt: Date.now(), frameCount: 0 });
  logEvent({ source: "voice-bridge", event: "voice.start", message: `语音会话开始: ${sessionId}` });
}

export function recordVoiceFrame(sessionId: string): void {
  const session = activeVoiceSessions.get(sessionId);
  if (session) session.frameCount++;
}

export function stopVoiceSession(sessionId: string): void {
  const session = activeVoiceSessions.get(sessionId);
  if (session) {
    const duration = Math.round((Date.now() - session.startedAt) / 1000);
    logEvent({
      source: "voice-bridge",
      event: "voice.stop",
      message: `语音会话结束: ${sessionId}, ${duration}s, ${session.frameCount} frames`,
    });
    activeVoiceSessions.delete(sessionId);
  }
}

/** PCM16 编码为 base64。 */
export function encodePcm16Base64(samples: Float32Array): string {
  const bytes = new Uint8Array(samples.length * 2);
  const dv = new DataView(bytes.buffer);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i] ?? 0));
    dv.setInt16(i * 2, s * 0x7fff, true);
  }
  let bin = "";
  const CHUNK = 0x8000;
  for (let i = 0; i < bytes.length; i += CHUNK) {
    bin += String.fromCharCode(...bytes.subarray(i, i + CHUNK));
  }
  return btoa(bin);
}
