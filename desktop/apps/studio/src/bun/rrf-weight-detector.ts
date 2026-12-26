/**
 * KB RRF 融合权重模型 — 逻辑回归（8特征→3类，softmax）
 *
 * 替代 knowledge.ts:973 的等权 RRF 融合：
 *   rrf(chunk) = 1/(K+rank_kw) + 1/(K+rank_vec)
 * 改为动态加权：
 *   r: rrf(chunk) = w_kw * 1/(K+rank_kw) + w_vec * 1/(K+rank_vec)
 *
 * 三类输出：
 *   0 = 偏关键词路 (w_kw=0.7, w_vec=0.3) — 短查询、精确匹配
 *   1 = 均衡 (w_kw=0.5, w_vec=0.5) — 中等查询
 *   2 = 偏向量路 (w_kw=0.3, w_vec=0.7) — 长查询、语义匹配
 *
 * 训练: scripts/silence-detector/train_rrf_weight_model.py
 * 准确率: 80.20% (5折CV 79.85%)
 */

const WEIGHTS = [
  [
    -1.8698744566513548, 1.334187999492628, -1.8345952673506312, -3.383205929833781,
    -0.15765497541692716, 0.1824152827804773, -3.812061769208326, 0.8092886746457303,
  ],
  [
    -0.8724114995996253, 0.2486457445030107, -0.29616826115210304, -0.5140490955729329,
    0.8156526703381384, -0.12993133520422442, 0.5622389673025264, -0.7052589411932334,
  ],
  [
    2.7422859562509805, -1.58283374399564, 2.130763528502732, 3.897255025406707, -0.657997694921211,
    -0.05248394757625208, 3.249822801905799, -0.10402973345250205,
  ],
];
const INTERCEPTS = [4.864409143781593, 1.324559348677581, -6.1889684924591535];

const CLASS_WEIGHTS = [
  { kw: 0.7, vec: 0.3 },
  { kw: 0.5, vec: 0.5 },
  { kw: 0.3, vec: 0.7 },
];

function extractFeatures(
  queryLength: number,
  keywordHitCount: number,
  vectorHitCount: number,
  hasVector: boolean,
  overlapRatio: number,
  queryHasChinese: boolean,
  queryWordCount: number,
  hitCountDiff: number,
): number[] {
  return [
    Math.min(queryLength, 100) / 100.0,
    Math.min(keywordHitCount, 50) / 50.0,
    Math.min(vectorHitCount, 50) / 50.0,
    hasVector ? 1.0 : 0.0,
    overlapRatio,
    queryHasChinese ? 1.0 : 0.0,
    Math.min(queryWordCount, 20) / 20.0,
    hitCountDiff,
  ];
}

function softmax(logits: number[]): number[] {
  const maxLogit = Math.max(...logits);
  const exps = logits.map((l) => Math.exp(l - maxLogit));
  const sum = exps.reduce((a, b) => a + b, 0);
  return exps.map((e) => e / sum);
}

export interface RrfWeightResult {
  /** 预测类别 0=偏关键词 1=均衡 2=偏向量。 */
  classId: number;
  /** 关键词路权重。 */
  kwWeight: number;
  /** 向量路权重。 */
  vecWeight: number;
  /** 三类概率。 */
  probabilities: [number, number, number];
}

/**
 * 用 ML 模型预测 RRF 融合的两路权重。
 *
 * @param queryLength 查询文本长度（字符数）
 * @param keywordHitCount 关键词路命中数
 * @param vectorHitCount 向量路命中数
 * @param hasVector 是否有向量路
 * @param overlapRatio 两路重叠率（双路命中/max(两路命中)）
 * @param queryHasChinese 查询是否含中文
 * @param queryWordCount 查询词数
 * @param hitCountDiff 命中数差异（abs(kw-vec)/max(kw,vec,1)）
 */
export function predictRrfWeights(
  queryLength: number,
  keywordHitCount: number,
  vectorHitCount: number,
  hasVector: boolean,
  overlapRatio: number,
  queryHasChinese: boolean,
  queryWordCount: number,
  hitCountDiff: number,
): RrfWeightResult {
  const features = extractFeatures(
    queryLength,
    keywordHitCount,
    vectorHitCount,
    hasVector,
    overlapRatio,
    queryHasChinese,
    queryWordCount,
    hitCountDiff,
  );

  const logits = [0, 1, 2].map((c) => {
    let logit = INTERCEPTS[c]!;
    for (let i = 0; i < features.length; i++) {
      logit += WEIGHTS[c]![i]! * features[i]!;
    }
    return logit;
  });

  const probs = softmax(logits);
  const classId = probs.indexOf(Math.max(...probs));
  const w = CLASS_WEIGHTS[classId]!;

  return {
    classId,
    kwWeight: w.kw,
    vecWeight: w.vec,
    probabilities: [probs[0]!, probs[1]!, probs[2]!],
  };
}

export const RRF_WEIGHT_MODEL_META = {
  featureNames: [
    "query_length_norm",
    "keyword_hit_norm",
    "vector_hit_norm",
    "has_vector",
    "overlap_ratio",
    "has_chinese",
    "word_count_norm",
    "hit_diff",
  ],
  nFeatures: 8,
  nClasses: 3,
  cvAccuracy: 0.7985,
  trainAccuracy: 0.802,
  nSamples: 2000,
};
