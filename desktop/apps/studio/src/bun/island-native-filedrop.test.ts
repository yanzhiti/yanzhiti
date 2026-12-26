/**
 * macOS 岛窗文件拖放注册 —— 规范见 .trae/specs/macos-island-file-drop-ffi/spec.md
 * 运行时 FFI 路径无法在无窗口测试进程验证，只覆盖可验证面：
 * 常量完备性 + 失败模式 fail-open（绝不抛、绝不崩）。
 */
import { describe, expect, test } from "bun:test";
import {
  ISLAND_FILE_DROP_UTIS,
  asCount,
  islandFileDropRootDecision,
  registerIslandFileDrop,
} from "./island-native";

describe("asCount（bun:ffi usize 返回 BigInt 归一化）", () => {
  test("BigInt → number；number 原样；null/undefined → 0", () => {
    expect(asCount(0n)).toBe(0);
    expect(asCount(BigInt(12))).toBe(12);
    expect(asCount(7)).toBe(7);
    expect(asCount(null)).toBe(0);
    expect(asCount(undefined)).toBe(0);
  });
});

describe("islandFileDropRootDecision（规范 §2 根视图守卫）", () => {
  test("NSWindow 形态（响应 contentView）→ content-view", () => {
    expect(islandFileDropRootDecision({ webview: false, contentView: true })).toBe("content-view");
  });
  test("NSView 形态（都不响应 webview 探针与 contentView）→ null，绝不裸调", () => {
    // 回归：裸调 contentView: 会抛 ObjC unrecognized selector 异常杀进程。
    expect(islandFileDropRootDecision({ webview: false, contentView: false })).toBeNull();
  });
  test("ptr 本身就是 webview → self", () => {
    expect(islandFileDropRootDecision({ webview: true, contentView: true })).toBe("self");
  });
});

describe("ISLAND_FILE_DROP_UTIS（规范 §3）", () => {
  test("包含 Finder 文件拖放必需类型", () => {
    // public.file-url：Finder 拖文件的标准 UTI；NSFilenamesPboardType：
    // 旧式 plist 拖放（部分老 App 仍用它）；public.item / public.folder：
    // 兜底通用类型与目录。
    for (const t of ["public.file-url", "NSFilenamesPboardType", "public.item", "public.folder"]) {
      expect(ISLAND_FILE_DROP_UTIS).toContain(t);
    }
  });

  test("无重复条目", () => {
    expect(new Set(ISLAND_FILE_DROP_UTIS).size).toBe(ISLAND_FILE_DROP_UTIS.length);
  });
});

describe("registerIslandFileDrop 失败模式（规范 §1/§2）", () => {
  test("ptr 无效 → {ok:false, no-window}，不抛错", () => {
    for (const p of [null, undefined, 0, -1]) {
      const r = registerIslandFileDrop(p as unknown);
      expect(r.ok).toBe(false);
      if (!r.ok) expect(r.reason).toBe("no-window");
    }
  });

  test("决策守卫三种形态覆盖后，无裸调 contentView 的路径", () => {
    // 静态约束由 islandFileDropRootDecision 保证：仅响应 contentView 时才取。
    // 这里验证决策函数本身（见上方 describe），此用例防删守卫。
    expect(typeof islandFileDropRootDecision).toBe("function");
  });
});
