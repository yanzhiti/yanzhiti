import { describe, expect, test } from "bun:test";
import { existsSync, writeFileSync } from "fs";
import path from "path";

import { loadMarkdownDraft, saveMarkdownDraft } from "./markdown-draft";
import { getDataDir } from "./paths";

/**
 * 每个用例用独立的数据目录：草稿路径是 getDataDir("markdown")，
 * 共用目录会让「写坏文件」的用例读到别的用例留下的文件而假绿。
 */
function useTempDataDir(tag: string): string {
  const dir = path.join(
    getDataDir(".."),
    `md-draft-${tag}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
  );
  process.env.YANZHITI_DATA_DIR = dir;
  return dir;
}

function draftFile(): string {
  return path.join(getDataDir("markdown"), "draft.json");
}

describe("MD 编辑器草稿", () => {
  test("存了能读回来", () => {
    useTempDataDir("rt");
    const res = saveMarkdownDraft("# 标题\n\n正文", "我的文档");
    expect(res.ok).toBe(true);
    expect(existsSync(draftFile())).toBe(true);
    const draft = loadMarkdownDraft();
    expect(draft.content).toBe("# 标题\n\n正文");
    expect(draft.title).toBe("我的文档");
    expect(draft.updatedAt).toBeGreaterThan(0);
  });

  test("没有草稿时读出空文档而不是抛错", () => {
    useTempDataDir("empty");
    const draft = loadMarkdownDraft();
    expect(draft).toEqual({ content: "", title: "", updatedAt: 0 });
  });

  test("草稿文件损坏时降级成空文档，不让编辑器打不开", () => {
    useTempDataDir("broken");
    // 先落一个正常文件，确认路径可用，再把它写坏。
    saveMarkdownDraft("正常内容", "正常标题");
    expect(existsSync(draftFile())).toBe(true);
    writeFileSync(draftFile(), "{ 这不是合法 JSON", "utf8");
    expect(existsSync(draftFile())).toBe(true);

    const draft = loadMarkdownDraft();
    expect(draft.content).toBe("");
    expect(draft.title).toBe("");
  });

  test("超长内容与超长标题都被截断，避免草稿无限膨胀", () => {
    useTempDataDir("long");
    saveMarkdownDraft("x".repeat(600_000), "t".repeat(500));
    const draft = loadMarkdownDraft();
    expect(draft.content.length).toBe(500_000);
    expect(draft.title.length).toBe(200);
  });

  test("类型不对的字段被丢弃而不是写进 store", () => {
    useTempDataDir("badtype");
    saveMarkdownDraft("正常内容", "正常标题");
    writeFileSync(draftFile(), JSON.stringify({ content: 123, title: null }), "utf8");

    const draft = loadMarkdownDraft();
    expect(draft.content).toBe("");
    expect(draft.title).toBe("");
  });

  test("草稿落在数据目录里，不写进源码目录", () => {
    useTempDataDir("loc");
    saveMarkdownDraft("x", "y");
    expect(existsSync(draftFile())).toBe(true);
    expect(draftFile().includes(path.join("markdown", "draft.json"))).toBe(true);
  });
});
