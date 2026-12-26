/**
 * K1（第六批）：核心工具硬保留。
 * Z1 取证：CORE_TOOLS 仅 read_file/list_dir/glob/grep/think/ask_user/todo_write，
 * bash / write_file / edit_file / apply_patch 不在内 → 超窗裁剪（73→7）把它们裁掉，
 * 模型调用即"Tool bash not found"，且 not found 照样计入 200 上限（Z2）。
 * 修复：执行/读写类工具无条件保留，trim 后集合 ⊇ coreTools。
 */
import { describe, expect, test } from "bun:test";
import { trimToolsForOverflow, CORE_TOOLS_HARD_KEEP } from "./agent-router";

const EXEC_READ_WRITE = [
  "bash", "write_file", "edit_file", "apply_patch",
  "read_file", "list_dir", "glob", "grep", "think", "ask_user", "todo_write",
];

describe("K1 核心执行/读写工具硬保留", () => {
  test("硬保留集覆盖执行/读写类（含 bash/write_file/edit_file）", () => {
    for (const n of EXEC_READ_WRITE) expect(CORE_TOOLS_HARD_KEEP).toContain(n);
  });

  test("裁剪后 coreTools 全在，且工具数 ≥ coreTools 长度（本轮 used 为空）", () => {
    const others = Array.from({ length: 50 }, (_, i) => ({ name: `extra_${i}` }));
    const full = [...CORE_TOOLS_HARD_KEEP.map((n) => ({ name: n })), ...others];
    const result = trimToolsForOverflow(full, []);
    expect(result).not.toBeNull();
    const names = new Set(result!.map((t) => t.name));
    for (const c of CORE_TOOLS_HARD_KEEP) expect(names.has(c)).toBe(true);
    expect(result!.length).toBeGreaterThanOrEqual(CORE_TOOLS_HARD_KEEP.length);
    expect(names.has("bash")).toBe(true);
    expect(names.has("write_file")).toBe(true);
    expect(names.has("extra_20")).toBe(false); // 非核心没用过仍被裁
  });

  test("本轮完全没用过 bash 时，裁剪也不移除它（修 'Tool bash not found' 回归）", () => {
    const full = [
      ...CORE_TOOLS_HARD_KEEP.map((n) => ({ name: n })),
      ...Array.from({ length: 30 }, (_, i) => ({ name: `x${i}` })),
    ];
    const result = trimToolsForOverflow(full, new Set());
    expect(new Set(result!.map((t) => t.name)).has("bash")).toBe(true);
  });

  test("弱模型长任务工具 checkpoint/rewind/search_history 超窗裁剪后不得被 stub 化（452 回归）", () => {
    const full = [
      ...CORE_TOOLS_HARD_KEEP.map((n) => ({ name: n })),
      ...Array.from({ length: 30 }, (_, i) => ({ name: `x${i}` })),
    ];
    const result = trimToolsForOverflow(full, new Set());
    const names = new Set(result!.map((t) => t.name));
    for (const n of ["checkpoint", "rewind", "search_history"]) {
      expect(names.has(n)).toBe(true);
    }
  });
});
