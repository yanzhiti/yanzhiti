import { describe, expect, test } from "bun:test";
import { readFileProgressNote } from "./agent-tools";

/**
 * D1（脚手架重构阶段1）：read_file 进度回告。
 * conv44 实测：弱模型卡死在 read_file(offset:1095,limit:200) 重复 8+ 次，
 * 因为它不会递增 offset、也不知道读到了哪。回告文本把"读到哪/共多少/下次从哪"钉给模型。
 */
describe("read_file 进度回告", () => {
  test("全量读（无 offset/limit，读到末尾）→ 明确'已读完整文件，无需重复读取'", () => {
    const note = readFileProgressNote({ totalLines: 1800, startLine: 1, endLine: 1800 });
    expect(note).toContain("1800");
    expect(note).toMatch(/完整|末尾|读完/);
    expect(note).toMatch(/无需.*重复|不必.*再读|不要.*重复/);
  });

  test("分段读（未到末尾）→ 给出下次 offset（B+1）与总行数", () => {
    const note = readFileProgressNote({ totalLines: 1800, startLine: 1095, endLine: 1294 });
    expect(note).toContain("1800");
    expect(note).toContain("1295"); // 下次 offset = endLine+1
    expect(note).toMatch(/下次|继续/);
  });

  test("分段读恰好到末尾 → 也判为完整，不给误导性的'下次 offset'", () => {
    const note = readFileProgressNote({ totalLines: 300, startLine: 101, endLine: 300 });
    expect(note).toMatch(/完整|末尾|读完/);
    expect(note).not.toContain("下次");
  });

  test("空文件/单行不崩", () => {
    expect(() => readFileProgressNote({ totalLines: 1, startLine: 1, endLine: 1 })).not.toThrow();
  });
});
