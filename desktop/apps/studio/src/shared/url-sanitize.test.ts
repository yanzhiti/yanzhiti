import { describe, expect, test } from "bun:test";
import { isSensitiveQueryKey, redactUrlForLog, sanitizeUrlText } from "./url-sanitize";

describe("S5 URL 日志清洗", () => {
  test("redactUrlForLog 只保留 origin + pathname", () => {
    expect(redactUrlForLog("https://example.com/callback?code=SECRET&state=XYZ")).toBe(
      "https://example.com/callback",
    );
    expect(redactUrlForLog("https://user:pass@example.com/a/b?token=t#frag")).toBe(
      "https://example.com/a/b",
    );
  });

  test("redactUrlForLog 对 about / 非法输入 fail-closed", () => {
    expect(redactUrlForLog("about:blank")).toBe("about:blank");
    expect(redactUrlForLog("about:config")).toBe("about:");
    expect(redactUrlForLog("not a url with ?code=SECRET")).toBe("[invalid-url]");
    expect(redactUrlForLog(undefined)).toBe("");
    expect(redactUrlForLog("")).toBe("");
  });

  test("redactUrlForLog 不把 query 带到日志（含 code=xxx）", () => {
    const out = redactUrlForLog("https://casdoor.example.com/callback?code=abc123&state=st");
    expect(out).not.toContain("code");
    expect(out).not.toContain("abc123");
    expect(out).not.toContain("state");
  });

  test("sanitizeUrlText 抹掉敏感 query 值，保留定位信息与无关参数", () => {
    const text = "open https://example.com/cb?code=SECRET&state=XYZ&page=2 failed";
    const out = sanitizeUrlText(text);
    expect(out).toContain("https://example.com/cb?code=[redacted]&state=[redacted]&page=2");
    expect(out).not.toContain("SECRET");
    expect(out).not.toContain("XYZ");
  });

  test("sanitizeUrlText 大小写不敏感 + token / session / ticket", () => {
    const out = sanitizeUrlText(
      "url=https://x.test/?CODE=aaa&Access_Token=bbb&ticket=ccc&session=ddd",
    );
    expect(out).not.toContain("aaa");
    expect(out).not.toContain("bbb");
    expect(out).not.toContain("ccc");
    expect(out).not.toContain("ddd");
    expect(out).toContain("CODE=[redacted]");
  });

  test("sanitizeUrlText 去掉 userinfo", () => {
    expect(sanitizeUrlText("https://alice:secret@example.com/path")).toBe(
      "https://example.com/path",
    );
  });

  test("普通文本原样返回", () => {
    expect(sanitizeUrlText("plain message")).toBe("plain message");
    expect(sanitizeUrlText(undefined)).toBe("");
  });

  test("敏感 query key 判定", () => {
    for (const key of [
      "code",
      "state",
      "token",
      "Access_Token",
      "ticket",
      "session",
      "client_secret",
    ]) {
      expect(isSensitiveQueryKey(key)).toBe(true);
    }
    expect(isSensitiveQueryKey("page")).toBe(false);
    expect(isSensitiveQueryKey("q")).toBe(false);
  });
});
