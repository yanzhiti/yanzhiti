/**
 * 07-1 运行时敏感数据脱敏单测（对齐 nanoMuse 窄门原则）。
 */
import { describe, expect, test } from "bun:test";

import { redactSensitive } from "./agent-sensitive-redact";

describe("redactSensitive", () => {
  test("银行卡号（Luhn 通过）脱敏", () => {
    // 4111 1111 1111 1111 是 Visa 测试卡号，Luhn 通过
    const { text, redacted } = redactSensitive("卡号 4111111111111111 已保存");
    expect(text).toContain("[REDACTED:card_number]");
    expect(text).not.toContain("4111111111111111");
    expect(redacted).toContain("card_number");
  });

  test("Luhn 不通过的 13-19 位数字不误脱（如时间戳）", () => {
    const { text, redacted } = redactSensitive("时间戳 1700000000000");
    expect(text).toContain("1700000000000");
    expect(redacted).not.toContain("card_number");
  });

  test("常见密钥前缀脱敏", () => {
    const { text, redacted } = redactSensitive(
      "key=sk-" + "a".repeat(30) + " token=ghp_" + "b".repeat(40),
    );
    expect(text).toContain("[REDACTED:api_key]");
    expect(text).toContain("[REDACTED:github_token]");
    expect(redacted).toContain("api_key");
    expect(redacted).toContain("github_token");
  });

  test("PRIVATE KEY 块脱敏", () => {
    const pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----";
    const { text, redacted } = redactSensitive("cert: " + pem);
    expect(text).toContain("[REDACTED:private_key]");
    expect(text).not.toContain("MIIEowIBAAKCAQEA");
    expect(redacted).toContain("private_key");
  });

  test("credential key=value 形式脱敏", () => {
    const { text, redacted } = redactSensitive('api_key="abc123secret" password=mypass123');
    expect(text).toContain("[REDACTED:credential]");
    expect(text).not.toContain("abc123secret");
    expect(redacted).toContain("credential");
  });

  test("无敏感数据时原样返回", () => {
    const { text, redacted } = redactSensitive("普通文本，没有敏感数据");
    expect(text).toBe("普通文本，没有敏感数据");
    expect(redacted).toEqual([]);
  });

  test("脱敏后末尾注明已脱敏", () => {
    const { text } = redactSensitive("卡号 4111111111111111");
    expect(text).toContain("已脱敏");
    expect(text).toContain("用户手动操作");
  });
});
