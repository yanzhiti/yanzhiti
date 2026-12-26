/**
 * BM25 检索策略选择模型 — 逻辑回归（8特征→3类，softmax）
 *
 * 替代 kb-index.ts:26-29 的固定 BM25 参数：
 *   BM25_K1 = 1.5, BM25_B = 0.75, HEADING_WEIGHT = 1.5
 *
 * 3种策略：
 *   0: 标准（k1=1.5, b=0.75, hw=1.5）— 中等长度查询
 *   1: 关键词优先（k1=2.0, b=0.5, hw=2.0）— 短查询，提高词频饱和度和标题权重
 *   2: 长文档优先（k1=1.2, b=0.9, hw=1.0）— 长查询，降低词频饱和度，提高长度归一化
 *
 * 训练: scripts/silence-detector/train_bm25_strategy_model.py
 * 准确率: 93.39% (5折CV 93.54%)
 */

const WEIGHTS = [
  [
    0.6693395347040165, -2.202400981573084, -0.5259360279545919, -0.36928109057724,
    -0.3924190817334266, -1.6906508714422896, 0.5122235451035814, -2.257594867487319,
  ],
  [
    -3.5556328134059605, -3.9272421352987132, -0.703076730243053, 0.709335846299894,
    -0.15399318094689288, 2.496509000097843, -0.2548078742246759, 3.943466259740994,
  ],
  [
    2.8862932787019484, 6.129643116871802, 1.2290127581976484, -0.34005475572265587,
    0.5464122626803196, -0.8058581286555448, -0.2574156708789046, -1.6858713922536708,
  ],
];
const BIAS = [3.8312205114147018, -1.248840961799257, -2.5823795496154225];

const CN_RE = /[\u4e00-\u9fff]/;
const CN_CHARS_RE = /[\u4e00-\u9fff]/g;
const EN_WORDS_RE = /[A-Za-z0-9]+/g;
const SPACE_WORDS_RE = /\S+/g;

function extractFeatures(query: string): number[] {
  const q = query.trim();
  const hasChinese = CN_RE.test(q);
  let wordCount: number;
  let avgWordLen: number;
  let shortRatio: number;
  let uniqueRatio: number;

  if (hasChinese) {
    const cnChars = (q.match(CN_CHARS_RE) ?? []).length;
    const enWords = q.match(EN_WORDS_RE) ?? [];
    wordCount = cnChars + enWords.length;
    avgWordLen = 2.0;
    shortRatio = wordCount <= 4 ? 1.0 : 0.0;
    const uniqueChars = new Set(q.match(CN_CHARS_RE) ?? []).size;
    uniqueRatio = wordCount > 0 ? uniqueChars / wordCount : 1.0;
  } else {
    const words = q.match(SPACE_WORDS_RE) ?? [];
    wordCount = words.length;
    avgWordLen = words.length > 0 ? words.reduce((s, w) => s + w.length, 0) / words.length : 0;
    const shortWords = words.filter((w) => w.length <= 2).length;
    shortRatio = words.length > 0 ? shortWords / words.length : 0;
    uniqueRatio = words.length > 0 ? new Set(words).size / words.length : 1.0;
  }

  return [
    Math.min(q.length, 200) / 200.0,
    Math.min(wordCount, 30) / 30.0,
    hasChinese ? 1.0 : 0.0,
    Math.min(avgWordLen, 10) / 10.0,
    q.includes("?") || q.includes("？") ? 1.0 : 0.0,
    shortRatio,
    /["'""'']/.test(q) ? 1.0 : 0.0,
    uniqueRatio,
  ];
}

function softmax(z: number[]): number[] {
  const maxZ = Math.max(...z);
  const exps = z.map((zi) => Math.exp(zi - maxZ));
  const sum = exps.reduce((a, b) => a + b, 0);
  return exps.map((ei) => ei / sum);
}

export type Bm25Strategy = {
  strategy: 0 | 1 | 2;
  k1: number;
  b: number;
  headingWeight: number;
  prob: number;
};

const STRATEGY_PARAMS = [
  { k1: 1.5, b: 0.75, hw: 1.5 },
  { k1: 2.0, b: 0.5, hw: 2.0 },
  { k1: 1.2, b: 0.9, hw: 1.0 },
];

/**
 * 根据查询特征选择 BM25 参数策略。
 *
 * @param query 查询文本
 * @returns { strategy, k1, b, headingWeight, prob }
 */
export function predictBm25Strategy(query: string): Bm25Strategy {
  const features = extractFeatures(query);
  const z = BIAS.map((bi, c) => {
    let zi = bi;
    for (let i = 0; i < features.length; i++) {
      zi += WEIGHTS[c]![i]! * features[i]!;
    }
    return zi;
  });
  const probs = softmax(z);
  let bestCls = 0;
  for (let c = 1; c < 3; c++) {
    if (probs[c]! > probs[bestCls]!) bestCls = c;
  }
  const params = STRATEGY_PARAMS[bestCls]!;
  return {
    strategy: bestCls as 0 | 1 | 2,
    k1: params.k1,
    b: params.b,
    headingWeight: params.hw,
    prob: probs[bestCls]!,
  };
}
