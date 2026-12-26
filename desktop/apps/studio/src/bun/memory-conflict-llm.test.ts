import { describe, expect, test } from "bun:test";

import { parseConflictFlag, parseConflictedMemory } from "./memory-conflict-llm";

/**
 * 冲突判别器的纯解析单测：LLM 输出形态各异（带前后缀 / 代码块 / 噪音），
 * 解析必须宽容且安全 —— 解析失败一律按"无冲突"降级，绝不误判。
 */

describe("parseConflictFlag", () => {
  test("标准输出", () => {
    expect(parseConflictFlag('{"conflict":true}')).toBe(true);
    expect(parseConflictFlag('{"conflict":false}')).toBe(false);
  });

  test("带前后缀与代码块的输出", () => {
    expect(parseConflictFlag('结论：```json\n{"conflict":true}\n```')).toBe(true);
    expect(parseConflictFlag('好的，判定如下 {"conflict":false} 以上。')).toBe(false);
  });

  test("conflict 缺失 / 非布尔 → 按 false（宁漏判不误判）", () => {
    expect(parseConflictFlag("{}")).toBe(false);
    expect(parseConflictFlag('{"conflict":"yes"}')).toBe(false);
  });

  test("非 JSON / 空 / 乱码 → false", () => {
    expect(parseConflictFlag("")).toBe(false);
    expect(parseConflictFlag("不是 JSON")).toBe(false);
    expect(parseConflictFlag('{"conflict":true')).toBe(false);
    expect(parseConflictFlag("null")).toBe(false);
  });

  test("取第一个 { 到最后一个 }（容忍嵌套与杂讯）", () => {
    expect(parseConflictFlag('前置 {"conflict":true} 后置杂讯')).toBe(true);
  });
});

describe("parseConflictedMemory", () => {
  const candidates = [11, 22, 33];

  test("标准冲突输出：id 与类别都收下", () => {
    const v = parseConflictedMemory(
      '{"conflict":true,"id":22,"category":"preference"}',
      candidates,
    );
    expect(v).toEqual({ conflict: true, memoryId: 22, category: "preference" });
  });

  test("id 不在候选集 → 幻觉 ID 防护，按无冲突", () => {
    expect(
      parseConflictedMemory('{"conflict":true,"id":999,"category":"fact"}', candidates),
    ).toEqual({
      conflict: false,
      memoryId: null,
      category: null,
    });
  });

  test("冲突为 false / 缺 id → 无冲突", () => {
    expect(parseConflictedMemory('{"conflict":false}', candidates)).toEqual({
      conflict: false,
      memoryId: null,
      category: null,
    });
    expect(parseConflictedMemory('{"conflict":true}', candidates)).toEqual({
      conflict: false,
      memoryId: null,
      category: null,
    });
  });

  test("非法类别降级为 null（调用方回退默认类别）", () => {
    const v = parseConflictedMemory('{"conflict":true,"id":11,"category":"购物"}', candidates);
    expect(v.conflict).toBe(true);
    expect(v.memoryId).toBe(11);
    expect(v.category).toBeNull();
  });

  test("乱码 → 无冲突", () => {
    expect(parseConflictedMemory("输出格式坏了", candidates)).toEqual({
      conflict: false,
      memoryId: null,
      category: null,
    });
  });
});
