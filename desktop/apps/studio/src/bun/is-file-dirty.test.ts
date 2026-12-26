import { describe, test, expect, beforeEach } from "bun:test";
import { isFileDirtyInEditor, setEditorStateQuery } from "./is-file-dirty";

describe("T6.2 isFileDirtyInEditor", () => {
  beforeEach(() => {
    setEditorStateQuery(async () => false);
  });

  test("文件打开未保存返回 true", async () => {
    setEditorStateQuery(async () => true);
    const r = await isFileDirtyInEditor("/path/to/dirty-file.ts");
    expect(r).toBe(true);
  });

  test("文件未打开返回 false", async () => {
    setEditorStateQuery(async () => false);
    const r = await isFileDirtyInEditor("/path/to/clean-file.ts");
    expect(r).toBe(false);
  });

  test("RPC 失败保守返回 true", async () => {
    setEditorStateQuery(async () => {
      throw new Error("RPC unavailable");
    });
    const r = await isFileDirtyInEditor("/path/to/file.ts");
    expect(r).toBe(true);
  });
});
