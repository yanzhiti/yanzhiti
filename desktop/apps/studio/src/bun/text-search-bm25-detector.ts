/**
 * 文本搜索 BM25 参数自适应 — 规则模型
 *
 * 替代 text-search.ts 的固定 BM25_K1=1.5 / BM25_B=0.75 / TAG_WEIGHT=2。
 *
 * 核心思路：不同查询和索引规模下最优 BM25 参数不同：
 * - 短查询 → 高 k1 + 低 b（词频饱和快，长度归一化弱，关键词优先）
 * - 长查询 → 低 k1 + 高 b（词频饱和慢，长度归一化强，长文档优先）
 * - 索引小 → 低 k1（小语料不过度区分）
 * - 索引大 → 标准 k1（大语料需要区分度）
 *
 * 纯函数（零依赖，text-search.ts 是零依赖模块）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_TS_BM25_K1 = 1.5;
export const DEFAULT_TS_BM25_B = 0.75;
export const DEFAULT_TS_TAG_WEIGHT = 2;

export interface TextSearchBm25Params {
  k1: number;
  b: number;
  tagWeight: number;
}

/**
 * 获取自适应 BM25 参数。
 *
 * @param queryLength 查询长度（字符数）
 * @param wordCount 查询词元数
 * @param docCount 索引文档数
 */
export function getTextSearchBm25Params(
  queryLength: number,
  wordCount: number,
  docCount: number,
): TextSearchBm25Params {
  let k1 = DEFAULT_TS_BM25_K1;
  let b = DEFAULT_TS_BM25_B;
  let tagWeight = DEFAULT_TS_TAG_WEIGHT;

  // 短查询（<5字符或1词）→ 关键词优先：高 k1 + 低 b + 高标签权重
  if (queryLength < 5 || wordCount <= 1) {
    k1 = 2.0;
    b = 0.5;
    tagWeight = 2.5;
  }

  // 长查询（>20字符或>10词）→ 长文档优先：低 k1 + 高 b + 低标签权重
  if (queryLength > 20 || wordCount > 10) {
    k1 = 1.2;
    b = 0.9;
    tagWeight = 1.5;
  }

  // 索引小（<50文档）→ 低 k1（小语料不过度区分）
  if (docCount < 50) {
    k1 = Math.min(k1, 1.0);
  }

  // 索引大（>1000文档）→ 标准 k1 + 高标签权重（标签在大语料中更可信）
  if (docCount > 1000) {
    tagWeight = Math.max(tagWeight, 2.5);
  }

  return { k1, b, tagWeight };
}
