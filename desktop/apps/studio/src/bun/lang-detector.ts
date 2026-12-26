/**
 * 语言识别模型 — 逻辑回归（8特征）
 *
 * 替代 simul-interpret.ts:976 的中文检测正则：
 *   /[\u4e00-\u9fff]/.test(text) && !/[a-zA-Z...]/.test(text.slice(0, 20))
 *
 * 原正则在前20字符含拉丁字母时误判非中文（"OK 我现在用中文回答" → 误判非中文 → 重复翻译）。
 * 本模型按中英文字符比例×信息密度综合判断，正确处理混合语言文本。
 *
 * 训练: scripts/silence-detector/train_lang_detect_model.py
 * 准确率: 99.15% (5折CV 98.58%)
 */

const WEIGHTS = [
  4.496987453673938, -1.9764811751508329, 1.4605255127717707, 1.0605210030931553,
  1.4657370037902686, -1.1361647171744493, 6.473468628824775, 2.5201061986823063,
];
const BIAS = -1.091417230341494;

function isChineseChar(c: string): boolean {
  const code = c.charCodeAt(0);
  return code >= 0x4e00 && code <= 0x9fff;
}

function isEnglishAlpha(c: string): boolean {
  return (c >= "a" && c <= "z") || (c >= "A" && c <= "Z");
}

function isVisible(c: string): boolean {
  return /[a-zA-Z0-9]/.test(c) || isChineseChar(c);
}

function countChinese(text: string): number {
  let n = 0;
  for (const c of text) if (isChineseChar(c)) n++;
  return n;
}

function countEnglish(text: string): number {
  let n = 0;
  for (const c of text) if (isEnglishAlpha(c)) n++;
  return n;
}

function countVisible(text: string): number {
  let n = 0;
  for (const c of text) if (isVisible(c)) n++;
  return n;
}

function extractFeatures(text: string): number[] {
  const trimmed = text.trim();
  const total = Math.max(countVisible(trimmed), 1);
  const cn = countChinese(trimmed);
  const en = countEnglish(trimmed);

  const first20 = trimmed.slice(0, 20);
  const f20Total = Math.max(countVisible(first20), 1);
  const f20Cn = countChinese(first20);
  const f20En = countEnglish(first20);

  return [
    cn / total,
    en / total,
    f20Cn / f20Total,
    f20En / f20Total,
    Math.min(cn, 100) / 100.0,
    Math.min(en, 100) / 100.0,
    (cn - en) / total,
    cn > 0 ? 1.0 : 0.0,
  ];
}

function sigmoid(x: number): number {
  return 1.0 / (1.0 + Math.exp(-x));
}

export interface LangDetectResult {
  isChinese: boolean;
  probability: number;
}

export function detectChinese(text: string): LangDetectResult {
  const features = extractFeatures(text);
  let score = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) {
    score += WEIGHTS[i]! * features[i]!;
  }
  const prob = sigmoid(score);
  return { isChinese: prob > 0.5, probability: prob };
}

export const LANG_DETECT_MODEL_META = {
  featureNames: [
    "chinese_ratio",
    "english_ratio",
    "first_20_cn_ratio",
    "first_20_en_ratio",
    "cn_count_norm",
    "en_count_norm",
    "cn_dominance",
    "has_chinese",
  ],
  nFeatures: 8,
  cvAccuracy: 0.9858,
  trainAccuracy: 0.9915,
  nSamples: 706,
};
