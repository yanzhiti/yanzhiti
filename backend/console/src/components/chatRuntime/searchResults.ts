// ---------------------------------------------------------------------------
// chatRuntime - 聊天内搜索「结果面板」纯逻辑（无 React 依赖，便于单测）
//
// 把已汇总可搜索文本的消息列表，按搜索配置聚合成结果条目：
//   - 每条命中消息一个条目（同 searchMatches 顺序一致）；
//   - 给出该消息内命中次数与首个命中周围的上下文片段（供面板预览）。
// 高亮渲染由 ChatMarkdown.highlightMatch 复用，不在本模块处理。
// ---------------------------------------------------------------------------
import { buildSearchRegex, type SearchHighlight } from "./ChatMarkdown";

export interface SearchResultItem {
  /** 消息 id，与 searchMatches[i] 一一对应，点击可直接定位导航下标。 */
  messageId: string;
  /** 在输入 items 数组中的序号（即消息在列表中的顺序）。 */
  messageIndex: number;
  /** 角色："user" | "assistant"，供面板渲染角色标签。 */
  role: string;
  /** 该消息内的命中次数。 */
  matchCount: number;
  /** 首个命中周围的纯文本上下文（不含高亮标签），供面板预览。 */
  snippet: string;
}

/** 统计文本中按配置命中的次数（结果面板"N 处"）。无有效配置或空文本返回 0。 */
export function countMatches(
  text: string,
  opt: SearchHighlight | null | undefined,
): number {
  const re = buildSearchRegex(opt);
  if (!re || !text) return 0;
  return (text.match(re) || []).length;
}

/**
 * 取首个命中周围的一段上下文（纯文本）。radius 为命中两侧保留字符数。
 * 无命中时返回原文前 2*radius 字符，保证面板始终有可读预览。
 */
export function makeSnippet(
  text: string,
  opt: SearchHighlight | null | undefined,
  radius = 36,
): string {
  if (!text) return "";
  const re = buildSearchRegex(opt);
  if (!re) return text.slice(0, radius * 2);
  const m = re.exec(text);
  if (!m) return text.slice(0, radius * 2);
  const start = Math.max(0, (m.index ?? 0) - radius);
  const end = Math.min(text.length, (m.index ?? 0) + m[0].length + radius);
  let s = text.slice(start, end);
  if (start > 0) s = "\u2026" + s;
  if (end < text.length) s = s + "\u2026";
  return s;
}

/**
 * 把消息列表（已汇总可搜索文本）按搜索配置聚合为结果条目。
 * 仅包含命中消息；顺序与输入一致，故 results[i].messageId === searchMatches[i]。
 */
export function buildSearchResults(
  items: { id: string; role: string; text: string }[],
  opt: SearchHighlight,
): SearchResultItem[] {
  const re = buildSearchRegex(opt);
  if (!re) return [];
  const out: SearchResultItem[] = [];
  items.forEach((it, index) => {
    if (!it.text) return;
    const count = countMatches(it.text, opt);
    if (count === 0) return;
    out.push({
      messageId: it.id,
      messageIndex: index,
      role: it.role,
      matchCount: count,
      snippet: makeSnippet(it.text, opt),
    });
  });
  return out;
}

/**
 * 在 [0, total) 内按 dir 循环步进（用于命中导航：上/下一条）。
 * total <= 0 时返回 0；对越界 current 亦能安全归一。
 */
export function stepIndex(
  current: number,
  total: number,
  dir: 1 | -1 = 1,
): number {
  if (total <= 0) return 0;
  const c = Number.isFinite(current) ? current : 0;
  return (((c + dir) % total) + total) % total;
}
