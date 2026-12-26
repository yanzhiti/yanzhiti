/**
 * 指挥端键盘转发的事件归一（纯函数）。
 *
 * 回归：旧实现 `e.key.length === 1` 一律按「文本键入」转发，修饰键被丢掉 ——
 * 远控里按 ⌘C / Ctrl+C 只会往被控端敲一个 c（复制不了），⌘V 粘贴不了。
 *
 * 规范：
 *   1. 无 Ctrl/Cmd/Alt 的单字符 → key-type（能输入中文/大写，shift 不算组合键）；
 *   2. 带 Ctrl/Cmd/Alt 的单字符 → key-press + modifiers（组合键必须整组转发）；
 *   3. 功能键（Enter / ArrowUp / F1…）→ key-press + modifiers，照旧。
 */
export type KeyInputPayload =
  | { type: "key-type"; text: string }
  | { type: "key-press"; key: string; modifiers: string[] };

export function keyInputPayload(e: {
  key: string;
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  metaKey: boolean;
}): KeyInputPayload {
  const modifiers: string[] = [];
  if (e.ctrlKey) modifiers.push("ctrl");
  if (e.altKey) modifiers.push("alt");
  if (e.shiftKey) modifiers.push("shift");
  if (e.metaKey) modifiers.push("meta");
  // Ctrl / Cmd / Alt 是组合键修饰符：单字符也必须整组转发，不能当文本键入。
  const hasComboMod = e.ctrlKey || e.metaKey || e.altKey;
  if (!hasComboMod && e.key.length === 1) {
    return { type: "key-type", text: e.key };
  }
  return { type: "key-press", key: e.key, modifiers };
}
