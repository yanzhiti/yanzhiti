/**
 * 语义相关性预筛（对齐 LSA "先廉价找相关再做昂贵注意力"的思想）。
 *
 * 为什么需要：现有压缩流水线按**结构性**规则去重（pruneSupersededReads 按路径覆盖）
 * 和**位置性**规则裁剪（compactMessages 从尾部保留）。两者都不考虑"这条历史与当前
 * 任务是否语义相关"。在长会话中，Agent 可能探索了多个方向、读了多个文件，其中只有
 * 一部分与当前步骤真正相关——先把这些不相关的识别出来，让 compactMessages 优先裁它们，
 * 就能让有限的上下文预算花在与任务相关的信息上。
 *
 * 怎么做：用轻量的词袋余弦相似度（不调模型、不调 embedding API），把最近一条 user
 * 消息作为"当前任务锚点"，给每条历史消息打一个 0..1 的相关性分数。分数低于阈值的
 * 消息被标记为"低相关"，compactMessages 优先从这些消息开始裁。
 *
 * 为什么不用真正的 embedding：调 embedding API 有网络延迟 + 可能失败（推理服务没起 /
 * 没加载嵌入模型），而压缩流水线在请求前的关键路径上——不能引入可能挂住的异步调用。
 * 词袋余弦是 O(n·m)（n=消息数, m=词表大小），纯 CPU、零依赖、确定性，作为预筛足够。
 *
 * 与 LSA 的对应关系：
 * - LSA 的索引器：在 KV 空间做语义聚类筛选 → 本模块在文本空间做词袋相似度筛选
 * - LSA 的"先粗筛再精算"：先识别低相关消息 → 再让 compactMessages 按相关性优先级裁剪
 * - 复杂度：词袋构建 O(n·m) + 余弦打分 O(n·m) = O(n·m)，远低于注意力 O(n²)
 */
import { estimateTokens } from "../shared/token-estimate";
import { stripInjectedProfilePrefix } from "../shared/profile-prefix";

/** 消息的最小形状（与 agent-compaction 的 RoughMessage 同构）。 */
type SemanticMessage = { role?: string; content?: unknown };

/** 提取消息的纯文本内容（content 可能是 string / array of parts）。 */
function messageText(message: SemanticMessage): string {
  const content = message.content;
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((part) => {
        if (part == null) return "";
        if (typeof part === "string") return part;
        if (typeof part === "object" && "text" in part && typeof part.text === "string")
          return part.text;
        return "";
      })
      .join(" ");
  }
  return "";
}

/** 读消息正文；历史 user 消息若带编排层画像前缀，剥掉再用（避免旧任务当锚点）。 */
function cleanText(message: SemanticMessage): string {
  const raw = messageText(message);
  const stripped = stripInjectedProfilePrefix(raw).trim();
  return stripped || raw;
}

/** 分词：小写 + 按非字母数字拆分，去掉空串和单字符词。 */
function tokenize(text: string): Map<string, number> {
  const tokens = text
    .toLowerCase()
    .split(/[^a-z0-9\u4e00-\u9fff]+/)
    .filter((t) => t.length > 1);
  const freq = new Map<string, number>();
  for (const token of tokens) {
    freq.set(token, (freq.get(token) ?? 0) + 1);
  }
  return freq;
}

/** 词袋余弦相似度。 */
function cosineSimilarity(a: Map<string, number>, b: Map<string, number>): number {
  let dot = 0;
  // 遍历较小的 map 省时间
  const [small, large] = a.size < b.size ? [a, b] : [b, a];
  for (const [key, val] of small) {
    const other = large.get(key);
    if (other !== undefined) dot += val * other;
  }
  if (dot === 0) return 0;
  let normA = 0;
  for (const val of a.values()) normA += val * val;
  let normB = 0;
  for (const val of b.values()) normB += val * val;
  if (normA === 0 || normB === 0) return 0;
  return dot / (Math.sqrt(normA) * Math.sqrt(normB));
}

/** 预筛结果：每条消息的相关性分数 + 低相关标记。 */
export type SemanticRelevanceResult = {
  /** 每条消息的相关性分数 0..1（与锚点的余弦相似度）。 */
  scores: number[];
  /** 被标记为低相关的消息索引集合。 */
  lowRelevanceIndices: Set<number>;
  /** 锚点消息的索引（-1 = 没找到合适的锚点，未做预筛）。 */
  anchorIndex: number;
};

/** 默认低相关阈值：余弦相似度低于此值的消息被标记为低相关。 */
export const DEFAULT_RELEVANCE_THRESHOLD = 0.05;

/**
 * 对消息列表做语义相关性预筛。
 *
 * @param messages 消息列表
 * @param threshold 低相关阈值（0..1），低于此值的标记为低相关
 * @param anchorFromIndex 锚点搜索起始位置（默认从后往前找最近的 user 消息）
 * @returns 预筛结果
 */
export function semanticRelevancePrescreen<T extends SemanticMessage>(
  messages: T[],
  threshold: number = DEFAULT_RELEVANCE_THRESHOLD,
): SemanticRelevanceResult {
  const n = messages.length;
  if (n < 5) {
    return { scores: new Array(n).fill(1), lowRelevanceIndices: new Set(), anchorIndex: -1 };
  }

  // 从后往前找最近的 user 消息作为锚点（当前任务/指令）
  let anchorIndex = -1;
  for (let i = n - 1; i >= 0; i--) {
    if (messages[i]?.role === "user") {
      anchorIndex = i;
      break;
    }
  }
  if (anchorIndex < 0) {
    return { scores: new Array(n).fill(1), lowRelevanceIndices: new Set(), anchorIndex: -1 };
  }

  const anchorText = cleanText(messages[anchorIndex]!);
  if (estimateTokens(anchorText) < 5) {
    return { scores: new Array(n).fill(1), lowRelevanceIndices: new Set(), anchorIndex: -1 };
  }
  const anchorTokens = tokenize(anchorText);
  if (anchorTokens.size === 0) {
    return { scores: new Array(n).fill(1), lowRelevanceIndices: new Set(), anchorIndex: -1 };
  }

  const scores: number[] = new Array(n).fill(1);
  const lowRelevanceIndices = new Set<number>();

  for (let i = 0; i < n; i++) {
    if (i === anchorIndex) {
      scores[i] = 1;
      continue;
    }
    // assistant 消息（模型推理）和 user 消息都参与打分；工具结果也打分
    const text = cleanText(messages[i]!);
    if (estimateTokens(text) < 5) {
      scores[i] = 1; // 太短的消息不标记低相关
      continue;
    }
    const tokens = tokenize(text);
    if (tokens.size === 0) {
      scores[i] = 1;
      continue;
    }
    const sim = cosineSimilarity(anchorTokens, tokens);
    scores[i] = sim;
    if (sim < threshold) {
      lowRelevanceIndices.add(i);
    }
  }

  return { scores, lowRelevanceIndices, anchorIndex };
}

/**
 * 按语义相关性重排消息的裁剪优先级。
 *
 * compactMessages 默认从**最老**的消息开始裁。这个函数返回一个"裁剪优先级"数组：
 * 低相关的消息优先级高（先裁），高相关的优先级低（后裁）。compactMessages 仍按
 * 从尾到头的顺序保留，但在同等条件下优先保留高相关的消息。
 *
 * 实际集成方式：返回低相关消息的索引集合，compactMessages 在裁剪时优先裁这些。
 * 因为 compactMessages 是从尾部保留的，低相关的消息如果在保留区中间，会被优先
 * 替换为占位——但这个改动需要侵入 compactMessages 内部，这里先只提供预筛数据，
 * 由调用方（makeContextTransform）决定怎么用。
 */
export function rankByRelevance<T extends SemanticMessage>(
  messages: T[],
  threshold: number = DEFAULT_RELEVANCE_THRESHOLD,
): SemanticRelevanceResult {
  return semanticRelevancePrescreen(messages, threshold);
}
