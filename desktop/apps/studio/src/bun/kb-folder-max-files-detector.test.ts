import { describe, expect, it } from "bun:test";
import { getKbFolderMaxFiles } from "./kb-folder-max-files-detector";

describe("kb-folder-max-files-detector", () => {
  it("空目录→150", () => {
    expect(getKbFolderMaxFiles(0)).toBe(150);
  });

  it("少条目(<10)→150", () => {
    expect(getKbFolderMaxFiles(5)).toBe(150);
  });

  it("中等条目(10-50)→300", () => {
    expect(getKbFolderMaxFiles(10)).toBe(300);
    expect(getKbFolderMaxFiles(30)).toBe(300);
    expect(getKbFolderMaxFiles(50)).toBe(300);
  });

  it("多条目(>50)→500", () => {
    expect(getKbFolderMaxFiles(51)).toBe(500);
    expect(getKbFolderMaxFiles(100)).toBe(500);
  });
});
