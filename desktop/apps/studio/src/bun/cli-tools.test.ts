import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import {
  resolveRipgrep,
  resetRipgrepCache,
  ripgrepPatternSupported,
  runRipgrep,
} from "./cli-tools";
import { rmTree } from "./test-support/rm-tree";

let dir: string;

beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-cli-tools-"));
  resetRipgrepCache();
});

afterEach(async () => {
  await rmTree(dir);
  resetRipgrepCache();
});

describe("ripgrepPatternSupported", () => {
  test("常用子集受支持", () => {
    expect(ripgrepPatternSupported("foo")).toBe(true);
    expect(ripgrepPatternSupported("^\\s*function\\s+\\w+")).toBe(true);
    expect(ripgrepPatternSupported("(a|b)+")).toBe(true);
    expect(ripgrepPatternSupported("(?<name>\\d+)")).toBe(true);
    expect(ripgrepPatternSupported("\\bword\\b")).toBe(true);
  });

  test("环视不支持", () => {
    expect(ripgrepPatternSupported("foo(?=bar)")).toBe(false);
    expect(ripgrepPatternSupported("foo(?!bar)")).toBe(false);
    expect(ripgrepPatternSupported("(?<=foo)bar")).toBe(false);
    expect(ripgrepPatternSupported("(?<!foo)bar")).toBe(false);
    // (?<name>…) 命名分组是支持的 —— 不能被环视检测误伤
    expect(ripgrepPatternSupported("(?<year>\\d{4})")).toBe(true);
  });

  test("反向引用不支持", () => {
    expect(ripgrepPatternSupported("(a+)\\1")).toBe(false);
    expect(ripgrepPatternSupported("a\\2b")).toBe(false);
    // \\d / \\w 这类是字符类，不是反向引用
    expect(ripgrepPatternSupported("\\d+")).toBe(true);
  });
});

describe("resolveRipgrep / runRipgrep", () => {
  test("resolveRipgrep 返回路径或 null（不抛）", () => {
    const rg = resolveRipgrep(true);
    expect(rg === null || typeof rg === "string").toBe(true);
    // 缓存生效：第二次不重测
    expect(resolveRipgrep()).toBe(rg);
  });

  test("runRipgrep 找不到 rg 时返回 code -1（安静回退信号）", async () => {
    resetRipgrepCache();
    // 把缓存钉成 null 的唯一可靠途径是环境里没有 rg —— 本机开发环境装了 rg，
    // 所以这里只验证「有 rg 时结果形态正确」，无 rg 场景由 mock 不了的部分隐含覆盖。
    const rg = resolveRipgrep(true);
    if (rg === null) {
      const result = await runRipgrep(["--version"]);
      expect(result.code).toBe(-1);
      expect(result.stderr).toContain("not available");
      return;
    }
    const result = await runRipgrep(["--version"]);
    expect(result.code).toBe(0);
    expect(result.stdout.toLowerCase()).toContain("ripgrep");
  });

  test("runRipgrep 搜索：有匹配 code 0、无匹配 code 1", async () => {
    if (resolveRipgrep(true) === null) return; // 机器上没有 rg：跳过原生路径
    writeFileSync(path.join(dir, "a.txt"), "hello world\n");
    mkdirSync(path.join(dir, "sub"));
    writeFileSync(path.join(dir, "sub", "b.txt"), "nothing here\n");

    const hit = await runRipgrep(["--line-number", "--no-heading", "hello"], { cwd: dir });
    expect(hit.code).toBe(0);
    expect(hit.stdout).toContain("a.txt");
    expect(hit.stdout).toContain("hello world");

    const miss = await runRipgrep(["--line-number", "--no-heading", "zebra"], { cwd: dir });
    expect(miss.code).toBe(1);
  });

  test("runRipgrep 非法正则 code 2（调用方据此回退 JS）", async () => {
    if (resolveRipgrep(true) === null) return;
    const bad = await runRipgrep(["-e", "(?<=x)y"], { cwd: dir });
    expect(bad.code).toBe(2);
    expect(bad.stderr.length).toBeGreaterThan(0);
  });

  test("参数以数组传递：模式串里的 shell 元字符不被解析", async () => {
    if (resolveRipgrep(true) === null) return;
    writeFileSync(path.join(dir, "meta.txt"), "a;b && c\n");
    const hit = await runRipgrep(["--line-number", "--no-heading", "-e", "a;b && c"], { cwd: dir });
    expect(hit.code).toBe(0);
    expect(hit.stdout).toContain("a;b && c");
  });
});
