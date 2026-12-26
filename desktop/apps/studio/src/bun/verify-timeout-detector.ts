/**
 * 模型86：答案校验超时自适应。
 *
 * 原固定常量 VERIFY_TIMEOUT_MS = 90_000（90 秒）对一切场景一视同仁。
 * 但校验耗时取决于：句子越多判定越慢、证据越长输入越大、本地模型推理慢于云端。
 *
 * 规则：
 * - 基础 60s + 每句 2s + 每 1KB 证据 4s
 * - 云端模型 ×0.6（API 快，瓶颈在网络而非推理）
 * - 夹紧 [45s, 240s]
 */
export interface VerifyTimeoutFeatures {
  /** 待核查的断言句数（splitSentences 的结果）。 */
  sentenceCount: number;
  /** 证据文本字符数。 */
  evidenceChars: number;
  /** 是否本地推理（apiRoot 指向 127.0.0.1 / localhost）。 */
  isLocal: boolean;
}

const BASE_MS = 60_000;
const PER_SENTENCE_MS = 2_000;
const PER_EVIDENCE_KB_MS = 4_000;
const CLOUD_FACTOR = 0.6;
const MIN_MS = 45_000;
const MAX_MS = 240_000;

export function detectVerifyTimeout(features: VerifyTimeoutFeatures): number {
  const evidenceKb = features.evidenceChars / 1024;
  let timeout =
    BASE_MS + features.sentenceCount * PER_SENTENCE_MS + evidenceKb * PER_EVIDENCE_KB_MS;
  if (!features.isLocal) {
    timeout = Math.round(timeout * CLOUD_FACTOR);
  }
  return Math.max(MIN_MS, Math.min(MAX_MS, Math.round(timeout)));
}
