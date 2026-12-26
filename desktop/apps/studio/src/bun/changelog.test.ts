import { describe, expect, test } from "bun:test";

import { changelogSearchPaths, listReleaseNotes, previousReleaseVersion, selectReleaseNotes, summarizeReleaseNote } from "./changelog";
import type { ChangelogEntry } from "../shared/changelog";
import { compareVersions } from "../shared/version";

function entry(version: string): ChangelogEntry {
  return { version, date: null, body: `### Added\n\n- ${version} 的功能\n`, sections: [{ heading: "Added", bullets: [`${version} 的功能`] }] };
}

const ENTRIES = [entry("0.2.6"), entry("0.2.5"), entry("0.2.4"), entry("0.2.3")];

describe("selectReleaseNotes", () => {
  test("since = 升级前版本：把中间跳过的版本一起列出", () => {
    const result = selectReleaseNotes(ENTRIES, { since: "0.2.3" });
    expect(result.fallback).toBe(false);
    expect(result.entries.map((item) => item.version)).toEqual(["0.2.6", "0.2.5", "0.2.4"]);
  });

  test("当前版本没写进 CHANGELOG 时退回最近几条并标记 fallback", () => {
    const result = selectReleaseNotes(ENTRIES, { since: "0.2.6" });
    expect(result.fallback).toBe(true);
    expect(result.entries.map((item) => item.version)).toEqual(["0.2.6", "0.2.5", "0.2.4"]);
  });

  test("没有任何版本段时 fallback 为 false（没人可回退）", () => {
    const result = selectReleaseNotes([], { since: "0.2.6" });
    expect(result).toEqual({ entries: [], fallback: false });
  });

  test("不传 since 时按文件顺序取最近若干条并遵守 limit", () => {
    const result = selectReleaseNotes(ENTRIES, { limit: 2 });
    expect(result.fallback).toBe(false);
    expect(result.entries.map((item) => item.version)).toEqual(["0.2.6", "0.2.5"]);
  });

  test("带 v 前缀的 since 等价", () => {
    expect(selectReleaseNotes(ENTRIES, { since: "v0.2.5" }).entries.map((e) => e.version)).toEqual([
      "0.2.6",
    ]);
  });
});

describe("真实 CHANGELOG 读取（源码运行形态）", () => {
  test("能找到仓库根的 CHANGELOG.md 并解析出已发布版本段", () => {
    const result = listReleaseNotes();
    expect(result.available).toBe(true);
    expect(result.entries.length).toBeGreaterThan(0);
    // [Unreleased] 是还没发布的内容，不能出现在「本次更新了什么」里。
    expect(result.entries.every((item) => !/^unreleased$/i.test(item.version))).toBe(true);
  });

  test("since 过滤出的条目都比它新", () => {
    const since = "0.0.1";
    const result = listReleaseNotes({ since });
    expect(result.entries.length).toBeGreaterThan(0);
    for (const item of result.entries) {
      expect(compareVersions(item.version, since)).toBeGreaterThan(0);
    }
  });

  test("路径候选里包含打包形态（bun/CHANGELOG.md，按 import.meta.dir 解析）", () => {
    const candidates = changelogSearchPaths();
    expect(candidates[0]!.endsWith("CHANGELOG.md")).toBe(true);
    expect(candidates[0]).not.toContain(".changelog");
  });

  test("版本号能对上时给出分类计数（供通知摘要）", () => {
    const version = listReleaseNotes().entries[0]!.version;
    const summary = summarizeReleaseNote(version);
    expect(summary).not.toBeNull();
    expect(Array.isArray(summary!.counts)).toBe(true);
  });

  test("不存在的版本返回 null", () => {
    expect(summarizeReleaseNote("999.999.999")).toBeNull();
  });

  test("previousReleaseVersion 给出比给定版本旧的最新一段（起点未知时当 since）", () => {
    expect(previousReleaseVersion("0.1.1")).toBe("0.1.0");
    // 比 CHANGELOG 里最早的版本还旧：没有更早的段落
    expect(previousReleaseVersion("0.0.1")).toBeNull();
  });
});
