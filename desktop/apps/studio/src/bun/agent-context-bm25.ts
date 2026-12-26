/**
 * 上下文 BM25 精选（对齐 Claude Code 的 context relevance scoring）。
 *
 * 问题：当前工具结果按时间序注入，长任务中早期的工具结果可能与当前任务无关，
 * 却占了上下文。用 BM25 对工具结果按与原始目标的相关度排序，低分的不注入。
 *
 * 受保护集合（永不淘汰）：
 * - 任务陈述（第一条用户消息）
 * - 压缩守卫检测到的关键指令（引用 agent-compaction-guard.ts）
 * - 工作台账（agent-working-state.ts 的 renderWorkingState）
 *
 * 开关：AGENT_BM25_CONTEXT_MODE（off / shadow / on），默认 on。
 * - off：不介入（时间序）
 * - shadow：计算分数但不实际重排
 * - on：按 BM25 分数排序工具结果
 *
 * 逃生路径：BM25 计算失败 → fail-open（保持时间序，不阻断）。
 */
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { resolveAutoMode } from "./agent-model-tier";
import { PENDING_BM25_K1, PENDING_BM25_B } from "./agent-scaffold-params";

export type BM25ContextMode = "off" | "shadow" | "on";

export function bm25ContextMode(): BM25ContextMode {
  const raw = resolveAutoMode(getSetting("AGENT_BM25_CONTEXT_MODE"), "on");
  return raw === "shadow" || raw === "on" ? raw : "off";
}

/** BM25 参数（从冻结清单读取，待 A/B 验证后回填）。 */
const K1 = PENDING_BM25_K1;
const B = PENDING_BM25_B;

/** 工具结果条目。 */
export interface ToolResultEntry {
  /** 工具名。 */
  toolName: string;
  /** 结果文本。 */
  text: string;
  /** 原始顺序（时间序）。 */
  index: number;
  /** 是否在受保护集合中（永不淘汰）。 */
  protected: boolean;
  /** 该读取结果对应的文件路径（若有）；用于判断是否为当前点名文件的读取结果。 */
  path?: string;
}

/**
 * 从目标 / todo 清单等文本里提取「点名的文件」——完整路径与 basename 都收。
 * 路径形态：docs/architecture.md、AGENTS.md、D:\repo\src\agent.ts。
 * 只认带常见代码/文档扩展名的 token，避免把普通英文单词误当文件。
 */
export function extractNamedFiles(texts: string[]): Set<string> {
  const out = new Set<string>();
  const fileRe =
    /[A-Za-z0-9_./\\-]+\.(?:ts|tsx|js|jsx|mjs|json|md|py|go|rs|java|kt|c|h|cpp|css|scss|html|xml|yaml|yml|toml|sql|sh|txt|lua|rb|php)\b/gi;
  for (const text of texts) {
    if (typeof text !== "string") continue;
    for (const match of text.match(fileRe) ?? []) {
      out.add(match);
      const normalized = match.replace(/\\/g, "/");
      out.add(normalized);
      const base = normalized.split("/").pop();
      if (base) out.add(base);
    }
  }
  return out;
}

/**
 * 计算「零相关优先丢弃」的 index 集合（原逻辑在 agent.ts 的 transformContext 里）。
 *
 * 豁免：当前 todo / 锚定目标点名的文件，其读取结果即使 BM25 分数为 0 也不进淘汰集
 * —— 软目标（如「学习源码」）与目标字面零重合，但不能因此把刚读的文件结果裁掉。
 * 判定：entry.path 命中点名文件（完整路径或 basename），或正文包含点名文件名兜底。
 */
export function computeLowRelevanceIndices(
  entries: ToolResultEntry[],
  scores: Map<number, number>,
  namedFiles: Set<string>,
): Set<number> {
  const low = new Set<number>();
  const bases = new Set<string>();
  for (const file of namedFiles) bases.add(file.replace(/\\/g, "/").split("/").pop() ?? file);
  for (const entry of entries) {
    if (entry.protected || (scores.get(entry.index) ?? 0) !== 0) continue;
    const p = entry.path?.replace(/\\/g, "/");
    if (p && (namedFiles.has(p) || namedFiles.has(entry.path!) || bases.has(p.split("/").pop() ?? ""))) {
      continue;
    }
    if ([...bases].some((b) => b.length > 3 && entry.text.includes(b))) continue;
    low.add(entry.index);
  }
  return low;
}

/**
 * 计算一条工具结果与查询的 BM25 分数。
 *
 * 简化实现：不建全局 IDF 表，用 query term 在文档中的 TF + 简单 IDF。
 */
function bm25Score(docText: string, queryTerms: string[]): number {
  if (queryTerms.length === 0) return 0;
  const docLower = docText.toLowerCase();
  const docLength = docLower.split(/\s+/).length || 1;
  let score = 0;
  for (const term of queryTerms) {
    const termLower = term.toLowerCase();
    // TF：词项在文档中出现次数
    let tf = 0;
    let idx = 0;
    while ((idx = docLower.indexOf(termLower, idx)) !== -1) {
      tf++;
      idx += termLower.length;
    }
    if (tf === 0) continue;
    // 简化 IDF：log(1 + 1/df)，df = 1（假设每个词项至少出现一次）
    const idf = Math.log(1 + 1);
    // BM25 TF 分量
    const tfComponent = (tf * (K1 + 1)) / (tf + K1 * (1 - B + B * (docLength / 100)));
    score += idf * tfComponent;
  }
  return score;
}

/** 从目标文本提取查询词项（分词 + 去停用词）。 */
function extractQueryTerms(goal: string): string[] {
  const stopWords = new Set([
    "的",
    "了",
    "在",
    "是",
    "我",
    "有",
    "和",
    "就",
    "不",
    "人",
    "都",
    "一",
    "一个",
    "上",
    "也",
    "很",
    "到",
    "说",
    "要",
    "去",
    "你",
    "会",
    "着",
    "没有",
    "看",
    "好",
    "the",
    "a",
    "an",
    "is",
    "are",
    "to",
    "in",
    "on",
    "for",
    "of",
    "with",
    "and",
    "or",
  ]);
  // 中文按字分词（简化），英文按空格分词
  const terms: string[] = [];
  // 英文词
  const enWords = goal.match(/[a-zA-Z_][a-zA-Z0-9_]{2,}/g) ?? [];
  for (const w of enWords) {
    if (!stopWords.has(w.toLowerCase())) terms.push(w);
  }
  // 中文 2-gram
  const cnChars = goal.match(/[\u4e00-\u9fff]+/g) ?? [];
  for (const seg of cnChars) {
    for (let i = 0; i < seg.length - 1; i++) {
      const bi = seg.slice(i, i + 2);
      if (!stopWords.has(bi)) terms.push(bi);
    }
  }
  return terms;
}

/**
 * 对工具结果按 BM25 相关度排序。
 *
 * 输入：工具结果列表（时间序）+ 原始目标。
 * 输出：重排后的列表（受保护集合在前，其余按 BM25 分数降序）。
 *
 * 不淘汰任何条目——只重排顺序（低分的排在后面，更可能被压缩先裁掉）。
 */
export function rankByRelevance(
  results: ToolResultEntry[],
  goal: string,
): { ranked: ToolResultEntry[]; scores: Map<number, number> } {
  try {
    const queryTerms = extractQueryTerms(goal);
    const scores = new Map<number, number>();

    for (const entry of results) {
      if (entry.protected) {
        scores.set(entry.index, Infinity);
      } else {
        scores.set(entry.index, bm25Score(entry.text, queryTerms));
      }
    }

    const ranked = [...results].sort((a, b) => {
      // 受保护的永远在前
      if (a.protected && !b.protected) return -1;
      if (!a.protected && b.protected) return 1;
      // 同为受保护或同为非受保护：按分数降序
      const sa = scores.get(a.index) ?? 0;
      const sb = scores.get(b.index) ?? 0;
      return sb - sa;
    });

    return { ranked, scores };
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.bm25.error",
      message: `BM25 精选失败，fail-open（保持时间序）：${e instanceof Error ? e.message : String(e)}`,
    });
    return { ranked: results, scores: new Map() };
  }
}
