import { describe, expect, it } from "bun:test";
import { detectGitTimeoutMs } from "./git-timeout-detector";

describe("detectGitTimeoutMs", () => {
  it("init 返回 15s", () => {
    expect(detectGitTimeoutMs(["init", "--quiet"])).toBe(15_000);
  });

  it("config 返回 15s", () => {
    expect(detectGitTimeoutMs(["config", "core.worktree", "/foo"])).toBe(15_000);
  });

  it("rev-parse 返回 15s", () => {
    expect(detectGitTimeoutMs(["rev-parse", "HEAD"])).toBe(15_000);
  });

  it("diff 返回 30s", () => {
    expect(detectGitTimeoutMs(["diff", "--cached", "--name-only"])).toBe(30_000);
  });

  it("ls-files 返回 30s", () => {
    expect(detectGitTimeoutMs(["ls-files"])).toBe(30_000);
  });

  it("commit 返回 60s", () => {
    expect(detectGitTimeoutMs(["commit", "-m", "test"])).toBe(60_000);
  });

  it("add -A 返回 120s", () => {
    expect(detectGitTimeoutMs(["add", "-A"])).toBe(120_000);
  });

  it("add 无 -A 返回 60s", () => {
    expect(detectGitTimeoutMs(["add", "specific-file.txt"])).toBe(60_000);
  });

  it("add --all 返回 120s", () => {
    expect(detectGitTimeoutMs(["add", "--all"])).toBe(120_000);
  });

  it("read-tree 返回 120s", () => {
    expect(detectGitTimeoutMs(["read-tree", "--reset", "-u", "abc123"])).toBe(120_000);
  });

  it("reset 返回 120s", () => {
    expect(detectGitTimeoutMs(["reset", "--hard", "abc123"])).toBe(120_000);
  });

  it("gc 返回 180s", () => {
    expect(detectGitTimeoutMs(["gc", "--prune=now", "--quiet"])).toBe(180_000);
  });

  it("未知命令返回默认 60s", () => {
    expect(detectGitTimeoutMs(["unknown-command"])).toBe(60_000);
  });

  it("空 args 返回默认 60s", () => {
    expect(detectGitTimeoutMs([])).toBe(60_000);
  });
});
