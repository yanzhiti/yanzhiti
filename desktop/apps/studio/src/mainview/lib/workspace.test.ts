import { expect, test } from "bun:test";

import {
  parseWorkspaceRecents,
  sameWorkspace,
  withRecentWorkspace,
  workspaceLabel,
} from "./workspace";

test("展示名取路径最后一段，尾部斜杠不算一段", () => {
  expect(workspaceLabel("/Users/me/code/YANZHITIDESK")).toBe("YANZHITIDESK");
  expect(workspaceLabel("/Users/me/code/YANZHITIDESK/")).toBe("YANZHITIDESK");
  expect(workspaceLabel("")).toBe("");
});

test("Windows 反斜杠路径也能正确取最后一段", () => {
  expect(workspaceLabel("D:\\GIT\\YANZHITI\\YANZHITI DESK 02")).toBe("YANZHITI DESK 02");
  expect(workspaceLabel("D:\\GIT\\YANZHITI\\YANZHITI DESK 02\\")).toBe("YANZHITI DESK 02");
  expect(workspaceLabel("C:\\Users\\me\\project")).toBe("project");
});

test("最近工作区：坏 JSON 与非字符串项都丢掉，不抛异常", () => {
  expect(parseWorkspaceRecents(undefined)).toEqual([]);
  expect(parseWorkspaceRecents("{不是 JSON")).toEqual([]);
  expect(parseWorkspaceRecents('{"a":1}')).toEqual([]);
  expect(parseWorkspaceRecents('["/a", 3, null, "/b"]')).toEqual(["/a", "/b"]);
});

test("把一个工作区提到最前：去重 + 最多 8 条", () => {
  expect(withRecentWorkspace(["/b", "/a"], "/a")).toEqual(["/a", "/b"]);
  expect(withRecentWorkspace([], "/a")).toEqual(["/a"]);
  const nine = Array.from({ length: 9 }, (_, i) => `/w${i}`);
  const next = withRecentWorkspace(nine, "/new");
  expect(next).toHaveLength(8);
  expect(next[0]).toBe("/new");
  // 满员时挤掉的是最旧那条
  expect(next).not.toContain("/w8");
});
test("sameWorkspace：分隔符 / 末尾斜杠 / 盘符大小写差异都视为同一目录", () => {
  expect(sameWorkspace("D:\\GIT\\foo", "D:/GIT/foo")).toBe(true);
  expect(sameWorkspace("D:\\GIT\\foo\\", "D:/GIT/foo")).toBe(true);
  expect(sameWorkspace("d:\\GIT\\foo", "D:/GIT/foo")).toBe(true);
  expect(sameWorkspace("D:/GIT/foo/", "D:\\GIT\\foo")).toBe(true);
  expect(sameWorkspace("/Users/me/repo", "/Users/me/repo/")).toBe(true);
  expect(sameWorkspace("", "")).toBe(true);
  // 不同目录不能误判
  expect(sameWorkspace("D:/GIT/foo", "D:/GIT/bar")).toBe(false);
  expect(sameWorkspace("D:/GIT/foo", "C:/GIT/foo")).toBe(false);
  expect(sameWorkspace("/a/b", "/a/c")).toBe(false);
});

test("withRecentWorkspace：跨分隔符的重复项只保留一条（历史数据兼容）", () => {
  // 历史数据存的是反斜杠形式，新加正斜杠形式 —— 不能留下两条
  const next = withRecentWorkspace(["D:\\GIT\\foo", "/other"], "D:/GIT/foo");
  expect(next).toHaveLength(2);
  expect(sameWorkspace(next[0]!, "D:/GIT/foo")).toBe(true);
  expect(next).not.toContain("D:\\GIT\\foo");
  // 新加的提到首位
  expect(next[0]!).toBe("D:/GIT/foo");
});

test("withRecentWorkspace：整理末尾斜杠与盘符大小写", () => {
  expect(withRecentWorkspace([], "D:/GIT/foo/")).toEqual(["D:/GIT/foo"]);
  expect(withRecentWorkspace([], "d:\\GIT\\foo\\")).toEqual(["D:\\GIT\\foo"]);
});
