import { describe, expect, test } from "bun:test";

import { HASH_EMBED_DIM, hashCosine, hashEmbed } from "./hash-embed";

describe("hash-embed", () => {
  test("同一句子两次哈希完全一致（确定性）", () => {
    const a = hashEmbed("用户喜欢简洁的回复");
    const b = hashEmbed("用户喜欢简洁的回复");
    expect(Array.from(a)).toEqual(Array.from(b));
  });

  test("维度正确且已 L2 归一化", () => {
    const v = hashEmbed("a quick brown fox jumps");
    expect(v.length).toBe(HASH_EMBED_DIM);
    let sum = 0;
    for (const x of v) sum += x * x;
    expect(Math.sqrt(sum)).toBeCloseTo(1, 5);
  });

  test("改写过的同义句比无关句更近（中文按字 n-gram，只看字面重叠）", () => {
    // 这两句共享「回复」「简洁」两个二元组，余弦 > 0；
    const a = hashEmbed("回复要简洁一点");
    const b = hashEmbed("回复请简洁些");
    const c = hashEmbed("今天天气真好去散步吧");
    const ab = hashCosine(a, b);
    const ac = hashCosine(a, c);
    // 同义句共享「回复」「简洁」两个二元组，余弦明显大于无关句；
    // 注：哈希技巧存在分桶碰撞，ac 未必恰为 0，但一定远小于 ab。
    expect(ab).toBeGreaterThan(0);
    expect(ab).toBeGreaterThan(ac);
  });

  test("空字符串得到全零向量，不会崩", () => {
    const v = hashEmbed("");
    expect(v.every((x) => x === 0)).toBe(true);
  });

  test("维度不同的向量余弦为 0（不可混用）", () => {
    const a = hashEmbed("x");
    const short = new Float32Array([1, 0]);
    expect(hashCosine(a, short)).toBe(0);
  });
});
