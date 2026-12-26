import { useEffect, useMemo, useRef, useState } from "react";

import { readClipboardText, writeClipboardText } from "@lib/clipboard";
import { useT } from "@stores/ui-lang";
import { usePiContextMenu, type PiMenuItem } from "./pi-menu";

/**
 * 可编辑框的全局右键菜单（剪切 / 复制 / 粘贴 / 全选）。
 *
 * 为什么需要：webview 不带原生编辑菜单（右键无菜单），Ctrl+V 虽然能用，
 * 但鼠标党在问答卡、设置表单这些输入框里右键想粘贴时没有任何入口。
 * 这个组件挂在 document 上统一接管"右键点在可编辑框上"的场景 ——
 * 一次性覆盖主输入框、问答卡、设置页所有输入框，而不是给某个框单独打补丁。
 *
 * 粘贴的落点：打开菜单时就地保存目标框的焦点与选区，执行时先恢复再插入 ——
 * 这样即使焦点被菜单抢走（或走异步剪贴板桥），插入位置也不会丢。
 */

type EditableEl = HTMLInputElement | HTMLTextAreaElement | HTMLElement;

const TEXT_LIKE_INPUT_TYPES = new Set([
  "",
  "text",
  "search",
  "url",
  "tel",
  "password",
  "email",
  "number",
]);

function editableOf(target: EventTarget | null): EditableEl | null {
  if (!(target instanceof HTMLElement)) return null;
  if (target instanceof HTMLTextAreaElement) return target;
  if (target instanceof HTMLInputElement) {
    return TEXT_LIKE_INPUT_TYPES.has(target.type.toLowerCase()) ? target : null;
  }
  return target.isContentEditable ? target : null;
}

function isTextField(el: EditableEl): el is HTMLInputElement | HTMLTextAreaElement {
  return el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement;
}

/** 输入类元素的选区（contenteditable 用 window selection）。 */
function hasSelection(el: EditableEl): boolean {
  if (isTextField(el)) return (el.selectionStart ?? 0) !== (el.selectionEnd ?? 0);
  const sel = window.getSelection();
  return Boolean(sel && !sel.isCollapsed && sel.rangeCount > 0);
}

/** 保存焦点与选区：菜单执行动作前先恢复，粘贴/剪切才有正确落点。 */
function saveSelection(el: EditableEl): (() => void) | null {
  if (isTextField(el)) {
    const start = el.selectionStart;
    const end = el.selectionEnd;
    const dir = el.selectionDirection ?? "none";
    if (start == null || end == null) return null; // number/email 等不支持选区的类型
    return () => {
      el.focus();
      try {
        el.setSelectionRange(start, end, dir);
      } catch {
        // 某些 input 类型 setSelectionRange 会抛，落点退化到光标默认位置
      }
    };
  }
  const sel = window.getSelection();
  const ranges = sel && sel.rangeCount > 0 ? [sel.getRangeAt(0).cloneRange()] : [];
  return () => {
    el.focus();
    const s = window.getSelection();
    if (!s) return;
    s.removeAllRanges();
    for (const range of ranges) s.addRange(range);
  };
}

// readClipboard / writeClipboard 已抽到 @lib/clipboard（主进程桥 + navigator
// 双通道，消息复制等更多入口共用）；这里保留旧别名以便菜单动作代码不动。
const readClipboard = readClipboardText;
const writeClipboard = writeClipboardText;

/** execCommand 的安全封装：happy-dom / 老引擎上可能不存在，缺了按失败处理走兜底。 */
function exec(command: string, value?: string): boolean {
  try {
    return document.execCommand?.(command, false, value) ?? false;
  } catch {
    return false;
  }
}

/** 在恢复好的选区处插入文本：execCommand 优先（触发 input 事件，React 受控组件直接跟上）；失败再用 setRangeText 兜底。 */
function insertText(el: EditableEl, text: string): boolean {
  if (exec("insertText", text)) return true;
  if (!isTextField(el)) return false;
  const start = el.selectionStart ?? el.value.length;
  const end = el.selectionEnd ?? el.value.length;
  el.setRangeText(text, start, end, "end");
  el.dispatchEvent(new Event("input", { bubbles: true }));
  return true;
}

function deleteSelection(el: EditableEl): void {
  if (!exec("delete")) {
    if (!isTextField(el)) return;
    const start = el.selectionStart ?? 0;
    const end = el.selectionEnd ?? 0;
    el.setRangeText("", start, end, "end");
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }
}

function selectedText(el: EditableEl): string {
  if (isTextField(el)) {
    const { start, end } = { start: el.selectionStart ?? 0, end: el.selectionEnd ?? 0 };
    return start === end ? "" : el.value.slice(start, end);
  }
  return window.getSelection()?.toString() ?? "";
}

export function EditContextMenu() {
  const t = useT();
  const targetRef = useRef<EditableEl | null>(null);
  const restoreRef = useRef<(() => void) | null>(null);
  // 打开那一刻的能力快照：菜单项的禁用态按它渲染（只读框允许复制/全选，不给剪切/粘贴）。
  const [snapshot, setSnapshot] = useState({ readOnly: false, selected: false, empty: true });

  const items: PiMenuItem[] = useMemo(
    () => [
      {
        type: "item" as const,
        key: "cut",
        label: t("edit.menu.cut"),
        disabled: snapshot.readOnly || !snapshot.selected,
        onSelect: () => {
          const el = targetRef.current;
          const restore = restoreRef.current;
          if (!el || !restore) return;
          const text = selectedText(el);
          restore();
          void (async () => {
            if (!(await writeClipboard(text))) return;
            deleteSelection(el);
          })();
        },
      },
      {
        type: "item" as const,
        key: "copy",
        label: t("edit.menu.copy"),
        disabled: !snapshot.selected,
        onSelect: () => {
          const el = targetRef.current;
          const restore = restoreRef.current;
          if (!el || !restore) return;
          restore();
          if (exec("copy")) return;
          const text = selectedText(el);
          if (text) void writeClipboard(text);
        },
      },
      { type: "separator" as const, key: "sep-clipboard" },
      {
        type: "item" as const,
        key: "paste",
        label: t("edit.menu.paste"),
        disabled: snapshot.readOnly,
        onSelect: () => {
          const el = targetRef.current;
          const restore = restoreRef.current;
          if (!el || !restore) return;
          void (async () => {
            const text = await readClipboard();
            if (text == null) return;
            restore();
            insertText(el, text);
          })();
        },
      },
      { type: "separator" as const, key: "sep-select" },
      {
        type: "item" as const,
        key: "selectAll",
        label: t("edit.menu.selectAll"),
        disabled: snapshot.empty,
        onSelect: () => {
          const el = targetRef.current;
          if (!el) return;
          el.focus();
          if (isTextField(el)) el.select();
          else exec("selectAll");
        },
      },
    ],
    [snapshot, t],
  );

  const { openAt, node } = usePiContextMenu(items);

  useEffect(() => {
    const onContextMenu = (event: MouseEvent) => {
      const el = editableOf(event.target);
      if (!el) return; // 非编辑区不接管：消息行有自己的菜单，其余区域保持现状
      event.preventDefault();
      event.stopPropagation();
      targetRef.current = el;
      restoreRef.current = saveSelection(el);
      const readOnly = isTextField(el) ? el.readOnly : false;
      setSnapshot({
        readOnly,
        selected: hasSelection(el),
        empty: isTextField(el) ? el.value.length === 0 : el.textContent?.length === 0,
      });
      openAt(event.clientX, event.clientY);
    };
    document.addEventListener("contextmenu", onContextMenu, true);
    return () => document.removeEventListener("contextmenu", onContextMenu, true);
  }, [openAt]);

  return node;
}
