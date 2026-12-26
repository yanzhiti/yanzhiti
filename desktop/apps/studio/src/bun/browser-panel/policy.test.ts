import { describe, expect, test } from "bun:test";
import {
  PANEL_PARTITION,
  decidePopupRoute,
  evaluateNavigation,
  nativeNavigationRules,
  navigationErrorForAgent,
  normalizeNavigationInput,
} from "./policy";

/** 面板门禁是 `src/bun/browser-policy.ts` 的唯一实现的上层适配，这里验的是接线。 */
describe("S4 导航白名单判定表", () => {
  const allow = [
    "https://example.com/",
    "https://example.com/a/b?q=1#frag",
    "http://1.2.3.4:8080/page",
    "https://sub.example.co.uk/path",
    "about:blank",
    "example.com", // 无协议时补 http://
  ];

  for (const url of allow) {
    test(`allow ${url}`, () => {
      expect(evaluateNavigation(url).kind).toBe("allow");
    });
  }

  const deny = [
    ["file:///C:/Windows/System32/config/SAM", "file:// 本地文件"],
    ["file:///etc/passwd", "file:// 本地文件（POSIX）"],
    ["views://mainview/index.html", "views:// 应用内部资源"],
    ["about:config", "除 about:blank 的 about:"],
    ["data:text/html,<script>alert(1)</script>", "data:"],
    ["blob:https://example.com/uuid", "blob:"],
    ["javascript:alert(1)", "javascript:"],
    ["chrome://settings", "chrome:"],
    ["https://user:pass@example.com/", "带 userinfo"],
  ] as const;

  for (const [url, reason] of deny) {
    test(`deny ${url}（${reason}）`, () => {
      expect(evaluateNavigation(url).kind).not.toBe("allow");
    });
  }

  test("本机 / 私网地址默认放行（用户要求不限制）", () => {
    for (const url of [
      "http://localhost:5006/sales-rep",
      "http://127.0.0.1:19782/chat",
      "http://192.168.1.50:3000/",
      "http://10.0.0.7/",
      "http://[::1]:8080/",
      "http://[fc00::1]/",
    ]) {
      expect(evaluateNavigation(url).kind).toBe("allow");
    }
    // 放行不扩大到其它门禁：userinfo / 非 http / file 照拒。
    expect(evaluateNavigation("https://user:pass@localhost/").kind).toBe("deny");
    expect(evaluateNavigation("file:///C:/x").kind).toBe("deny");
    expect(evaluateNavigation("javascript:alert(1)").kind).toBe("deny");
  });

  test("登录 / 支付 / 密码页也不再特殊对待：一律放行", () => {
    for (const url of [
      "http://localhost:5006/login",
      "https://casdoor.example.com/login",
      "https://casdoor.example.com/callback?code=abc&state=xyz",
      "https://checkout.stripe.com/pay",
      "https://www.alipay.com/",
      "https://evil.example.com/cb?code=SECRET&state=X",
    ]) {
      expect(evaluateNavigation(url).kind).toBe("allow");
    }
    // 普通公网页照常放行；协议门禁不受影响。
    expect(evaluateNavigation("https://example.com/docs").kind).toBe("allow");
    expect(evaluateNavigation("file:///etc/passwd").kind).toBe("deny");
  });

  test("拒绝判定不把 query 凭据带出去", () => {
    const denied = evaluateNavigation("file:///C:/x?token=SECRET");
    expect(denied.kind).toBe("deny");
    expect(denied.sanitized).not.toContain("SECRET");

    const allowed = evaluateNavigation("https://evil.example.com/cb?code=SECRET&state=X");
    expect(allowed.kind).toBe("allow");
    expect(allowed.sanitized).not.toContain("SECRET");
    expect(allowed.sanitized).toBe("https://evil.example.com/cb");
  });

  test("原生规则只剩协议门禁：http(s) 放行、非 http(s) 拦截", () => {
    const rules = nativeNavigationRules();
    // http(s) 放行规则保留：本机 / 私网 / 登录支付页都靠它们通过原生层。
    expect(rules).toContain("http://*");
    expect(rules).toContain("https://*/*");
    // 登录路径 / 支付域名的 deny 规则已随门禁移除。
    expect(rules.some((rule) => rule.includes("login"))).toBe(false);
    expect(rules.some((rule) => rule.includes("stripe"))).toBe(false);
  });

  test("归一化：保留已识别的 scheme，裸主机补 http://", () => {
    expect(normalizeNavigationInput("https://example.com/x")).toBe("https://example.com/x");
    expect(normalizeNavigationInput("file:///C:/x")).toBe("file:///C:/x");
    expect(normalizeNavigationInput("example.com/x")).toBe("http://example.com/x");
  });

  test("native rules：^* 在首位，http(s) 放行，非 http(s) 拦截", () => {
    const rules = nativeNavigationRules();
    expect(rules[0]).toBe("^*");
    expect(rules).toContain("about:blank");
    expect(rules).toContain("https://*/*");
    expect(rules.some((rule) => rule.includes("file://"))).toBe(true);
  });

  test("Agent 错误信息不泄露敏感 query", () => {
    const verdict = evaluateNavigation("file:///C:/x?token=SECRET");
    const message = navigationErrorForAgent(verdict);
    expect(message).toBeTruthy();
    expect(message).not.toContain("SECRET");
  });

  test("拒绝原因代码：协议 / about / 无效", () => {
    const scheme = evaluateNavigation("file:///etc/passwd");
    expect(scheme.kind === "deny" && scheme.reason).toBe("scheme");
    const about = evaluateNavigation("about:config");
    expect(about.kind === "deny" && about.reason).toBe("about");
    const invalid = evaluateNavigation("https://user:pass@example.com/");
    expect(invalid.kind === "deny" && invalid.reason).toBe("invalid-url");
  });

  test("partition 常量固定", () => {
    expect(PANEL_PARTITION).toBe("persist:panel");
  });
});

describe("弹窗落点：一律留在面板内", () => {
  test("同源复用当前页签", () => {
    expect(decidePopupRoute("https://example.com/a", "https://example.com/b")).toBe("same-tab");
    expect(decidePopupRoute("https://example.com/a", "https://example.com:443/b")).toBe("same-tab");
  });

  test("跨源开新页签", () => {
    expect(decidePopupRoute("https://example.com/a", "https://other.example.org/x")).toBe(
      "new-tab",
    );
    expect(decidePopupRoute("https://example.com/a", "http://example.com/x")).toBe("new-tab");
  });

  test("空页签 / about:blank 复用", () => {
    expect(decidePopupRoute("", "https://example.com/x")).toBe("same-tab");
    expect(decidePopupRoute("about:blank", "https://example.com/x")).toBe("same-tab");
  });

  test("同一地址（忽略 hash）忽略，不重载当前页", () => {
    expect(decidePopupRoute("https://example.com/a?q=1", "https://example.com/a?q=1#top")).toBe(
      "ignore",
    );
  });

  test("无效地址交给门禁拒绝，不做同页导航", () => {
    expect(decidePopupRoute("https://example.com/a", "not a url")).toBe("new-tab");
  });
});
