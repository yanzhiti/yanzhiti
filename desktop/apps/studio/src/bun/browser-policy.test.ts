import { describe, expect, test } from "bun:test";
import { evaluateNavigate, sanitizeTextForLog, sanitizeUrl } from "./browser-policy";

describe("evaluateNavigate：允许", () => {
  const allowed = [
    "https://example.com/",
    "https://example.com/docs/intro?page=2",
    "http://example.com/path",
    "https://example.com:8443/dashboard",
    "about:blank",
    // 172.15 / 172.32 在 172.16/12 之外，是公网段
    "http://172.15.0.1/",
    "http://172.32.0.1/",
    "http://8.8.8.8/",
    "http://169.253.1.1/",
    "https://example.com./",
  ];

  for (const url of allowed) {
    test(url, () => {
      expect(evaluateNavigate(url)).toEqual({ allowed: true });
    });
  }
});

describe("evaluateNavigate：协议与形态拒绝", () => {
  const denied = [
    ["file:///etc/passwd", "file:"],
    ["views://mainview/index.html", "views:"],
    ["data:text/html,<h1>x</h1>", "data:"],
    ["blob:https://example.com/uuid", "blob:"],
    ["about:config", "about:"],
    ["chrome-extension://abcdef/page.html", "chrome-extension:"],
    ["http://", "no host"],
    ["", "empty"],
    ["not a url", "unparsable"],
  ] as const;

  for (const [url, label] of denied) {
    test(label, () => {
      const decision = evaluateNavigate(url);
      expect(decision.allowed).toBe(false);
      if (!decision.allowed) expect(decision.reason.length).toBeGreaterThan(0);
    });
  }
});

describe("evaluateNavigate：本机 / 私网一律放行", () => {
  // 用户要求不限制：本机 / 私网地址不再拦截，可直达 localhost / 局域网服务。
  const allowed = [
    "http://127.0.0.1/",
    "http://127.0.0.1:19782/",
    "http://10.1.2.3/",
    "http://172.16.0.1/",
    "http://192.168.0.1/",
    "http://169.254.10.20/",
    "http://[::1]/",
    "http://[fc00::1]/",
    "http://localhost:5173/",
    "http://printer.local/",
    // 十进制 / 十六进制 / 八进制 IP 变体（曾经的绕过向量，现在统一放行）
    "http://2130706433/",
    "http://0x7f.1/",
  ];

  for (const url of allowed) {
    test(url, () => {
      expect(evaluateNavigate(url)).toEqual({ allowed: true });
    });
  }
});

describe("evaluateNavigate：userinfo 一律拒绝", () => {
  const denied = [
    "http://user:pass@example.com/",
    "http://user@example.com/",
    "https://user:pass@8.8.8.8/",
    "http://user:pass@localhost:5173/",
  ];

  for (const url of denied) {
    test(url, () => {
      expect(evaluateNavigate(url).allowed).toBe(false);
    });
  }
});

describe("sanitizeUrl：只留协议 + 主机 + pathname", () => {
  test("去掉 query / hash", () => {
    expect(sanitizeUrl("https://example.com/callback?code=SECRET&state=XYZ#frag")).toBe(
      "https://example.com/callback",
    );
    expect(sanitizeUrl("https://example.com/docs?page=2&q=hello")).toBe("https://example.com/docs");
  });

  test("去掉 userinfo", () => {
    expect(sanitizeUrl("https://user:pass@example.com/a/b?token=t#frag")).toBe(
      "https://example.com/a/b",
    );
  });

  test("无 pathname 时补 /", () => {
    expect(sanitizeUrl("https://example.com")).toBe("https://example.com/");
    expect(sanitizeUrl("https://example.com?x=1")).toBe("https://example.com/");
  });

  test("about: 与非特殊协议", () => {
    expect(sanitizeUrl("about:blank")).toBe("about:blank");
    expect(sanitizeUrl("about:config")).toBe("about:");
    expect(sanitizeUrl("file:///etc/passwd")).toBe("file:");
    expect(sanitizeUrl("data:text/html,<h1>x</h1>")).toBe("data:");
    expect(sanitizeUrl("blob:https://example.com/uuid")).toBe("blob:");
    expect(sanitizeUrl("views://mainview/index.html")).toBe("views://mainview/index.html");
  });

  test("解析失败返回 [unparsable]", () => {
    expect(sanitizeUrl("")).toBe("[unparsable]");
    expect(sanitizeUrl("   ")).toBe("[unparsable]");
    expect(sanitizeUrl("not a url")).toBe("[unparsable]");
  });
});

describe("sanitizeTextForLog：正文兜底清洗", () => {
  test("URL 片段只留 origin + pathname，其余文本不动", () => {
    expect(
      sanitizeTextForLog("open https://casdoor.example.com/callback?code=abc&state=st and retried"),
    ).toBe("open https://casdoor.example.com/callback and retried");
  });

  test("句读尾巴保留、query 丢弃", () => {
    expect(sanitizeTextForLog("see https://example.com/a?token=x.")).toBe(
      "see https://example.com/a.",
    );
    expect(sanitizeTextForLog("see https://example.com/a?code=1, next")).toBe(
      "see https://example.com/a, next",
    );
    expect(sanitizeTextForLog("(https://example.com/a?code=x)")).toBe("(https://example.com/a)");
  });

  test("userinfo 与多个 URL 都清洗", () => {
    expect(
      sanitizeTextForLog("a https://alice:secret@example.com/path b https://x.test/?code=z"),
    ).toBe("a https://example.com/path b https://x.test/");
  });

  test("非 URL 文本原样保留", () => {
    expect(sanitizeTextForLog("生图失败 after 3 tries (seed=42)")).toBe(
      "生图失败 after 3 tries (seed=42)",
    );
    expect(sanitizeTextForLog("file:///etc/passwd is not touched")).toBe(
      "file:///etc/passwd is not touched",
    );
    expect(sanitizeTextForLog(undefined)).toBe("");
  });
});

