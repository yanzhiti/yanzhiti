// ---------------------------------------------------------------------------
// chatRuntime - 聊天 Markdown 渲染（含代码块一键复制 + 聊天内搜索高亮）
//
// 在 react-markdown 之上重写 code / pre 渲染：
//   - 行内代码保持原生样式；
//   - 代码块（含无语言标注的围栏块）渲染为带语言标签 + 复制按钮的卡片。
// 复制反馈复用 useCopy（剪贴板降级 + "已复制" toast）。
// 搜索高亮：通过 rehype 插件在 hast 文本节点上就地包 <mark>，跳过 code/pre，
// 避免破坏代码块结构；纯文本（思考块 / 用户文本）由 highlightMatch 单独处理。
// ---------------------------------------------------------------------------
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Copy, Check } from "lucide-react";
import { useState, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useCopy } from "./useCopy";

/** 聊天内搜索高亮配置，与 RuntimeWebUI 的搜索状态一一对应。 */
export interface SearchHighlight {
  query: string;
  caseSensitive: boolean;
  wholeWord: boolean;
  regex?: boolean;
}

/**
 * 依据搜索配置构造正则。
 * - caseSensitive 控制大小写（默认不区分）；
 * - wholeWord 时在两侧加词边界（对拉丁词有效，中文等无词边界语言等同普通子串）；
 * - regex 模式：query 作为原始正则表达式直接使用（不做转义），便于进阶匹配；
 *   非 regex 模式下 wholeWord 与大小写生效，regex 模式下以用户表达式为准。
 * 无有效关键词或正则非法时返回 null（调用方据此降级为"无匹配"，不抛错）。
 */
export function buildSearchRegex(
  opt: SearchHighlight | null | undefined,
): RegExp | null {
  const q = (opt?.query ?? "").trim();
  if (!q) return null;
  let source: string;
  if (opt!.regex) {
    source = q; // 正则模式：直接使用用户提供的原始表达式，不做转义。
  } else {
    const escaped = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    source = opt!.wholeWord ? `\\b${escaped}\\b` : escaped;
  }
  const flags = opt!.caseSensitive ? "g" : "gi";
  try {
    return new RegExp(source, flags);
  } catch {
    // 正则模式用户输入非法 → 返回 null，由调用方降级处理（搜索条给出明确提示）。
    return null;
  }
}

/**
 * 把文本按配置切分，命中片段包成 <mark className="yz-search-hit">。
 * 用于聊天内搜索的"就地高亮"：思考块、用户文本等纯文本复用此逻辑。
 */
export function highlightMatch(
  text: string,
  opt?: SearchHighlight | null,
): ReactNode {
  const re = buildSearchRegex(opt);
  if (!re || typeof text !== "string" || !text) return text;
  const parts: ReactNode[] = [];
  let last = 0;
  let k = 0;
  for (const m of text.matchAll(re)) {
    const idx = m.index ?? 0;
    if (idx > last) parts.push(text.slice(last, idx));
    parts.push(
      <mark key={"h-" + k++} className="yz-search-hit">
        {m[0]}
      </mark>,
    );
    last = idx + m[0].length;
  }
  if (k === 0) return text;
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

// 将一个文本节点按正则切分为 文本节点 / <mark> 元素节点 序列（hast 形式）。
function splitTextNode(value: string, re: RegExp): any[] {
  const out: any[] = [];
  let last = 0;
  re.lastIndex = 0;
  for (const m of value.matchAll(re)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push({ type: "text", value: value.slice(last, idx) });
    out.push({
      type: "element",
      tagName: "mark",
      properties: { className: ["yz-search-hit"] },
      children: [{ type: "text", value: m[0] }],
    });
    last = idx + m[0].length;
  }
  if (last < value.length) out.push({ type: "text", value: value.slice(last) });
  return out;
}

// rehype 插件：在文本节点上就地高亮命中词，跳过 code/pre（保护代码块）。
function rehypeSearchHighlight(opt: SearchHighlight) {
  const re = buildSearchRegex(opt);
  if (!re) return () => {};
  const visit = (node: any, insideCode: boolean) => {
    if (!node || typeof node !== "object" || !Array.isArray(node.children)) return;
    const nextChildren: any[] = [];
    for (const child of node.children) {
      if (
        child.type === "text" &&
        !insideCode &&
        typeof child.value === "string"
      ) {
        const segs = splitTextNode(child.value, re);
        if (segs.length === 1 && segs[0].type === "text") {
          nextChildren.push(child);
        } else {
          for (const p of segs) nextChildren.push(p);
        }
      } else {
        const tag = child.tagName;
        const nowCode = insideCode || tag === "code" || tag === "pre";
        if (child.children) visit(child, nowCode);
        nextChildren.push(child);
      }
    }
    node.children = nextChildren;
  };
  return (tree: any) => visit(tree, false);
}

function CodeBlock({ code, lang }: { code: string; lang?: string }) {
  const { t } = useTranslation();
  const copy = useCopy();
  const [copied, setCopied] = useState(false);
  const handleCopy = async (e: MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    const ok = await copy(code);
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    }
  };
  return (
    <div className="yz-codeblock">
      <div className="yz-codeblock-head">
        <span className="yz-codeblock-lang">{lang || "code"}</span>
        <button
          type="button"
          className="yz-code-copy"
          onClick={handleCopy}
          aria-label={t("common.copy")}
        >
          {copied ? <Check size={13} /> : <Copy size={13} />}
          <span>{copied ? t("common.copied") : t("common.copy")}</span>
        </button>
      </div>
      <pre className="yz-codeblock-pre">
        <code>{code}</code>
      </pre>
    </div>
  );
}

export function ChatMarkdown({
  content,
  highlight,
}: {
  content: string;
  /** 聊天内搜索高亮配置（关键词 + 大小写 / 全词匹配开关）。 */
  highlight?: SearchHighlight;
}) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      rehypePlugins={highlight ? [[rehypeSearchHighlight, highlight]] : undefined}
      components={
        {
          pre({ children }: any) {
            // 透传，避免 react-markdown 默认的 <pre> 包裹破坏代码块卡片结构。
            return <>{children}</>;
          },
          code({ node, className, children, ...props }: any) {
            const match = /language-(\w+)/.exec(className || "");
            const raw = String(children ?? "").replace(/\n$/, "");
            const isBlock = !!match || raw.includes("\n");
            if (!isBlock) {
              return (
                <code className={className} {...props}>
                  {children}
                </code>
              );
            }
            return <CodeBlock code={raw} lang={match?.[1]} />;
          },
        } as any
      }
    >
      {content}
    </ReactMarkdown>
  );
}

export default ChatMarkdown;
