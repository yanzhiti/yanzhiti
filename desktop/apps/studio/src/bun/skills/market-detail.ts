// 技能市场详情：从 skills.sh 的技能页提取渲染后的 SKILL.md 正文。
// skills.sh 页面本身把 SKILL.md 渲染进 <div class="prose ...">，
// 所以不需要 GitHub token / trees API；抓页面 → 抽正文 → 转 Markdown。
// 所有远程请求走全局 fetch（由 bun/proxy.ts 统一套代理），失败一律降级为空。
import { createModels, createProvider, type Model } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";

import * as CloudProviders from "../cloud-providers";
import { completeWithLocalModel } from "../agent-evolve-llm";
import { getChatModelLabel, getChatModelName } from "../chat-model";
import { openAiApiRoot } from "../chat-endpoint";
import { getSetting } from "../db/settings";
import { recordTokenUsage } from "../usage";
import { getCache, setCache } from "./store";

const BASE = "https://skills.sh";
const TIMEOUT_MS = 15_000;
const TTL = 24 * 60 * 60 * 1000;
const MAX_MARKDOWN = 200_000;
/** 只接受 GitHub 的 owner/repo 与单个技能名，防止 webview 传来的值变成任意 URL。 */
const SOURCE_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
const SKILL_ID_RE = /^[A-Za-z0-9_.-]+$/;

async function fetchWithTimeout(url: string): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    return await fetch(url, {
      headers: { Accept: "text/html", "User-Agent": "yanzhiti-desk-skills" },
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

/**
 * 取 <span>SKILL.md</span> 之后那个 prose 容器的内部 HTML。
 * 用 div 配对而不是非贪婪正则，正文里本身有嵌套 div。
 */
export function extractProseHtml(html: string): string | null {
  const marker = html.indexOf("<span>SKILL.md</span>");
  if (marker < 0) return null;
  const proseAt = html.indexOf('<div class="prose', marker);
  if (proseAt < 0) return null;
  const openEnd = html.indexOf(">", proseAt);
  if (openEnd < 0) return null;

  let depth = 1;
  const divRe = /<\/?div\b/g;
  divRe.lastIndex = openEnd + 1;
  let match: RegExpExecArray | null;
  while ((match = divRe.exec(html))) {
    depth += match[0][1] === "/" ? -1 : 1;
    if (depth === 0) return html.slice(openEnd + 1, match.index);
  }
  return null;
}

const ENTITIES: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: " ",
  mdash: "—",
  ndash: "–",
};

function decodeEntities(text: string): string {
  return text.replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z]+);/g, (whole, entity: string) => {
    if (entity.startsWith("#")) {
      const hex = entity[1]?.toLowerCase() === "x";
      const code = parseInt(hex ? entity.slice(2) : entity.slice(1), hex ? 16 : 10);
      return Number.isFinite(code) && code > 0 && code <= 0x10ffff
        ? String.fromCodePoint(code)
        : whole;
    }
    return ENTITIES[entity] ?? whole;
  });
}

function inlineToMarkdown(text: string): string {
  return decodeEntities(text)
    .replace(/<a\s[^>]*href="([^"]*)"[^>]*>([\s\S]*?)<\/a>/gi, (_, href: string, label: string) => {
      const clean = inlineToMarkdown(label);
      return clean ? `[${clean}](${href})` : "";
    })
    .replace(/<(strong|b)>([\s\S]*?)<\/\1>/gi, "**$2**")
    .replace(/<(em|i)>([\s\S]*?)<\/\1>/gi, "*$2*")
    .replace(/<code>([\s\S]*?)<\/code>/gi, "`$1`")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]+>/g, "");
}

/** 只处理技能文档常见结构（标题/段落/列表/代码/表格/行内标记），不追求通用 HTML 转换。 */
export function htmlToMarkdown(html: string): string {
  // 代码块先占位：末尾统一剥标签时不能把示例代码里的 `<T>` 当成 HTML 删掉。
  const codeBlocks: string[] = [];
  let out = html.replace(
    /<pre[^>]*>\s*<code[^>]*>([\s\S]*?)<\/code>\s*<\/pre>/gi,
    (_, code: string) => {
      // 先剥语法高亮的真实标签（<span class="code-line"> 等），再解码实体 ——
      // 顺序反过来会把 `&lt;hi&gt;` 解码出的 `<hi>` 也当成标签删掉。
      codeBlocks.push(`\`\`\`\n${decodeEntities(code.replace(/<[^>]+>/g, "")).trim()}\n\`\`\``);
      return `\n\n@@CODEBLOCK${codeBlocks.length - 1}@@\n\n`;
    },
  );
  out = out.replace(
    /<h([1-6])[^>]*>([\s\S]*?)<\/h\1>/gi,
    (_, level: string, text: string) => `\n\n${"#".repeat(Number(level))} ${inlineToMarkdown(text)}\n\n`,
  );
  out = out.replace(/<li[^>]*>([\s\S]*?)<\/li>/gi, (_, text: string) => `\n- ${inlineToMarkdown(text)}`);
  out = out.replace(/<\/?(ul|ol)[^>]*>/gi, "\n");
  out = out.replace(/<p[^>]*>([\s\S]*?)<\/p>/gi, (_, text: string) => `\n\n${inlineToMarkdown(text)}\n\n`);
  out = out.replace(/<tr[^>]*>([\s\S]*?)<\/tr>/gi, (_, row: string) => {
    const cells = [...row.matchAll(/<t[dh][^>]*>([\s\S]*?)<\/t[dh]>/gi)].map((m) =>
      inlineToMarkdown(m[1] ?? ""),
    );
    return cells.length > 0 ? `\n| ${cells.join(" | ")} |` : "";
  });
  out = out.replace(/<\/?(table|thead|tbody)[^>]*>/gi, "\n");
  let result = inlineToMarkdown(out)
    .replace(/^[ \t]+$/gm, "")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  for (let index = 0; index < codeBlocks.length; index++) {
    result = result.replace(`@@CODEBLOCK${index}@@`, codeBlocks[index] ?? "");
  }
  return result;
}

/** 拉一个市场技能的 SKILL.md 正文；拿不到就返回 null，由 UI 降级展示已有信息。 */
export async function fetchMarketSkillMarkdown(
  source: string,
  skillId: string,
): Promise<{ markdown: string | null }> {
  if (!SOURCE_RE.test(source) || !SKILL_ID_RE.test(skillId)) return { markdown: null };
  // v2：v1 缓存写入时代码块里还残留语法高亮 <span>，key 升版本让脏缓存自然过期。
  const key = `market_detail_v2_${source}/${skillId}`;
  const cached = getCache<string>(key, TTL);
  if (cached) return { markdown: cached };

  try {
    const res = await fetchWithTimeout(
      `${BASE}/${source}/${encodeURIComponent(skillId)}`,
    );
    if (!res.ok) return { markdown: null };
    const html = await res.text();
    const prose = extractProseHtml(html);
    if (!prose) return { markdown: null };
    const markdown = htmlToMarkdown(prose).slice(0, MAX_MARKDOWN);
    if (markdown) setCache(key, markdown);
    return { markdown: markdown || null };
  } catch {
    return { markdown: null };
  }
}

// ---------------------------------------------------------------------------
// 中文翻译：远程 SKILL.md 多为英文，用后台一次性 LLM 通道翻成中文，结果持久缓存。
// ---------------------------------------------------------------------------

const TRANSLATE_TTL = 7 * 24 * 60 * 60 * 1000;
/** 送进模型的正文上限：太长会让本地推理拖到分钟级，先截断保体验。 */
const MAX_TRANSLATE_CHARS = 12_000;

/** 文本里 CJK 字符占比 ≥ 3% 就视为中文，不再翻译。 */
export function looksChinese(text: string): boolean {
  if (!text) return false;
  const cjk = (text.match(/[\u4e00-\u9fff]/g) ?? []).length;
  return cjk / text.length >= 0.03;
}

/** 翻译结果：失败给 reason 供 UI 提示，不抛。 */
export type SkillTranslation =
  | { ok: true; markdownZh: string }
  | { ok: false; reason: string };

type OneShotResult = { ok: true; text: string } | { ok: false; reason: string };

/**
 * 详情翻译的一次性补全通道。
 * 云端模式：直接用当前激活的云对话模型（与聊天同源，key 来自 provider 配置）；
 * 本地模式：交给后台通用通道 completeWithLocalModel（本地推理服务）。
 * 与自进化通道（AGENT_EVOLVE_PROVIDER_ID）不同 —— 翻译跟随用户正在用的模型。
 */
async function completeForTranslate(
  prompt: string,
  systemPrompt: string,
): Promise<OneShotResult> {
  if (getSetting("SERVER_MODE") !== "local") {
    const providerId = CloudProviders.activeProviderId();
    const provider = providerId ? CloudProviders.resolveCloudProvider(providerId) : null;
    const modelId = getChatModelName();
    const apiKey = provider?.apiKey?.trim();
    if (provider && modelId && apiKey) {
      try {
        const model: Model<"openai-completions"> = {
          id: modelId,
          name: getChatModelLabel() || modelId,
          api: "openai-completions",
          provider: "yanzhiti-translate",
          baseUrl: openAiApiRoot(provider.baseUrl.replace(/\/+$/, "")),
          reasoning: false,
          input: ["text"],
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
          contextWindow: 262_144,
          maxTokens: 8192,
        };
        const models = createModels();
        models.setProvider(
          createProvider({
            id: "yanzhiti-translate",
            name: "YANZHITI DESK translate",
            baseUrl: model.baseUrl,
            auth: {
              apiKey: {
                name: "TRANSLATE_API_KEY",
                resolve: async () => ({ auth: { apiKey }, source: "env" as const }),
              },
            },
            models: [model],
            api: openAICompletionsApi() as never,
          }),
        );
        const reply = await models.completeSimple(
          model,
          {
            systemPrompt,
            messages: [
              { role: "user", content: [{ type: "text", text: prompt }], timestamp: Date.now() },
            ],
          },
          { maxTokens: 8192, maxRetries: 0, signal: AbortSignal.timeout(120_000) },
        );
        recordTokenUsage({ channel: "translate", model: model.name, usage: reply.usage });
        const text = (reply.content ?? [])
          .map((block) =>
            block && typeof block === "object" && "text" in block ? String(block.text ?? "") : "",
          )
          .join("")
          .trim();
        return text ? { ok: true, text } : { ok: false, reason: "模型返回空内容" };
      } catch (error) {
        return { ok: false, reason: error instanceof Error ? error.message : String(error) };
      }
    }
  }
  return completeWithLocalModel(prompt, { systemPrompt });
}

export async function translateSkillMarkdown(
  source: string,
  skillId: string,
  markdown: string,
): Promise<SkillTranslation> {
  if (!SOURCE_RE.test(source) || !SKILL_ID_RE.test(skillId)) {
    return { ok: false, reason: "invalid id" };
  }
  if (!markdown || looksChinese(markdown)) return { ok: true, markdownZh: markdown };
  const key = `market_detail_zh_${source}/${skillId}`;
  const cached = getCache<string>(key, TRANSLATE_TTL);
  if (cached) return { ok: true, markdownZh: cached };

  const body = markdown.slice(0, MAX_TRANSLATE_CHARS);
  const result = await completeForTranslate(
    "把下面的技能文档翻译成简体中文。要求：\n" +
      "- 保留 Markdown 结构（标题/列表/表格/链接）\n" +
      "- 代码块与命令保持原样，不翻译\n" +
      "- 技能名等专有名词可保留英文\n" +
      "- 只输出译文，不要任何解释\n\n" +
      body,
    "你是专业的技术文档翻译。",
  );
  if (!result.ok) return { ok: false, reason: result.reason };
  const text = result.text.replace(/^```(?:markdown)?\s*/i, "").replace(/```\s*$/, "").trim();
  if (!text || !looksChinese(text)) return { ok: false, reason: "模型没有返回中文译文" };
  setCache(key, text.slice(0, MAX_MARKDOWN));
  return { ok: true, markdownZh: text };
}
