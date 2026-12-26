/**
 * 元工具编译器（agent-tool-compiler.ts）单测。
 *
 * 重点测频繁子序列挖掘算法（mineFrequentSequences）：
 * - 滑窗枚举长度 2~5 的连续子序列
 * - 支持度过滤
 * - 最大频繁序列去重（被更长序列包含的短序列丢弃）
 */
import { describe, expect, test } from "bun:test";

import {
  mineFrequentSequences,
  compositeToolName,
  compositeDescription,
} from "./agent-tool-compiler";

describe("mineFrequentSequences", () => {
  test("挖掘高频连续子序列", () => {
    const trajectories = [
      ["grep", "read_file", "edit_file"],
      ["grep", "read_file", "edit_file"],
      ["grep", "read_file", "edit_file"],
      ["grep", "read_file", "edit_file"],
      ["grep", "read_file", "edit_file"],
      ["list_dir", "read_file"],
      ["list_dir", "read_file"],
      ["list_dir", "read_file"],
      ["list_dir", "read_file"],
      ["list_dir", "read_file"],
    ];
    const seqs = mineFrequentSequences(trajectories, { minSupport: 5 });
    // [grep, read_file, edit_file] 出现 5 次，应被挖出
    const found = seqs.find((s) => s.steps.join(",") === "grep,read_file,edit_file");
    expect(found).toBeDefined();
    expect(found!.support).toBe(5);
    expect(found!.confidence).toBe(0.5);

    // [list_dir, read_file] 出现 5 次，应被挖出
    const found2 = seqs.find((s) => s.steps.join(",") === "list_dir,read_file");
    expect(found2).toBeDefined();
    expect(found2!.support).toBe(5);
  });

  test("最大频繁序列去重：短序列被长序列包含时丢弃", () => {
    // [grep, read_file, edit_file] 出现 10 次
    // [grep, read_file] 也出现 10 次，但被前者包含，应被丢弃
    const trajectories: string[][] = [];
    for (let i = 0; i < 10; i++) {
      trajectories.push(["grep", "read_file", "edit_file"]);
    }
    const seqs = mineFrequentSequences(trajectories, { minSupport: 5 });
    const hasLong = seqs.some((s) => s.steps.join(",") === "grep,read_file,edit_file");
    const hasShort = seqs.some((s) => s.steps.join(",") === "grep,read_file");
    expect(hasLong).toBe(true);
    expect(hasShort).toBe(false);
  });

  test("支持度过滤：低于阈值的序列不出现", () => {
    const trajectories = [
      ["a", "b", "c"],
      ["a", "b", "c"],
      ["x", "y", "z"], // 只出现 1 次
    ];
    const seqs = mineFrequentSequences(trajectories, { minSupport: 2 });
    const hasAbc = seqs.some((s) => s.steps.join(",") === "a,b,c");
    const hasXyz = seqs.some((s) => s.steps.join(",") === "x,y,z");
    expect(hasAbc).toBe(true);
    expect(hasXyz).toBe(false);
  });

  test("空轨迹返回空", () => {
    const seqs = mineFrequentSequences([]);
    expect(seqs).toEqual([]);
  });

  test("长度限制：minLen=3 只挖 3+ 长度", () => {
    const trajectories: string[][] = [];
    for (let i = 0; i < 10; i++) {
      trajectories.push(["a", "b", "c", "d"]);
    }
    const seqs = mineFrequentSequences(trajectories, { minSupport: 5, minLen: 3, maxLen: 4 });
    // 应有 [a,b,c,d] 和 [a,b,c] / [b,c,d]，但不应有 [a,b]
    const hasAb = seqs.some((s) => s.steps.join(",") === "a,b");
    expect(hasAb).toBe(false);
    const hasAbcd = seqs.some((s) => s.steps.join(",") === "a,b,c,d");
    expect(hasAbcd).toBe(true);
  });

  test("不同序列不被互相包含", () => {
    const trajectories = [
      ["grep", "read_file", "edit_file"],
      ["grep", "read_file", "edit_file"],
      ["grep", "read_file", "edit_file"],
      ["grep", "read_file", "edit_file"],
      ["grep", "read_file", "edit_file"],
      ["list_dir", "glob", "read_file"],
      ["list_dir", "glob", "read_file"],
      ["list_dir", "glob", "read_file"],
      ["list_dir", "glob", "read_file"],
      ["list_dir", "glob", "read_file"],
    ];
    const seqs = mineFrequentSequences(trajectories, { minSupport: 5 });
    // 两个不同的 3-序列都应保留
    const hasSeq1 = seqs.some((s) => s.steps.join(",") === "grep,read_file,edit_file");
    const hasSeq2 = seqs.some((s) => s.steps.join(",") === "list_dir,glob,read_file");
    expect(hasSeq1).toBe(true);
    expect(hasSeq2).toBe(true);
  });
});

describe("compositeToolName", () => {
  test("生成复合工具名", () => {
    const name = compositeToolName(["grep", "read_file", "edit_file"]);
    expect(name).toMatch(/^composite_/);
    expect(name).toContain("grep");
    expect(name).toContain("read_file");
    expect(name).toContain("edit_file");
  });

  test("同名序列生成同名工具", () => {
    const name1 = compositeToolName(["grep", "read_file"]);
    const name2 = compositeToolName(["grep", "read_file"]);
    expect(name1).toBe(name2);
  });

  test("不同步骤名不碰撞（即使前缀相同）", () => {
    const name1 = compositeToolName(["read_file_from_disk", "write_file"]);
    const name2 = compositeToolName(["read_file_from_url", "write_file"]);
    expect(name1).not.toBe(name2);
  });
});

describe("compositeDescription", () => {
  test("生成包含步骤序列的描述", () => {
    const desc = compositeDescription(["grep", "read_file", "edit_file"]);
    expect(desc).toContain("grep → read_file → edit_file");
    expect(desc).toContain("3 个工具");
  });
});
