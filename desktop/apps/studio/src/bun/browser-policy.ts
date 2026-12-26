/**
 * Agent 浏览器安全策略（纯函数）。
 *
 * 只做判定与清洗，不碰 BrowserView / CDP / RPC —— 面板与会话侧按这里的签名接入：
 * - `evaluateNavigate`：导航前的硬门禁（协议 / 主机 / userinfo）；
 * - `sanitizeUrl` / `sanitizeTextForLog`：日志里只留 origin + pathname，避免 OAuth
 *   授权码、会话票据这类凭据被写进长期留存的 app.log。
 *
 * 约定：reject 时返回英文短句 `reason`（UI 层负责翻译），便于日志与测试稳定断言。
 */

export type NavigateDecision = { allowed: true } | { allowed: false; reason: string };

/** 文本中可出现的 URL：只处理 http(s):// 片段，不碰其它协议与非 URL 文本。 */
const URL_IN_TEXT_RE = /https?:\/\/[^\s<>"'`]+/gi;

/** URL 末尾常被句读"粘"上来的字符。 */
const TRAILING_PUNCT = new Set([".", ",", ";", ":", "!", "?", "。", "，", "、", "！", "？"]);

const BRACKET_PAIRS: Record<string, string> = { ")": "(", "]": "[", "}": "{" };

// ---------------------------------------------------------------------------
// 导航判定
// ---------------------------------------------------------------------------

/**
 * 是否允许导航到该 URL。
 *
 * 默认拒绝：非 http(s)、除 about:blank 外的 about:、无 host、带 userinfo。
 * 本机 / 私网地址放行（用户要求不限制，可直达 localhost / 局域网服务）。
 */
export function evaluateNavigate(rawUrl: string): NavigateDecision {
  const raw = typeof rawUrl === "string" ? rawUrl.trim() : "";
  if (!raw) return { allowed: false, reason: "empty URL" };

  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return { allowed: false, reason: "URL cannot be parsed" };
  }

  const protocol = parsed.protocol.toLowerCase();
  if (protocol === "about:") {
    return parsed.pathname.toLowerCase() === "blank"
      ? { allowed: true }
      : { allowed: false, reason: "only about:blank is allowed" };
  }
  if (protocol !== "http:" && protocol !== "https:") {
    return { allowed: false, reason: `only http/https are allowed (got ${protocol || "unknown"})` };
  }
  if (!parsed.hostname) return { allowed: false, reason: "URL has no host" };
  if (parsed.username || parsed.password) {
    return { allowed: false, reason: "URLs containing userinfo are not allowed" };
  }

  return { allowed: true };
}

// ---------------------------------------------------------------------------
// 日志清洗
// ---------------------------------------------------------------------------

/**
 * 只保留协议 + 主机 + pathname，去掉 query / hash / userinfo。
 * 解析失败返回 `[unparsable]`；不透明协议（file: / data: / blob: 等）只保留协议名，
 * 避免把 data: 的内容或 blob: 的内嵌地址整段写进日志。
 */
export function sanitizeUrl(rawUrl: string): string {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) return "[unparsable]";
  let parsed: URL;
  try {
    parsed = new URL(rawUrl.trim());
  } catch {
    return "[unparsable]";
  }
  const protocol = parsed.protocol.toLowerCase();
  if (protocol === "about:") {
    return parsed.pathname.toLowerCase() === "blank" ? "about:blank" : "about:";
  }
  if (protocol === "http:" || protocol === "https:") {
    return `${parsed.origin}${parsed.pathname}`;
  }
  // 非特殊协议没有可用的 origin：有 host 的保留 scheme://host+path，其余只留协议名。
  if (parsed.host) return `${protocol}//${parsed.host}${parsed.pathname}`;
  return protocol;
}

function countChar(text: string, ch: string): number {
  let count = 0;
  for (const c of text) if (c === ch) count++;
  return count;
}

/** 把 `https://x/a?code=1.` 尾巴上的句读拆出来，避免把整句都当成 URL。 */
function splitTrailingPunctuation(match: string): { core: string; tail: string } {
  let core = match;
  let tail = "";
  while (core.length > 0) {
    const last = core[core.length - 1]!;
    const open = BRACKET_PAIRS[last];
    if (open) {
      // 括号成对时属于 pathname（如 wiki 的 `Foo_(bar)`），不成对才当句读。
      if (countChar(core, open) >= countChar(core, last)) break;
      core = core.slice(0, -1);
      tail = last + tail;
      continue;
    }
    if (!TRAILING_PUNCT.has(last)) break;
    core = core.slice(0, -1);
    tail = last + tail;
  }
  return { core, tail };
}

/**
 * 正文兜底清洗：文本里出现的 http(s) URL 一律替换成 `sanitizeUrl` 的结果，
 * 非 URL 文本原样保留。app-log 的 message / detail 字符串走这一条。
 */
export function sanitizeTextForLog(text: unknown): string {
  if (typeof text !== "string" || !text) return typeof text === "string" ? text : "";
  return text.replace(URL_IN_TEXT_RE, (match) => {
    const { core, tail } = splitTrailingPunctuation(match);
    if (!core) return match;
    return `${sanitizeUrl(core)}${tail}`;
  });
}
