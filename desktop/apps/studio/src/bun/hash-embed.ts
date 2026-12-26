/**
 * 零依赖确定性嵌入：字符 n-gram 哈希（hashing trick）。
 *
 * 移植自 XINGZIERAI 的 `memory/vector_store.py`。它解决的问题很具体：
 * **没有配嵌入模型（或本地推理服务没加载嵌入模型）时，记忆检索就只剩关键词**，
 * 于是"用户喜欢简洁的回复"和"回复简短些"这种改写过的同义句永远召回不到。
 * 这个通道用字符二/三元组做哈希嵌入，不需要模型、不需要网络、不需要分词库，
 * 结果完全确定（同一句话每次都一样，重启后也一样）。
 *
 * 定位是**降级通道**，不是替代品：配了嵌入模型就走真实句向量（`embeddings.ts`），
 * 只有没有时才用这里的向量。两者都存进 `memories.embedding`，
 * 靠 `embedding_model` 列区分（`HASH_EMBED_MODEL`），检索时按维度自动兼容。
 *
 * 对中文友好是选它的关键原因：按**字**切分 n-gram，不依赖分词器，
 * 中英文行为一致；相对地，它只认字面重叠，不认语义（"汽车"和"轿车"不会靠近）。
 */
import { createHash } from "node:crypto";

/** 向量维度：256 维 × 4 字节 = 1KB/条，千级记忆库全量暴力扫描仍在毫秒级。 */
export const HASH_EMBED_DIM = 256;
/** 写进 `memories.embedding_model` 的标记：看到它就说明这条向量是本模块生成的。 */
export const HASH_EMBED_MODEL = "hash-ngram-256";

const NGRAM_SIZES = [2, 3] as const;

/** 归一化：小写 + 去空白（与 Python 版 `re.sub(r"\s+", "", text.lower())` 对齐）。 */
function normalizeText(text: string): string {
  return text.toLowerCase().replace(/\s+/g, "");
}

/**
 * 生成哈希向量（L2 归一化，两个向量点积即余弦）。
 *
 * 关于哈希取位：Python 原实现是 `int(md5_hex, 16) % dim`（128 bit 全量）。
 * JS 没有安全的 128 位整数，这里取**前 8 位十六进制**（32 bit）再取模 ——
 * MD5 的每一位都均匀，取前 8 位对 256 维的分桶均匀性没有可观测差异，
 * 但换成 `parseInt(整个 32 位 hex, 16)` 会溢出成浮点，分桶直接失真。
 */
export function hashEmbed(text: string, dim: number = HASH_EMBED_DIM): Float32Array {
  const vec = new Float32Array(dim);
  const norm = normalizeText(text ?? "");
  if (!norm) return vec;
  for (const n of NGRAM_SIZES) {
    if (norm.length < n) {
      if (norm) bump(vec, norm, dim);
      continue;
    }
    for (let i = 0; i + n <= norm.length; i++) {
      bump(vec, norm.slice(i, i + n), dim);
    }
  }
  let sumSquares = 0;
  for (let i = 0; i < dim; i++) sumSquares += vec[i]! * vec[i]!;
  const norm2 = Math.sqrt(sumSquares);
  if (norm2 > 0) for (let i = 0; i < dim; i++) vec[i] = vec[i]! / norm2;
  return vec;
}

function bump(vec: Float32Array, gram: string, dim: number): void {
  const hex = createHash("md5").update(gram, "utf8").digest("hex");
  const idx = parseInt(hex.slice(0, 8), 16) % dim;
  vec[idx] = (vec[idx] ?? 0) + 1;
}

/** 余弦相似度（向量已归一化时退化为点积，维度不同直接判 0 —— 不同模型的向量不可比）。 */
export function hashCosine(a: Float32Array, b: Float32Array): number {
  if (a.length !== b.length) return 0;
  let dot = 0;
  for (let i = 0; i < a.length; i++) dot += a[i]! * b[i]!;
  return dot;
}
