import { describe, expect, test } from "bun:test";
import { detectRepetition } from "./repetition";

describe("detectRepetition", () => {
  test("正常文本不触发", () => {
    expect(detectRepetition("这是一段正常的中英文混合文本，包含 some English words。")).toBe(false);
  });

  test("短文本不触发", () => {
    expect(detectRepetition("短短短")).toBe(false);
    expect(detectRepetition("")).toBe(false);
  });

  test("单字符连续重复 30+ 次触发", () => {
    expect(detectRepetition("前缀" + "a".repeat(30))).toBe(true);
    expect(detectRepetition("前缀" + "a".repeat(29))).toBe(false);
  });

  test("双字符模式连续重复 15+ 次触发（技能技能技能…）", () => {
    expect(detectRepetition("前缀" + "技能".repeat(15))).toBe(true);
    expect(detectRepetition("前缀" + "技能".repeat(14))).toBe(false);
  });

  test("双字符模式连续重复 15+ 次触发（迭代迭代迭代…）", () => {
    expect(detectRepetition("前缀" + "迭代".repeat(15))).toBe(true);
  });

  test("三字符模式连续重复 10+ 次触发", () => {
    expect(detectRepetition("前缀" + "数据库".repeat(10))).toBe(true);
    expect(detectRepetition("前缀" + "数据库".repeat(9))).toBe(false);
  });

  test("合法排比/列表不误判", () => {
    const list = Array.from({ length: 20 }, (_, i) => `- 第 ${i + 1} 项`).join("\n");
    expect(detectRepetition(list)).toBe(false);
  });
});
