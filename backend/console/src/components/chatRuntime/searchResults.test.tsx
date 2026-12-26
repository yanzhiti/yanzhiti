import { describe, it, expect } from "vitest";
import {
  buildSearchResults,
  countMatches,
  makeSnippet,
  stepIndex,
} from "./searchResults";
import type { SearchHighlight } from "./ChatMarkdown";

const opt = (o: Partial<SearchHighlight> = {}): SearchHighlight => ({
  query: "",
  caseSensitive: false,
  wholeWord: false,
  regex: false,
  ...o,
});

describe("countMatches", () => {
  it("无查询时返回 0", () => {
    expect(countMatches("hello world", opt({ query: "" }))).toBe(0);
  });
  it("子串命中次数（默认不区分大小写）", () => {
    expect(countMatches("Foo foo FOO", opt({ query: "foo" }))).toBe(3);
  });
  it("区分大小写时只计精确匹配", () => {
    expect(countMatches("Foo foo FOO", opt({ query: "foo", caseSensitive: true }))).toBe(1);
  });
  it("全词匹配只计整词", () => {
    expect(countMatches("foobar foo", opt({ query: "foo", wholeWord: true }))).toBe(1);
  });
  it("正则模式统计数字命中", () => {
    expect(countMatches("a1 b22 c333", opt({ query: "\\d+", regex: true }))).toBe(3);
  });
  it("非法正则（buildSearchRegex 返回 null）返回 0", () => {
    expect(countMatches("abc", opt({ query: "(", regex: true }))).toBe(0);
  });
});

describe("makeSnippet", () => {
  it("无命中时返回原文截断（不超过 2*radius）", () => {
    const s = makeSnippet("abcdefghijklmnopqrstuvwxyz", opt({ query: "zzz" }), 5);
    expect(s.length).toBeLessThanOrEqual(10);
  });
  it("在首个命中周围截取并补全省略号", () => {
    const s = makeSnippet("prefix TARGET suffix", opt({ query: "target" }), 6);
    expect(s).toContain("TARGET");
    expect(s.startsWith("…")).toBe(true);
  });
  it("命中靠近开头时不加前导省略号", () => {
    const s = makeSnippet("TARGET in middle here", opt({ query: "target" }), 50);
    expect(s.startsWith("TARGET")).toBe(true);
  });
});

describe("buildSearchResults", () => {
  const items = [
    { id: "m1", role: "user", text: "hello world" },
    { id: "m2", role: "assistant", text: "the WORLD is big" },
    { id: "m3", role: "assistant", text: "no match here" },
  ];
  it("仅返回命中消息，且顺序与输入一致", () => {
    const r = buildSearchResults(items, opt({ query: "world" }));
    expect(r.map((x) => x.messageId)).toEqual(["m1", "m2"]);
  });
  it("标注角色与命中次数", () => {
    const r = buildSearchResults(items, opt({ query: "world" }));
    expect(r[0]).toMatchObject({ role: "user", matchCount: 1 });
    expect(r[1].role).toBe("assistant");
    expect(r[1].matchCount).toBe(1);
  });
  it("无查询时返回空数组", () => {
    expect(buildSearchResults(items, opt({ query: "" }))).toEqual([]);
  });
  it("正则模式聚合数字命中", () => {
    const r = buildSearchResults(
      [{ id: "x", role: "user", text: "v1 v22 v333" }],
      opt({ query: "\\d+", regex: true }),
    );
    expect(r).toHaveLength(1);
    expect(r[0].matchCount).toBe(3);
    expect(r[0].snippet).toContain("v1");
  });
});

describe("stepIndex", () => {
  it("向前步进并在末尾循环回 0", () => {
    expect(stepIndex(0, 3)).toBe(1);
    expect(stepIndex(2, 3)).toBe(0);
  });
  it("向后步进并在开头循环到末尾", () => {
    expect(stepIndex(0, 3, -1)).toBe(2);
    expect(stepIndex(1, 3, -1)).toBe(0);
  });
  it("total <= 0 时返回 0", () => {
    expect(stepIndex(5, 0)).toBe(0);
  });
  it("单元素时始终停在 0", () => {
    expect(stepIndex(0, 1)).toBe(0);
    expect(stepIndex(0, 1, -1)).toBe(0);
  });
});
