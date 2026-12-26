/**
 * URL 日志清洗（S5）。
 *
 * 浏览器面板 / Agent 浏览器操作的日志只允许出现"能定位页面"的最小信息：
 * origin + pathname。query 里常有 OAuth 授权码、会话票据、分享 token，
 * 一旦进 app.log 就等于把凭据写进了长期留存的文件里。
 *
 * app-log.ts 再兜一层：任何事件正文 / detail 里的 URL 字符串都要过这里，
 * 只对敏感 query key 做替换，保留其余参数（方便定位问题）。
 */

/** 常见凭据型 query 参数名（大小写不敏感）。 */
const SENSITIVE_QUERY_KEYS = [
  "code",
  "state",
  "token",
  "access_token",
  "refresh_token",
  "id_token",
  "ticket",
  "session",
  "sessionid",
  "session_id",
  "password",
  "passwd",
  "secret",
  "client_secret",
  "api_key",
  "apikey",
  "auth",
  "authorization",
];

/** query 参数是否属于"不能进日志"的凭据型字段。 */
export function isSensitiveQueryKey(key: string): boolean {
  return SENSITIVE_QUERY_KEYS.includes(key.toLowerCase());
}

/**
 * 只保留 origin + pathname（用于 browser.action / browser.navigate_denied）。
 * 解析失败时返回占位符，绝不回退成原始字符串 —— 原始字符串可能就带 query。
 */
export function redactUrlForLog(raw: unknown): string {
  if (typeof raw !== "string" || !raw.trim()) return "";
  try {
    const url = new URL(raw.trim());
    if (url.protocol === "about:") {
      return url.pathname === "blank" ? "about:blank" : "about:";
    }
    // URL#origin 不含 userinfo；IPv6 origin 也会带方括号。
    return `${url.origin}${url.pathname}`;
  } catch {
    return "[invalid-url]";
  }
}

/**
 * 正文兜底清洗：把文本里出现的 URL 的敏感 query 参数与 userinfo 抹掉，
 * 其余内容保持可读。用于 app-log 的 message / detail 字符串。
 */
export function sanitizeUrlText(text: unknown): string {
  if (typeof text !== "string" || !text) return typeof text === "string" ? text : "";
  return (
    text
      // userinfo：https://user:pass@host/... → https://host/...
      .replace(/(\/\/)[^\s/@:]+(:[^\s/@]*)?@/g, "$1")
      // 敏感 query 值：?code=xxx / &state=xxx → [redacted]
      .replace(
        /([?&](?:code|state|token|access_token|refresh_token|id_token|ticket|session|sessionid|session_id|password|passwd|secret|client_secret|api_key|apikey|auth|authorization)=)[^&#\s"'<>]+/gi,
        "$1[redacted]",
      )
  );
}
