/**
 * 静音/语音分类小模型（逻辑回归，5 特征）。
 *
 * 解决 simul-interpret.ts 原先用单一 SILENCE_RMS_THRESHOLD=0.01 硬阈值判断静音
 * 准确率不足（~78%）的问题：whisper.cpp 对低 RMS 音频仍会产生重复短语幻觉。
 *
 * 模型由 scripts/silence-detector/train_silence_model.py 训练，准确率 ~97%。
 * 权重直接内嵌（5 个 float + bias），推理纯算术无依赖，Bun 端零成本加载。
 *
 * 特征：rms, zcr(过零率), spectral_flatness(谱平坦度), energy_variance(能量方差), crest_factor(峰值因子)
 * 输出：isSilence=true → 跳过 whisper 转写；false → 送 whisper。
 */

// 模型权重（由 train_silence_model.py 导出，silence_model.json）
const WEIGHTS = [
  -4.793701171875, // rms
  10.271027565002441, // zcr
  12.517162322998047, // spectral_flatness
  -0.012729811482131481, // energy_variance
  -0.9406507015228271, // crest_factor
] as const;
const BIAS = -7.494965076446533;
const FRAME_SIZE = 512;
const HALF = FRAME_SIZE >> 1;

/** 预计算 512 点 FFT 的位反转表与旋转因子，避免每帧重算。 */
const BIT_REV = new Uint16Array(FRAME_SIZE);
for (let i = 0; i < FRAME_SIZE; i++) {
  let rev = 0;
  let x = i;
  for (let b = 0; b < 9; b++) {
    rev = (rev << 1) | (x & 1);
    x >>= 1;
  }
  BIT_REV[i] = rev;
}
const COS_T = new Float32Array(HALF);
const SIN_T = new Float32Array(HALF);
for (let k = 0; k < HALF; k++) {
  const w = (-2 * Math.PI * k) / FRAME_SIZE;
  COS_T[k] = Math.cos(w);
  SIN_T[k] = Math.sin(w);
}

/** 迭代式 Cooley-Tukey FFT（原位，实部/虚部分开数组）。结果放在 re/im。 */
function fftInPlace(re: Float32Array, im: Float32Array): void {
  const n = FRAME_SIZE;
  // 位反转重排
  for (let i = 0; i < n; i++) {
    const j = BIT_REV[i]!;
    if (j > i) {
      const tr = re[i]!;
      re[i] = re[j]!;
      re[j] = tr;
      const ti = im[i]!;
      im[i] = im[j]!;
      im[j] = ti;
    }
  }
  // 蝶形运算
  for (let size = 2; size <= n; size <<= 1) {
    const half = size >> 1;
    const step = FRAME_SIZE / size;
    for (let i = 0; i < n; i += size) {
      for (let j = 0; j < half; j++) {
        const k = j * step;
        const tr = re[i + j + half]! * COS_T[k]! - im[i + j + half]! * SIN_T[k]!;
        const ti = re[i + j + half]! * SIN_T[k]! + im[i + j + half]! * COS_T[k]!;
        re[i + j + half] = re[i + j]! - tr;
        im[i + j + half] = im[i + j]! - ti;
        re[i + j] = re[i + j]! + tr;
        im[i + j] = im[i + j]! + ti;
      }
    }
  }
}

/** 模型元信息（供 UI/调试展示）。 */
export const SILENCE_MODEL_META = {
  modelType: "logistic_regression",
  features: ["rms", "zcr", "spectral_flatness", "energy_variance", "crest_factor"] as const,
  trainAccuracy: 0.9781,
  testAccuracy: 0.9737,
  baselineRmsAccuracy: 0.7851,
  baselineThreshold: 0.01,
} as const;

const FFT_RE = new Float32Array(FRAME_SIZE);
const FFT_IM = new Float32Array(FRAME_SIZE);

/**
 * 从 16-bit PCM Buffer 提取 5 个特征，与 Python 训练端 compute_features 对齐。
 * 返回 [rms, zcr, spectral_flatness, energy_variance, crest_factor]。
 */
export function extractSilenceFeatures(pcm: Buffer): Float32Array {
  const n = pcm.length >> 1;
  const feats = new Float32Array(5);
  if (n === 0) return feats;

  let sumSq = 0;
  let peak = 0;
  let prevSign = 0;
  let zcrCount = 0;
  for (let i = 0; i < n; i++) {
    const s = pcm.readInt16LE(i * 2) / 32768;
    sumSq += s * s;
    const a = Math.abs(s);
    if (a > peak) peak = a;
    const sign = s > 0 ? 1 : s < 0 ? -1 : 0;
    if (i > 0 && sign !== prevSign && sign !== 0 && prevSign !== 0) zcrCount++;
    if (sign !== 0) prevSign = sign;
  }
  const rms = Math.sqrt(sumSq / n);
  feats[0] = rms;
  feats[1] = zcrCount / (2 * n);

  // 谱平坦度 + 能量方差（按 FRAME_SIZE 分帧，hanning 窗 + FFT）
  let flatness = 1;
  let energyVar = 0;
  if (n >= FRAME_SIZE) {
    const nFrames = Math.floor(n / FRAME_SIZE);
    let sumFlatness = 0;
    let sumEnergy = 0;
    let sumEnergySq = 0;
    for (let f = 0; f < nFrames; f++) {
      const off = f * FRAME_SIZE;
      let frameEnergy = 0;
      for (let i = 0; i < FRAME_SIZE; i++) {
        const s = pcm.readInt16LE((off + i) * 2) / 32768;
        const win = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (FRAME_SIZE - 1));
        FFT_RE[i] = s * win;
        FFT_IM[i] = 0;
        frameEnergy += s * s;
      }
      fftInPlace(FFT_RE, FFT_IM);
      // rfft 只取前 HALF+1 个频点，与 numpy 对齐
      let logMagSum = 0;
      let magSum = 0;
      for (let k = 0; k <= HALF; k++) {
        const reK = FFT_RE[k]!;
        const imK = FFT_IM[k]!;
        const mag = Math.sqrt(reK * reK + imK * imK) + 1e-10;
        logMagSum += Math.log(mag);
        magSum += mag;
      }
      const nBins = HALF + 1;
      sumFlatness += Math.exp(logMagSum / nBins) / (magSum / nBins);
      const energy = frameEnergy / FRAME_SIZE;
      sumEnergy += energy;
      sumEnergySq += energy * energy;
    }
    flatness = sumFlatness / nFrames;
    const meanE = sumEnergy / nFrames;
    energyVar = sumEnergySq / nFrames - meanE * meanE;
  }
  feats[2] = flatness;
  feats[3] = energyVar;
  feats[4] = peak / (rms + 1e-10);
  return feats;
}

/**
 * 判断 PCM 是否静音。返回 { isSilence, probability, features }。
 * - isSilence=true → 跳过 whisper 转写（避免幻觉）
 * - isSilence=false → 送 whisper 转写
 * - probability: 静音概率 [0,1]，可用于 UI 调试展示
 */
export function detectSilence(pcm: Buffer): {
  isSilence: boolean;
  probability: number;
  features: Float32Array;
} {
  if (pcm.length === 0) return { isSilence: true, probability: 1, features: new Float32Array(5) };
  const feats = extractSilenceFeatures(pcm);
  let z = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) z += feats[i]! * WEIGHTS[i]!;
  const prob = 1 / (1 + Math.exp(-z));
  return { isSilence: prob >= 0.5, probability: prob, features: feats };
}

/** 仅用 RMS 的旧基线判断（供对比/回退）。 */
export function detectSilenceBaseline(
  pcm: Buffer,
  threshold = 0.01,
): { isSilence: boolean; rms: number } {
  const n = pcm.length >> 1;
  if (n === 0) return { isSilence: true, rms: 0 };
  let sumSq = 0;
  for (let i = 0; i < n; i++) {
    const s = pcm.readInt16LE(i * 2) / 32768;
    sumSq += s * s;
  }
  const rms = Math.sqrt(sumSq / n);
  return { isSilence: rms < threshold, rms };
}
