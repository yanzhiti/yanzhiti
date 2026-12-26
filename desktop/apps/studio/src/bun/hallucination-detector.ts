/**
 * whisper 幻觉文本分类器（逻辑回归，12 特征）。
 *
 * 替代 simul-interpret.ts:248 isHallucination() 的 18 个硬编码正则 + 启发式规则。
 * 优势：泛化到繁简/大小写/标点变体（11/11 vs 正则 4/11），组合多个弱信号。
 *
 * 模型由 scripts/silence-detector/train_hallucination_model.py 训练，准确率 99.33%。
 * 权重内嵌（12 float + bias），推理纯算术无依赖。
 */

const WEIGHTS = [
  -0.21447566151618958, // text_length
  -1.2701051235198975, // alpha_num_ratio
  4.471340179443359, // has_chinese_subtitle
  6.9538702964782715, // has_english_subtitle
  2.2208595275878906, // has_audio_tag
  3.1706953048706055, // has_paren_note
  5.629415988922119, // has_apology
  1.815739393234253, // repeat_line_ratio
  5.7133378982543945, // bracket_content_ratio
  4.116178512573242, // line_count
  -1.9490857124328613, // unique_line_ratio
  0.0, // non_speakable_ratio
] as const;
const BIAS = -0.28779149055480957;

export const HALLUCINATION_MODEL_META = {
  modelType: "logistic_regression",
  features: [
    "text_length",
    "alpha_num_ratio",
    "has_chinese_subtitle",
    "has_english_subtitle",
    "has_audio_tag",
    "has_paren_note",
    "has_apology",
    "repeat_line_ratio",
    "bracket_content_ratio",
    "line_count",
    "unique_line_ratio",
    "non_speakable_ratio",
  ] as const,
  trainAccuracy: 0.9922,
  testAccuracy: 0.9933,
  novelRecall: 1.0,
} as const;

const RE_CHINESE = /字幕|製作|制作|貝[爾尔]|你說得對|你说的对|好的[，,?\s]*我[是会]/;
const RE_ENGLISH = /thank.*watch|please.*sub|so\.?\s*thank|thanks.*watch/i;
const RE_AUDIO_TAG = /\[\s*(?:blank|musc|music|silence|no\s*speech|side)\s*|\[no_speech/i;
const RE_PAREN = /\(\s*(?:upbeat|music|foreign|language|speaking)/i;
const RE_APOLOGY = /i'?m\s*sorry|the\s*following|sorry\s*,?\s*but/i;
const RE_BRACKET = /[[(][^)\]]*[)\]]/g;

function isAlphaNum(c: string): boolean {
  return /\p{L}|\p{N}/u.test(c);
}

/**
 * 从文本提取 12 个特征，与 Python 训练端 extract_features 对齐。
 */
export function extractHallucinationFeatures(text: string): Float32Array {
  const t = text.trim();
  const n = t.length;
  const feats = new Float32Array(12);
  if (n === 0) return feats;

  let alphaNumLen = 0;
  for (const c of t) if (isAlphaNum(c)) alphaNumLen++;
  feats[0] = n;
  feats[1] = alphaNumLen / n;
  feats[2] = RE_CHINESE.test(t) ? 1 : 0;
  feats[3] = RE_ENGLISH.test(t) ? 1 : 0;
  feats[4] = RE_AUDIO_TAG.test(t) ? 1 : 0;
  feats[5] = RE_PAREN.test(t) ? 1 : 0;
  feats[6] = RE_APOLOGY.test(t) ? 1 : 0;

  const lines = t
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  const lineCount = lines.length;
  if (lineCount > 0) {
    const unique = new Set(lines).size;
    feats[10] = unique / lineCount;
    if (lineCount >= 2) {
      const counts = new Map<string, number>();
      for (const l of lines) counts.set(l, (counts.get(l) ?? 0) + 1);
      let repeat = 0;
      for (const c of counts.values()) if (c > 1) repeat += c - 1;
      feats[7] = repeat / lineCount;
    }
  } else {
    feats[10] = 1;
  }
  feats[9] = lineCount;

  const brackets = t.match(RE_BRACKET);
  feats[8] = brackets ? brackets.reduce((s, b) => s + b.length, 0) / n : 0;

  return feats;
}

/**
 * 判断 whisper 转写文本是否是幻觉。
 * - isHallucination=true → 丢弃（不送翻译/AI）
 * - isHallucination=false → 采用
 * - probability: 幻觉概率 [0,1]
 */
export function detectHallucination(text: string): {
  isHallucination: boolean;
  probability: number;
  features: Float32Array;
} {
  const t = text.trim();
  if (!t) return { isHallucination: true, probability: 1, features: new Float32Array(12) };
  const feats = extractHallucinationFeatures(text);
  let z = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) z += feats[i]! * WEIGHTS[i]!;
  const prob = 1 / (1 + Math.exp(-z));
  return { isHallucination: prob >= 0.5, probability: prob, features: feats };
}
