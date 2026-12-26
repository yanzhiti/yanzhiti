/**
 * 翻译输出质量评估小模型（逻辑回归，8 特征）。
 *
 * 同传翻译质量不稳定：输出可能过长/过短、数字丢失、源文本泄漏、重复词等。
 * 自动评估输出质量，低质量时 logEvent + 推前端提示（可触发重试）。
 *
 * 模型由 scripts/silence-detector/train_quality_model.py 训练，准确率 85%。
 * 权重内嵌（8 float + bias），推理纯算术无依赖。
 */

const WEIGHTS = [
  -0.3692000210285187, // length_ratio
  -1.8366724252700806, // digit_consistency
  0.3370051681995392, // punctuation_preserve
  -3.7268929481506348, // has_source_leak
  9.622160911560059, // target_repeat_ratio
  4.746937274932861, // source_cjk_ratio
  7.1771440505981445, // target_cjk_ratio
  -6.47125244140625, // cjk_shift_ratio
] as const;
const BIAS = 2.7590413093566895;

const FEATURE_NAMES = [
  "length_ratio",
  "digit_consistency",
  "punctuation_preserve",
  "has_source_leak",
  "target_repeat_ratio",
  "source_cjk_ratio",
  "target_cjk_ratio",
  "cjk_shift_ratio",
] as const;

export const QUALITY_MODEL_META = {
  modelType: "logistic_regression",
  features: FEATURE_NAMES,
  trainAccuracy: 0.874,
  testAccuracy: 0.85,
} as const;

function isPunct(c: string): boolean {
  const cp = c.codePointAt(0) ?? 0;
  const cat = ["Pc", "Pd", "Pe", "Pf", "Pi", "Po", "Ps"];
  return cat.includes(categoryOf(cp));
}

function categoryOf(cp: number): string {
  if (
    (cp >= 0x21 && cp <= 0x2f) ||
    (cp >= 0x3a && cp <= 0x40) ||
    (cp >= 0x5b && cp <= 0x60) ||
    (cp >= 0x7b && cp <= 0x7e)
  )
    return "Po";
  if (cp >= 0x3000 && cp <= 0x303f) return "Po";
  if (cp >= 0xff00 && cp <= 0xffef) return "Po";
  return "Other";
}

const RE_DIGITS = /\d+/g;
const RE_CJK = /[\u4e00-\u9fff\u3400-\u4dbf]/g;

/**
 * 从源/目标文本对比提取 8 个特征，与 Python 训练端对齐。
 */
export function extractQualityFeatures(source: string, target: string): Float32Array {
  const s = source.trim();
  const t = target.trim();
  const sn = s.length;
  const tn = t.length;
  const feats = new Float32Array(8);
  if (sn === 0 || tn === 0) return feats;

  feats[0] = tn / sn;

  const sDigits = new Set(s.match(RE_DIGITS) ?? []);
  if (sDigits.size > 0) {
    const tDigits = new Set(t.match(RE_DIGITS) ?? []);
    let preserved = 0;
    for (const d of sDigits) if (tDigits.has(d)) preserved++;
    feats[1] = preserved / sDigits.size;
  } else {
    feats[1] = 1;
  }

  const sPuncts = new Set([...s].filter(isPunct));
  if (sPuncts.size > 0) {
    const tPuncts = new Set([...t].filter(isPunct));
    let preserved = 0;
    for (const p of sPuncts) if (tPuncts.has(p)) preserved++;
    feats[2] = preserved / sPuncts.size;
  } else {
    feats[2] = 1;
  }

  const sCjkMatches = s.match(RE_CJK) ?? [];
  const tCjkMatches = t.match(RE_CJK) ?? [];
  const sCjkRatio = sCjkMatches.length / sn;
  const tCjkRatio = tCjkMatches.length / tn;
  feats[5] = sCjkRatio;
  feats[6] = tCjkRatio;
  feats[7] = Math.abs(sCjkRatio - tCjkRatio);

  if (sCjkRatio > 0.3 && tCjkRatio > 0.2) feats[3] = 1;
  else if (sCjkRatio < 0.1 && tCjkRatio > 0.15) feats[3] = 1;

  const words = t.split(/\s+/).filter(Boolean);
  if (words.length >= 3) {
    const counts = new Map<string, number>();
    for (const w of words) counts.set(w, (counts.get(w) ?? 0) + 1);
    let repeat = 0;
    for (const c of counts.values()) if (c > 1) repeat += c - 1;
    feats[4] = repeat / words.length;
  } else if (tn >= 4) {
    const grams: string[] = [];
    for (let i = 0; i < tn - 1; i++) grams.push(t.slice(i, i + 2));
    const counts = new Map<string, number>();
    for (const g of grams) counts.set(g, (counts.get(g) ?? 0) + 1);
    let repeat = 0;
    for (const c of counts.values()) if (c > 1) repeat += c - 1;
    feats[4] = repeat / grams.length;
  }

  return feats;
}

/**
 * 评估翻译质量。返回 { isPoorQuality, probability, features }。
 * - isPoorQuality=true → 质量差（建议重试/标记/推前端提示）
 * - isPoorQuality=false → 合格
 */
export function assessQuality(
  source: string,
  target: string,
): {
  isPoorQuality: boolean;
  probability: number;
  features: Float32Array;
} {
  const s = source.trim();
  const t = target.trim();
  if (!s || !t) return { isPoorQuality: true, probability: 1, features: new Float32Array(8) };
  const feats = extractQualityFeatures(source, target);
  let z = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) z += feats[i]! * WEIGHTS[i]!;
  const prob = 1 / (1 + Math.exp(-z));
  return { isPoorQuality: prob >= 0.5, probability: prob, features: feats };
}
