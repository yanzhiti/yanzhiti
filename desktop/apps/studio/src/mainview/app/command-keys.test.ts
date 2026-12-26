import { describe, expect, test } from "bun:test";

import { keyInputPayload } from "./command-keys";

/**
 * 指挥端键盘转发的事件归一（纯函数，见 ./command-keys.ts）。
 *
 * 回归：`e.key.length === 1` 一律按「文本键入」转发，修饰键被丢掉 —— 远控里按
 * ⌘C / Ctrl+C 只会往被控端敲一个 c（复制不了），⌘V 粘贴不了。规范：
 *   1. 无 Ctrl/Cmd/Alt 的单字符 → key-type（能输入中文/大写，shift 不算组合键）；
 *   2. 带 Ctrl/Cmd/Alt 的单字符 → key-press + modifiers（组合键必须整组转发）；
 *   3. 功能键（Enter / ArrowUp / F1…）→ key-press + modifiers，照旧。
 */
type KeyInput = { type: "key-type"; text: string } | { type: "key-press"; key: string; modifiers: string[] };

function ev(overrides: Partial<KeyboardEvent> & { key: string }): KeyboardEvent {
  return {
    key: overrides.key,
    ctrlKey: overrides.ctrlKey ?? false,
    altKey: overrides.altKey ?? false,
    shiftKey: overrides.shiftKey ?? false,
    metaKey: overrides.metaKey ?? false,
  } as KeyboardEvent;
}

describe("keyInputPayload", () => {
  test("普通单字符 → key-type", () => {
    expect(keyInputPayload(ev({ key: "a" }))).toEqual({ type: "key-type", text: "a" });
    expect(keyInputPayload(ev({ key: "中" }))).toEqual({ type: "key-type", text: "中" });
  });

  test("仅 shift 的单字符 → key-type（大写字母照常键入）", () => {
    expect(keyInputPayload(ev({ key: "A", shiftKey: true }))).toEqual({
      type: "key-type",
      text: "A",
    });
  });

  test("ctrl / cmd / alt + 单字符 → key-press 携带 modifiers", () => {
    expect(keyInputPayload(ev({ key: "c", ctrlKey: true }))).toEqual({
      type: "key-press",
      key: "c",
      modifiers: ["ctrl"],
    });
    expect(keyInputPayload(ev({ key: "v", metaKey: true }))).toEqual({
      type: "key-press",
      key: "v",
      modifiers: ["meta"],
    });
    expect(keyInputPayload(ev({ key: "c", metaKey: true, shiftKey: true }))).toEqual({
      type: "key-press",
      key: "c",
      modifiers: ["shift", "meta"],
    });
    expect(keyInputPayload(ev({ key: "Tab", altKey: true }))).toEqual({
      type: "key-press",
      key: "Tab",
      modifiers: ["alt"],
    });
  });

  test("功能键 → key-press 携带 modifiers", () => {
    expect(keyInputPayload(ev({ key: "Enter" }))).toEqual({
      type: "key-press",
      key: "Enter",
      modifiers: [],
    });
    expect(keyInputPayload(ev({ key: "ArrowUp", shiftKey: true }))).toEqual({
      type: "key-press",
      key: "ArrowUp",
      modifiers: ["shift"],
    });
  });
});
