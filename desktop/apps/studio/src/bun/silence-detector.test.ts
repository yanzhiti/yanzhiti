import { beforeEach, describe, expect, test } from "bun:test";
import {
  detectSilence,
  detectSilenceBaseline,
  extractSilenceFeatures,
  SILENCE_MODEL_META,
} from "./silence-detector";

const SAMPLE_RATE = 16000;

// E 阶段修复（概率红/测试卫生债）：把采样随机源从 Math.random() 换成固定种子 PRNG。
// 根因：本文件的 gen* 采样与「模型优于单一 RMS 阈值基线」断言依赖 Math.random()，
// 无种子 → 全量并发/特定序列下 modelCorrect 偶尔跌破 total-10 阈值而翻红。
// 修法：mulberry32 固定种子 + 每个 test 前 beforeEach 重置，保证每个用例确定性。
// 不动任何断言、不减语义——只是让输入样本可复现。
const FIXED_SEED = 42;
function mulberry32(seed: number): () => number {
  return function () {
    seed |= 0;
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
let RAND = mulberry32(FIXED_SEED);
beforeEach(() => {
  RAND = mulberry32(FIXED_SEED);
});

function pcm16FromFloats(samples: Float32Array): Buffer {
  const buf = Buffer.alloc(samples.length * 2);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]!));
    buf.writeInt16LE(Math.round(s * 32767), i * 2);
  }
  return buf;
}

function genSilence(n: number, amp = 0.002): Buffer {
  const s = new Float32Array(n);
  for (let i = 0; i < n; i++) s[i] = (RAND() * 2 - 1) * amp;
  return pcm16FromFloats(s);
}

function genSpeech(n: number): Buffer {
  const s = new Float32Array(n);
  const nSyllables = 3 + Math.floor(RAND() * 7);
  for (let k = 0; k < nSyllables; k++) {
    const f0 = 100 + RAND() * 150;
    const amp = 0.1 + RAND() * 0.2;
    const start = Math.floor(RAND() * 0.8 * n);
    const dur = Math.floor((0.05 + RAND() * 0.15) * n);
    const end = Math.min(start + dur, n);
    for (let i = start; i < end; i++) {
      const env = 0.5 - 0.5 * Math.cos((2 * Math.PI * (i - start)) / (end - start - 1));
      s[i] = s[i]! + amp * env * Math.sin(2 * Math.PI * f0 * ((i - start) / SAMPLE_RATE));
    }
  }
  for (let i = 0; i < n; i++) s[i] = s[i]! + (RAND() * 2 - 1) * 0.01;
  return pcm16FromFloats(s);
}

function genFaintSpeech(n: number): Buffer {
  const s = new Float32Array(n);
  const nSyllables = 3 + Math.floor(RAND() * 7);
  const ampScale = 0.05 + RAND() * 0.1;
  for (let k = 0; k < nSyllables; k++) {
    const f0 = 100 + RAND() * 150;
    const amp = (0.1 + RAND() * 0.2) * ampScale;
    const start = Math.floor(RAND() * 0.8 * n);
    const dur = Math.floor((0.05 + RAND() * 0.15) * n);
    const end = Math.min(start + dur, n);
    for (let i = start; i < end; i++) {
      const env = 0.5 - 0.5 * Math.cos((2 * Math.PI * (i - start)) / (end - start - 1));
      s[i] = s[i]! + amp * env * Math.sin(2 * Math.PI * f0 * ((i - start) / SAMPLE_RATE));
    }
  }
  for (let i = 0; i < n; i++)
    s[i] = s[i]! + (RAND() * 2 - 1) * (0.002 + RAND() * 0.006);
  return pcm16FromFloats(s);
}

describe("silence-detector", () => {
  test("模型元信息完整", () => {
    expect(SILENCE_MODEL_META.modelType).toBe("logistic_regression");
    expect(SILENCE_MODEL_META.features).toHaveLength(5);
    expect(SILENCE_MODEL_META.testAccuracy).toBeGreaterThan(SILENCE_MODEL_META.baselineRmsAccuracy);
  });

  test("空 PCM 判为静音", () => {
    const r = detectSilence(Buffer.alloc(0));
    expect(r.isSilence).toBe(true);
    expect(r.probability).toBe(1);
  });

  test("纯静音判为静音（50 样本）", () => {
    let correct = 0;
    for (let i = 0; i < 50; i++) {
      const pcm = genSilence(SAMPLE_RATE * 2, 0.001 + RAND() * 0.002);
      if (detectSilence(pcm).isSilence) correct++;
    }
    expect(correct).toBeGreaterThanOrEqual(48);
  });

  test("语音不判为静音（50 样本）", () => {
    let correct = 0;
    for (let i = 0; i < 50; i++) {
      const pcm = genSpeech(SAMPLE_RATE * 2);
      if (!detectSilence(pcm).isSilence) correct++;
    }
    expect(correct).toBeGreaterThanOrEqual(48);
  });

  test("模型优于单一 RMS 阈值基线（含边界样本）", () => {
    let modelCorrect = 0;
    let baselineCorrect = 0;
    const total = 200;
    for (let i = 0; i < total; i++) {
      const kind = i % 4;
      let pcm: Buffer;
      let isSilenceTrue: boolean;
      if (kind === 0) {
        pcm = genSilence(SAMPLE_RATE * 2, 0.001 + RAND() * 0.002);
        isSilenceTrue = true;
      } else if (kind === 1) {
        // 边界：低幅度噪声，RMS 可能高于 0.01 但仍是静音
        pcm = genSilence(SAMPLE_RATE * 2, 0.005 + RAND() * 0.015);
        isSilenceTrue = true;
      } else if (kind === 2) {
        pcm = genSpeech(SAMPLE_RATE * 2);
        isSilenceTrue = false;
      } else {
        // 边界：微弱语音，RMS 可能低于 0.01 但仍是语音
        pcm = genFaintSpeech(SAMPLE_RATE * 2);
        isSilenceTrue = false;
      }
      if (detectSilence(pcm).isSilence === isSilenceTrue) modelCorrect++;
      if (detectSilenceBaseline(pcm).isSilence === isSilenceTrue) baselineCorrect++;
    }
    expect(modelCorrect).toBeGreaterThan(baselineCorrect);
    expect(modelCorrect).toBeGreaterThanOrEqual(total - 10);
  });

  test("特征数组长度为 5 且非 NaN", () => {
    const pcm = genSpeech(SAMPLE_RATE);
    const feats = extractSilenceFeatures(pcm);
    expect(feats).toHaveLength(5);
    for (let i = 0; i < 5; i++) expect(Number.isFinite(feats[i])).toBe(true);
  });

  test("短 PCM 不崩溃", () => {
    const pcm = Buffer.alloc(6);
    pcm.writeInt16LE(100, 0);
    pcm.writeInt16LE(-200, 2);
    pcm.writeInt16LE(300, 4);
    const r = detectSilence(pcm);
    expect(typeof r.isSilence).toBe("boolean");
    expect(r.probability).toBeGreaterThanOrEqual(0);
    expect(r.probability).toBeLessThanOrEqual(1);
  });

  test("概率在 [0,1] 区间", () => {
    for (let i = 0; i < 20; i++) {
      const pcm = genSpeech(SAMPLE_RATE * 3);
      const r = detectSilence(pcm);
      expect(r.probability).toBeGreaterThanOrEqual(0);
      expect(r.probability).toBeLessThanOrEqual(1);
    }
  });
});
