import { describe, expect, it } from "bun:test";
import { detectVerifyMaxSentences } from "./verify-max-sentences-detector";

describe("detectVerifyMaxSentences", () => {
  it("默认场景返回 40", () => expect(detectVerifyMaxSentences(2000)).toBe(40));
  it("超长答案返回 80", () => expect(detectVerifyMaxSentences(15000)).toBe(80));
  it("长答案返回 60", () => expect(detectVerifyMaxSentences(7000)).toBe(60));
  it("短答案返回 20", () => expect(detectVerifyMaxSentences(300)).toBe(20));
  it("极短答案不低于下限", () => expect(detectVerifyMaxSentences(10)).toBe(20));
});
