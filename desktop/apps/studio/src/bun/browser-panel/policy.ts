/**
 * 面板浏览器的导航策略（S4）。
 *
 * 这里只做"面层"转换：归一化输入、把 `browser-policy.ts` 的判定结果翻译成
 * 面板 UI / 日志用的 verdict。协议白名单只有一份实现（`src/bun/browser-policy.ts`），
 * 避免两套规则漂移。本机 / 私网 / 登录支付页都不再限制（用户要求全放行）。
 */
import { evaluateNavigate, sanitizeUrl } from "../browser-policy";

export const PANEL_PARTITION = "persist:panel";

/** 原生 navigation-rules 的默认拦截规则（deny by default，last match wins）。 */
const DEFAULT_NATIVE_RULES: string[] = [
  // 先全拦，再逐条放行 http(s) / about:blank。本机 / 私网地址不拦（用户要求放行）。
  "^*",
  "http://*",
  "http://*/*",
  "https://*",
  "https://*/*",
  // 非 http(s) 协议与伪协议。
  "^file://*",
  "^views://*",
  "^data:*",
  "^blob:*",
  "^about:*",
  "about:blank",
];

export type NavigationDenyReason = "invalid-url" | "scheme" | "about";

export type NavigationVerdict =
  | { kind: "allow"; url: string; sanitized: string }
  | { kind: "deny"; url: string; sanitized: string; reason: NavigationDenyReason; message: string };

/** 地址栏输入归一化：没有协议就补 http://（`localhost:5173` 会被后续策略拒绝）。 */
export function normalizeNavigationInput(raw: string): string {
  const trimmed = (raw ?? "").trim();
  if (!trimmed) return "";
  if (/^[a-z][a-z0-9+.-]*:/i.test(trimmed) || trimmed.startsWith("//")) return trimmed;
  return `http://${trimmed}`;
}

/**
 * 只有用户可理解的地址才能进入注册表 / 地址栏。
 *
 * 失败导航会被 Chromium 记成 `chrome-error://chromewebdata/`，子框架还会有
 * `data:` / `blob:` 等内部地址；把它们写进注册表会让地址栏跳到噪音地址，
 * 也会让兜底清扫把真正的页面 target 当成"多余"。
 */
export function isUserFacingUrl(raw: string): boolean {
  if (raw === "about:blank") return true;
  try {
    const protocol = new URL(raw).protocol;
    return protocol === "http:" || protocol === "https:";
  } catch {
    return false;
  }
}

/** 把 browser-policy 的英文 reason 收敛成面板使用的稳定代码。 */
function denyReason(url: string, reason: string): NavigationDenyReason {
  if (reason === "only about:blank is allowed") return "about";
  if (reason.startsWith("only http/https are allowed")) return "scheme";
  if (reason === "empty URL") return "invalid-url";
  // 解析失败 / 无 host / 带 userinfo 都归为"地址无效"。
  return "invalid-url";
}

function denyMessage(reason: NavigationDenyReason, rawUrl: string): string {
  if (reason === "about") return "除 about:blank 外的 about: 页面被拒绝";
  if (reason === "scheme") {
    let protocol = "";
    try {
      protocol = new URL(rawUrl).protocol;
    } catch {
      protocol = "";
    }
    return `只允许 http(s)，已拒绝 ${protocol || "未知协议"}`;
  }
  return "URL 无效或无法解析";
}

/**
 * 导航判定（S4）。
 *
 * @param rawUrl 地址栏 / Agent 传入的 URL（未归一化）
 */
export function evaluateNavigation(rawUrl: string): NavigationVerdict {
  const url = normalizeNavigationInput(rawUrl);
  const sanitized = url ? sanitizeUrl(url) : "";

  if (!url) {
    return {
      kind: "deny",
      url,
      sanitized: "",
      reason: "invalid-url",
      message: "地址为空",
    };
  }

  const decision = evaluateNavigate(url);
  if (!decision.allowed) {
    const reason = denyReason(url, decision.reason);
    return { kind: "deny", url, sanitized, reason, message: denyMessage(reason, url) };
  }

  return { kind: "allow", url, sanitized };
}

/**
 * 生成 WebView2 原生 navigation-rules（只有协议层门禁；登录 / 支付 / 密码页不拦）。
 */
export function nativeNavigationRules(): string[] {
  return [...DEFAULT_NATIVE_RULES];
}

export type PopupRouteMode = "ignore" | "same-tab" | "new-tab";

/**
 * 弹窗（`window.open` / `target=_blank` / 新 target）在面板内的落点。
 *
 * 目标行为：页面上任何新窗口请求都留在面板内 —— 同源或空页签复用当前页签，
 * 跨源开面板内新标签；地址完全相同则忽略（避免莫名其妙地重载当前页）。
 * 是否允许导航由 `evaluateNavigation` 另行判定，这里只管"放哪里"。
 */
export function decidePopupRoute(currentUrl: string, popupUrl: string): PopupRouteMode {
  const hrefOf = (raw: string): string => {
    try {
      const parsed = new URL(normalizeNavigationInput(raw));
      parsed.hash = "";
      return parsed.href;
    } catch {
      return "";
    }
  };
  const originOf = (raw: string): string => {
    try {
      const parsed = new URL(normalizeNavigationInput(raw));
      return `${parsed.protocol}//${parsed.host}`;
    } catch {
      return "";
    }
  };

  const target = hrefOf(popupUrl);
  if (!target) return "new-tab";

  const current = hrefOf(currentUrl);
  if (!current || current === "about:blank") return "same-tab";
  if (current === target) return "ignore";
  return originOf(currentUrl) === originOf(popupUrl) ? "same-tab" : "new-tab";
}

/** 主进程内核对 Agent 的导航请求：返回 null 表示允许，否则是给调用方的错误文案。 */
export function navigationErrorForAgent(verdict: NavigationVerdict): string | null {
  if (verdict.kind === "allow") return null;
  return `${verdict.message}（${verdict.sanitized || "无效地址"}）`;
}
