import { describe, test, expect, beforeEach } from "bun:test";
import { useEditorStateStore } from "./editor-state";

describe("T6.1 编辑器状态 Store", () => {
  beforeEach(() => {
    useEditorStateStore.setState({ openFiles: new Map() });
  });

  test("打开文件初始 dirty=false", () => {
    useEditorStateStore.getState().openFile("/abs/path.ts");
    expect(useEditorStateStore.getState().isDirty("/abs/path.ts")).toBe(false);
  });

  test("修改后 dirty=true", () => {
    useEditorStateStore.getState().openFile("/abs/path.ts");
    useEditorStateStore.getState().markDirty("/abs/path.ts", true);
    expect(useEditorStateStore.getState().isDirty("/abs/path.ts")).toBe(true);
  });

  test("保存后 dirty=false", () => {
    useEditorStateStore.getState().openFile("/abs/path.ts");
    useEditorStateStore.getState().markDirty("/abs/path.ts", true);
    useEditorStateStore.getState().markDirty("/abs/path.ts", false);
    expect(useEditorStateStore.getState().isDirty("/abs/path.ts")).toBe(false);
  });

  test("关闭文件后 isDirty=false", () => {
    useEditorStateStore.getState().openFile("/abs/path.ts");
    useEditorStateStore.getState().markDirty("/abs/path.ts", true);
    useEditorStateStore.getState().closeFile("/abs/path.ts");
    expect(useEditorStateStore.getState().isDirty("/abs/path.ts")).toBe(false);
  });

  test("未打开文件 isDirty=false", () => {
    expect(useEditorStateStore.getState().isDirty("/not/open.ts")).toBe(false);
  });
});
