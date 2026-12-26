/**
 * 去退化检测 —— YANZHITI07 `archive.py::detect_regression` 的 TS 移植并升级为硬判定。
 *
 * 核心：新代码与磁盘旧版的行级 Jaccard 相似度 ≥ 0.85 且方向可疑时，
 * 判定为"换汤不换药"的伪改进（典型：把已采纳的查表改回 switch）。
 * 指纹不含行号，避免无关编辑造成行号漂移误判。
 */
export interface RegressionVerdict {
  regression: boolean;
  similarity: number;
  reason: string;
}

/** 去掉空行与纯注释行，返回归一化的代码行集合。 */
function normalizeLines(code: string): string[] {
  return code
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l.length > 0 && !l.startsWith("//") && !l.startsWith("/*") && !l.startsWith("*"));
}

/** 行级 Jaccard 相似度。 */
export function codeSimilarity(a: string, b: string): number {
  const la = normalizeLines(a);
  const lb = normalizeLines(b);
  if (la.length === 0 && lb.length === 0) return 1;
  const setB = new Set(lb);
  const setA = new Set(la);
  let inter = 0;
  for (const line of setA) if (setB.has(line)) inter += 1;
  const union = new Set([...setA, ...setB]).size;
  return union === 0 ? 0 : inter / union;
}

/** 被禁的"倒退模式"：新代码里出现 switch/case 长分支而旧代码没有。 */
const REGRESSIVE_PATTERNS: Array<[RegExp, RegExp]> = [
  [/\bswitch\s*\(/g, /\bswitch\s*\(/g], // 新有 switch 且旧无
];

function countMatches(code: string, re: RegExp): number {
  return (code.match(re) ?? []).length;
}

/**
 * 判定回归：高相似度 + 引入被禁模式 → regression。
 * 只拦"新引入"的模式，存量 switch 不算。
 */
export function detectRegression(
  before: string,
  after: string,
  similarityThreshold = 0.85,
): RegressionVerdict {
  const similarity = codeSimilarity(before, after);
  for (const [newPattern, oldPattern] of REGRESSIVE_PATTERNS) {
    const oldCount = countMatches(before, new RegExp(oldPattern.source, oldPattern.flags));
    const newCount = countMatches(after, new RegExp(newPattern.source, newPattern.flags));
    if (newCount > oldCount && similarity >= similarityThreshold) {
      return {
        regression: true,
        similarity,
        reason: `疑似倒退：新引入 ${newCount - oldCount} 个 switch 分支，且与旧版相似度 ${similarity.toFixed(2)}（查表改回分支链）`,
      };
    }
  }
  return { regression: false, similarity, reason: "无倒退特征" };
}
