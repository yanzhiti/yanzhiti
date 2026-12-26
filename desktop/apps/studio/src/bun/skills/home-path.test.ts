// 规范：docs/spec-skills-home-path.md（R1–R4，纯函数路径解析，跨平台）
import { describe, test, expect } from "bun:test";
import { isAbsoluteLike, toHomeRelative, parentDirOf, stripTildePrefix } from "./home-path";

describe("isAbsoluteLike (R1)", () => {
  test("R1.1 POSIX 绝对路径", () => {
    expect(isAbsoluteLike("/usr/local")).toBe(true);
  });
  test("R1.2 Windows 盘符路径（两种分隔符）", () => {
    expect(isAbsoluteLike("C:\\Users\\x\\skills")).toBe(true);
    expect(isAbsoluteLike("C:/Users/x/skills")).toBe(true);
  });
  test("R1.3 UNC 路径", () => {
    expect(isAbsoluteLike("\\\\server\\share")).toBe(true);
  });
  test("R1.4 相对路径与盘符后无分隔符", () => {
    expect(isAbsoluteLike("skills")).toBe(false);
    expect(isAbsoluteLike("./skills")).toBe(false);
    expect(isAbsoluteLike("C:foo")).toBe(false);
  });
});

describe("toHomeRelative (R2)", () => {
  test("R2.1 POSIX：home 下返回正斜杠相对路径", () => {
    expect(toHomeRelative("/Users/x/skills/claude", "/Users/x")).toBe("skills/claude");
  });
  test("R2.1 Windows 反斜杠：归一为正斜杠相对路径", () => {
    expect(toHomeRelative("C:\\Users\\x\\skills\\claude", "C:\\Users\\x")).toBe("skills/claude");
  });
  test("R2.1 混合分隔符", () => {
    expect(toHomeRelative("C:/Users/x/skills", "C:\\Users\\x")).toBe("skills");
  });
  test("R2.2 POSIX：home 外原样返回", () => {
    expect(toHomeRelative("/opt/tools", "/Users/x")).toBe("/opt/tools");
  });
  test("R2.2 Windows：home 外原样返回", () => {
    expect(toHomeRelative("D:\\tools", "C:\\Users\\x")).toBe("D:\\tools");
  });
  test("R2.3 abs 等于 home", () => {
    expect(toHomeRelative("/Users/x", "/Users/x")).toBe("");
    expect(toHomeRelative("C:\\Users\\x", "C:\\Users\\x")).toBe("");
  });
  test("R2.4 前缀陷阱：/Users/xa 不能匹配 /Users/xab", () => {
    expect(toHomeRelative("/Users/xab/skills", "/Users/xa")).toBe("/Users/xab/skills");
  });
  test("R2.5 home 尾部分隔符归一", () => {
    expect(toHomeRelative("C:\\Users\\x\\skills", "C:\\Users\\x\\")).toBe("skills");
  });
});

describe("parentDirOf (R3)", () => {
  test("R3.1 取父目录", () => {
    expect(parentDirOf("skills/claude")).toBe("skills");
    expect(parentDirOf("a/b/c")).toBe("a/b");
  });
  test("R3.2 不含斜杠原样返回", () => {
    expect(parentDirOf("skills")).toBe("skills");
  });
});

describe("stripTildePrefix (R4)", () => {
  test("R4.1 两种 tilde 分隔符", () => {
    expect(stripTildePrefix("~/foo")).toBe("foo");
    expect(stripTildePrefix("~\\foo")).toBe("foo");
  });
  test("R4.2 裸 ~", () => {
    expect(stripTildePrefix("~")).toBe("");
  });
  test("R4.3 非 tilde 返回 undefined", () => {
    expect(stripTildePrefix("foo")).toBeUndefined();
    expect(stripTildePrefix("/foo")).toBeUndefined();
  });
});
