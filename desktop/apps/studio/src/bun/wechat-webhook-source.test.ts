import { describe, test, expect, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { db } from "./db";
import { wechatMessages } from "./db/schema";
import { handleWechatWebhook, verifySignature } from "./wechat-webhook-source";
import { createHash } from "node:crypto";

const TEST_SESSION = "test-session-b6t5";

afterAll(() => {
  db.delete(wechatMessages).where(eq(wechatMessages.sessionId, TEST_SESSION)).run();
});

describe("B6-T5 wechat-webhook-source", () => {
  test("有效签名消息被接受", () => {
    const secret = "test-secret";
    const payload = `msg1:${TEST_SESSION}:1000`;
    const sig = createHash("sha256")
      .update(payload + secret)
      .digest("hex");
    const result = handleWechatWebhook({
      messageId: "msg1",
      sessionId: TEST_SESSION,
      signature: sig,
      content: "测试消息",
      timestamp: 1000,
      secret,
    });
    expect(result.ok).toBe(true);
  });

  test("伪造签名被拒绝", () => {
    const result = handleWechatWebhook({
      messageId: "msg2",
      sessionId: TEST_SESSION,
      signature: "fake-signature",
      content: "伪造消息",
      timestamp: 1000,
      secret: "test-secret",
    });
    expect(result.ok).toBe(false);
    expect(result.error).toContain("签名");
  });

  test("@数字员工 指令识别", () => {
    const secret = "test-secret";
    const payload = `msg3:${TEST_SESSION}:1000`;
    const sig = createHash("sha256")
      .update(payload + secret)
      .digest("hex");
    const result = handleWechatWebhook({
      messageId: "msg3",
      sessionId: TEST_SESSION,
      signature: sig,
      content: "@数字员工 检查 PR 状态",
      atMention: true,
      timestamp: 1000,
      secret,
    });
    expect(result.ok).toBe(true);
    expect(result.atMention).toBe(true);
    expect(result.command).toBe("检查 PR 状态");
  });

  test("签名校验函数", () => {
    const secret = "secret";
    const payload = "test";
    const sig = createHash("sha256")
      .update(payload + secret)
      .digest("hex");
    expect(verifySignature(payload, secret, sig)).toBe(true);
    expect(verifySignature(payload, secret, "wrong")).toBe(false);
  });
});
