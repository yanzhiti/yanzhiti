import { describe, expect, test } from "bun:test";
import { mockModulePartial } from "./test-mocks";
import { evaluateTranslationQuality } from "./translation-quality-gate";

/**
 * 生成后质量门禁单测。checkTranslationQuality 的日志副作用用 mock 隔离，
 * 纯函数 evaluateTranslationQuality 直接测判定语义。
 */
const logged: Array<{ event: string; level: string }> = [];
await mockModulePartial<typeof import("./app-log")>("./app-log", {
  logEvent: (e: { event: string; level: string }) => {
    logged.push(e);
    return e;
  },
} as any);

describe("translation-quality-gate — 生成后验证", () => {
  test("空源/空译文 → checked=false，判为质量差", () => {
    const r = evaluateTranslationQuality("", "hello");
    expect(r.checked).toBe(false);
    expect(r.isPoorQuality).toBe(true);
    expect(r.reason).toContain("空源文");
  });

  test("正常中英互译 → 合格", () => {
    const r = evaluateTranslationQuality("你好世界", "Hello world");
    expect(r.checked).toBe(true);
    expect(r.isPoorQuality).toBe(false);
    expect(r.probability).toBeLessThan(0.65);
  });

  test("含数字的中文长句不误报（模型训练边界 0.5 会误判，提示线 0.65 修正）", () => {
    const r = evaluateTranslationQuality("项目预算是50万元", "The project budget is 500,000 yuan");
    expect(r.isPoorQuality).toBe(false);
    expect(r.probability).toBeLessThan(0.65);
  });

  test("数字丢失的译文 → 判低质量", () => {
    const r = evaluateTranslationQuality("项目预算是50万元", "The project budget is yuan");
    expect(r.isPoorQuality).toBe(true);
    expect(r.probability).toBeGreaterThanOrEqual(0.5);
  });

  test("源文泄漏（译文仍是中文）→ 判低质量", () => {
    const r = evaluateTranslationQuality("Hello how are you", "你好你好你好你好");
    expect(r.isPoorQuality).toBe(true);
  });

  test("重复堆砌 → 判低质量", () => {
    const r = evaluateTranslationQuality("你好世界", "Hello world Hello world Hello world");
    expect(r.isPoorQuality).toBe(true);
  });

  test("reason 带概率与具体特征提示", () => {
    const poor = evaluateTranslationQuality("你好", "你好你好你好你好你好");
    expect(poor.reason).toContain("P(poor)=");
    const good = evaluateTranslationQuality("你好世界", "Hello world");
    expect(good.reason).toContain("质量合格");
  });
});
