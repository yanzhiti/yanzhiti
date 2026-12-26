/**
 * TTS 语速调整模型 — 逻辑回归（8特征→3类）
 *
 * 替代 edge-tts.ts:79 的固定 rate='+0%'。
 * 同传场景下，队列积压时加速（否则越积越多），队列空+短句时减速（提升可听性）。
 *
 * 训练: scripts/silence-detector/train_tts_rate_model.py
 * 准确率: 96.2% (5折CV 95.67%)
 */

const PUNCT_CHARS = new Set("。，、！？；：\"\"''（）【】《》,.!?;:\"'()[]<>");

const WEIGHTS = [
  [
    -3.428823612807024, -5.181092741551276, -0.11186296911088833, -0.4515408447338553,
    -0.6105226925675252, -1.4255220773005621, 5.525715700195093, -0.26207068942651135,
  ],
  [
    -2.194177659837349, -5.333035640922674, -0.01600537900688188, 0.5503133646376699,
    0.4569833420538926, 1.2940737496300747, -6.56947098857008, 0.4324248086922667,
  ],
  [
    5.623001272644371, 10.514128382473952, 0.12786834811776926, -0.0987725199038138,
    0.15353935051363282, 0.13144832767048598, 1.0437552883749899, -0.1703541192657555,
  ],
];
const BIAS = [0.42699990418758865, 2.1437899500163904, -2.5707898542040133];

const RATE_MAP = ["-10%", "+0%", "+20%"];

function isChineseText(text: string): boolean {
  let cn = 0;
  for (const c of text) if (c.charCodeAt(0) >= 0x4e00 && c.charCodeAt(0) <= 0x9fff) cn++;
  return cn > text.length * 0.3;
}

function extractFeatures(text: string, queueDepth: number, ttsTurn: number): number[] {
  const trimmed = text.trim();
  const length = Math.max(trimmed.length, 1);
  let punctCount = 0;
  let digitCount = 0;
  for (const c of trimmed) {
    if (PUNCT_CHARS.has(c)) punctCount++;
    if (c >= "0" && c <= "9") digitCount++;
  }

  return [
    Math.min(trimmed.length, 200) / 200.0,
    Math.min(queueDepth, 10) / 10.0,
    Math.min(ttsTurn, 20) / 20.0,
    isChineseText(trimmed) ? 1.0 : 0.0,
    /[？?]/.test(trimmed) ? 1.0 : 0.0,
    trimmed.length > 50 ? 1.0 : 0.0,
    punctCount / length,
    digitCount / length,
  ];
}

export type TtsRateClass = 0 | 1 | 2;

export interface TtsRateResult {
  ratePercent: string;
  rateClass: TtsRateClass;
}

export function predictTtsRate(text: string, queueDepth: number, ttsTurn: number): TtsRateResult {
  const features = extractFeatures(text, queueDepth, ttsTurn);
  let bestClass = 1;
  let bestScore = -Infinity;
  for (let cls = 0; cls < 3; cls++) {
    let score = BIAS[cls]!;
    for (let i = 0; i < features.length; i++) {
      score += WEIGHTS[cls]![i]! * features[i]!;
    }
    if (score > bestScore) {
      bestScore = score;
      bestClass = cls;
    }
  }
  return { ratePercent: RATE_MAP[bestClass]!, rateClass: bestClass as TtsRateClass };
}

export const TTS_RATE_MODEL_META = {
  featureNames: [
    "text_length",
    "queue_depth",
    "tts_turn",
    "is_chinese",
    "has_question",
    "has_long_sentence",
    "punct_density",
    "digit_density",
  ],
  nFeatures: 8,
  nClasses: 3,
  cvAccuracy: 0.9567,
  trainAccuracy: 0.962,
  nSamples: 1500,
};
