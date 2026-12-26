/**
 * 会话内划词引用：选区提取 + Markdown 引用块格式化。
 *
 * 纯 DOM 实现，不 import React / Streamdown，可以在 happy-dom 里独立单测。
 * 选区归属校验与 export-dom.ts 的 hasSelectionIn 同一模式：必须确认选区两端
 * 都落在同一条消息（[data-quote-root]）里，否则在别处留下的选区会被误当成
 * 这条消息的引用来源。
 */

/** 一条引用 chip 的数据（composer 侧持有列表）。 */
export type QuoteEntry = {
  /** 组件内唯一 id（composer 生成，如 crypto.randomUUID()） */
  id: string;
  /** 完整选中文本 */
  text: string;
  /** chip 上的紧凑短标签；缺省时 chip 用 text 的截断预览（quotePreview）。 */
  label?: string;
  /** 来源消息 id；用于双击定位原文 */
  messageId?: string;
};

/** selectionQuoteTarget 的返回值 */
export type SelectionQuote = {
  text: string;
  /** 来源消息 id（找不到 [data-message-id] 祖先时为 null） */
  messageId: string | null;
  rect: DOMRect;
};

/** 把选中文本转成 Markdown 引用块：每行加 "> " 前缀，行间不加空行，末尾单个换行结束。 */
export function formatQuote(text: string): string {
  // 空引用没有意义：整段 trim 后为空（含纯空白）就不产出引用块。
  const trimmed = text.trim();
  if (!trimmed) return "";
  // 只统一加前缀；行内的行尾空白保留原样，不做多余处理。
  return `${trimmed
    .split("\n")
    .map((line) => `> ${line}`)
    .join("\n")}\n`;
}

/**
 * 取当前选区里可引用的内容：文本 + 来源消息 id + 用于浮动按钮定位的矩形。
 *
 * 返回 null 的情形：折叠选区、起锚点不在任何 [data-quote-root] 里（比如选到
 * 输入框）、选区跨了两条消息、选中文本全是空白。messageId 取 quote-root 的
 * [data-message-id] 祖先（消息根），找不到时为 null。rect 在无布局环境（测试）里
 * 可能不存在或全 0：照样返回，由调用方决定怎么用。
 */
export function selectionQuoteTarget(): SelectionQuote | null {
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null;
  const range = sel.getRangeAt(0);

  // 从起锚点向上找最近的消息根。Text 节点没有 closest()，先取 parentElement。
  const startEl =
    range.startContainer.nodeType === Node.TEXT_NODE
      ? range.startContainer.parentElement
      : (range.startContainer as Element);
  const root = startEl?.closest("[data-quote-root]");
  if (!root) return null;

  // 终点也必须落在同一条消息里：跨两条消息的选区不构成一条引用。
  if (!root.contains(range.endContainer)) return null;

  const text = sel.toString().trim();
  if (!text) return null;

  // 来源消息 id：找到 quote-root 后再向上找 [data-message-id] 祖先（closest 含自身），
  // 没有该祖先、或属性为空串时为 null。
  const messageId = root.closest("[data-message-id]")?.getAttribute("data-message-id") || null;

  return { text, messageId, rect: range.getBoundingClientRect() };
}

/**
 * 把引用文本压成 chip 里的一行预览：整段 trim、内部换行（含 \r）与连续空白都
 * 折叠成单个空格；超过 max 字符截断加「…」（中英文都按字符数，直接 slice）。
 */
export function quotePreview(text: string, max = 32): string {
  // \s 覆盖 \r \n \t 等：换行与连续空白一并压成一个空格，前后由 trim 收掉。
  const flat = text.trim().replace(/\s+/g, " ");
  if (flat.length <= max) return flat;
  return `${flat.slice(0, max)}…`;
}

/**
 * 在消息根元素里找到被引用文本的位置，返回覆盖它的 Range；顺带用 CSS Highlight API
 * 把这段文字点亮（不动 DOM 结构 —— 消息树是 React 管的，包 mark 标签会被下次渲染
 * 冲掉，Highlight 不受影响）。Range 还要拿去算滚动位置：Agent 回复动辄几千像素高，
 * 行级定位根本够不着引用的那段，必须滚到文字本身。
 * 匹配用去空白归一化：markdown 渲染会折叠空白，选区文本和 DOM 文本在空白上
 * 对不齐，两边都压成无空白串再做 indexOf 就稳了。找不到时返回 null，调用方回退到
 * 行级定位 —— 这只是锦上添花，不能让定位本身报错。
 */
export function highlightQuotedText(root: Element, text: string): Range | null {
  const needle = text.replace(/\s+/g, "");
  if (needle.length < 2) return null;

  // 把 root 内全部文本节点串成一条归一化流，同时记下每个节点"第 i 个非空白字符
  // 在原始 nodeData 里的下标"，命中后据此还原成 Range 需要的原始偏移。
  type Piece = { node: Text; norm: string; origAt: number[] };
  const pieces: Piece[] = [];
  let hay = "";
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const textNode = node as Text;
    const data = textNode.data;
    const norm: string[] = [];
    const origAt: number[] = [];
    for (let i = 0; i < data.length; i++) {
      const ch = data.charAt(i);
      if (!/\s/.test(ch)) {
        norm.push(ch);
        origAt.push(i);
      }
    }
    if (norm.length > 0) {
      pieces.push({ node: textNode, norm: norm.join(""), origAt });
      hay += norm.join("");
    }
  }

  const start = hay.indexOf(needle);
  if (start < 0) return null;
  const end = start + needle.length;

  // 归一化流偏移 → (node, 原始偏移)。落在节点末尾（第 0 个）时 Range 端点取
  // nodeData.length，否则取该字符的原始下标。
  const locate = (offset: number, isEnd = false): { node: Text; at: number } | null => {
    for (const piece of pieces) {
      if (offset < piece.norm.length) return { node: piece.node, at: piece.origAt[offset] ?? piece.node.data.length };
      offset -= piece.norm.length;
    }
    // Range 的 exclusive end 恰好是整条流的末尾（offset 归零）：端点取最后一个
    // 文本节点的末尾。中间节点边界不会走到这里 —— 循环里已被下一 piece 接住。
    if (offset === 0 && isEnd) {
      const last = pieces.at(-1);
      return last ? { node: last.node, at: last.node.data.length } : null;
    }
    return null;
  };

  try {
    const range = document.createRange();
    const from = locate(start);
    const to = locate(end, true);
    // pieces 为空时 hay 是空串，indexOf 早已提前返回 —— 这里只是类型层面的兜底。
    if (!from || !to) return null;
    range.setStart(from.node, from.at);
    range.setEnd(to.node, to.at);
    // happy-dom / 旧内核没有 Highlight 或 CSS.highlights，先探再用的守卫（都挂 globalThis）。
    const g = globalThis as { Highlight?: unknown; CSS?: { highlights?: Map<string, unknown> } };
    if (typeof g.Highlight === "function" && g.CSS?.highlights) {
      try {
        const HighlightCtor = g.Highlight as new (range: Range) => unknown;
        g.CSS.highlights.set("quote-flash-hl", new HighlightCtor(range));
      } catch {
        // 高亮失败不影响 Range 本身
      }
    }
    return range;
  } catch {
    // 选区跨了 React 边界节点等边界情况：高亮失败不影响定位本身。
    return null;
  }
}

/**
 * 向上找最近的纵向滚动祖先（overflowY 为 auto / scroll 的元素）。找不到返回 null，
 * 调用方回退到 scrollIntoView。
 */
export function findScrollParent(el: Element): HTMLElement | null {
  let node: HTMLElement | null = el instanceof HTMLElement ? el : el.parentElement;
  while (node) {
    const oy = getComputedStyle(node).overflowY;
    if (oy === "auto" || oy === "scroll") return node;
    node = node.parentElement;
  }
  return null;
}
