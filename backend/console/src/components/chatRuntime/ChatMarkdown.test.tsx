import { render } from "@testing-library/react";
import { describe, it, expect } from "vitest";
import { ChatMarkdown, highlightMatch, buildSearchRegex } from "./ChatMarkdown";

const opt = (over = {}) => ({
  query: "",
  caseSensitive: false,
  wholeWord: false,
  ...over,
});

describe("highlightMatch", () => {
  it("无关键词时原样返回字符串", () => {
    expect(highlightMatch("hello", null)).toBe("hello");
    expect(highlightMatch("hello", opt())).toBe("hello");
  });

  it("默认不区分大小写，命中包成 <mark>", () => {
    const node = highlightMatch("Hello World", opt({ query: "world" })) as any[];
    expect(Array.isArray(node)).toBe(true);
    const marks = node.filter((n) => n && n.type === "mark");
    expect(marks.length).toBe(1);
    expect(marks[0].props.children).toBe("World");
  });

  it("开启大小写匹配后，大小写不符不命中", () => {
    const node = highlightMatch("Hello World", opt({ query: "world", caseSensitive: true }));
    expect(node).toBe("Hello World");
  });

  it("开启全词匹配后，仅整词命中", () => {
    const node = highlightMatch("foobar foo", opt({ query: "foo", wholeWord: true })) as any[];
    const marks = node.filter((n) => n && n.type === "mark");
    expect(marks.length).toBe(1);
  });

  it("同一文本多次命中各包一个 <mark>", () => {
    const node = highlightMatch("aba aba", opt({ query: "ab" })) as any[];
    const marks = node.filter((n) => n && n.type === "mark");
    expect(marks.length).toBe(2);
  });
});

describe("ChatMarkdown 搜索高亮", () => {
  it("正文命中词渲染为 .yz-search-hit", () => {
    render(<ChatMarkdown content="The quick brown fox" highlight={opt({ query: "brown" })} />);
    const mark = document.querySelector("mark.yz-search-hit");
    expect(mark).toBeTruthy();
    expect(mark && mark.textContent).toBe("brown");
  });

  it("无高亮配置时不产生 mark", () => {
    const { container } = render(
      <ChatMarkdown content="The quick brown fox" highlight={undefined} />,
    );
    expect(container.querySelector("mark")).toBeNull();
  });

  it("行内代码内的命中词不被高亮（保护代码）", () => {
    const { container } = render(
      <ChatMarkdown content={"`brown fox`"} highlight={opt({ query: "brown" })} />,
    );
    expect(container.querySelector("mark.yz-search-hit")).toBeNull();
  });
});

describe("buildSearchRegex 正则模式", () => {
  it("regex=true 时按原始表达式匹配（\\d+ 命中数字）", () => {
    const re = buildSearchRegex(opt({ query: "\\d+", regex: true }));
    expect(re).not.toBeNull();
    expect(re!.test("abc 123 def")).toBe(true);
    expect(re!.test("abc def")).toBe(false);
  });

  it("regex=true 时非法表达式返回 null 而非抛错", () => {
    expect(() => buildSearchRegex(opt({ query: "[", regex: true }))).not.toThrow();
    expect(buildSearchRegex(opt({ query: "[", regex: true }))).toBeNull();
  });

  it("非 regex 模式对正则特殊字符做转义（a.b 视为字面量）", () => {
    const re = buildSearchRegex(opt({ query: "a.b" }));
    expect(re!.test("a.b")).toBe(true);
    expect(re!.test("axb")).toBe(false);
  });
});

describe("highlightMatch 正则模式", () => {
  it("regex 模式命中连续数字并各包一个 <mark>", () => {
    const node = highlightMatch("id=42 name=7", opt({ query: "\\d+", regex: true })) as any[];
    const marks = node.filter((n) => n && n.type === "mark");
    expect(marks.length).toBe(2);
    expect(marks[0].props.children).toBe("42");
    expect(marks[1].props.children).toBe("7");
  });
});
