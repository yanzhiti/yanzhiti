import { afterAll, beforeAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 可编辑框全局右键菜单（EditContextMenu）的回归测试。
 *
 * 背景：webview 没有原生编辑菜单（右键无菜单），问答卡这类输入框里鼠标党没法粘贴。
 * 必须成立的行为：
 *   1. 右键点在可编辑框上弹菜单，粘贴把剪贴板内容插进框里；
 *   2. 右键点在非编辑区不接管（消息行有自己的菜单，其余区域保持现状）；
 *   3. 只读框不给剪切/粘贴；无选区不给剪切/复制；
 *   4. navigator.clipboard 不可用时回落主进程桥（RPC）。
 */

const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "Element",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "MutationObserver",
  "ResizeObserver",
  "requestAnimationFrame",
  "cancelAnimationFrame",
  "getComputedStyle",
  "matchMedia",
] as const;
const savedGlobals = new Map<string, unknown>();
for (const key of DOM_GLOBALS) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  savedGlobals.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

/** navigator.clipboard.readText 的返回值；null 表示读失败（回落主进程桥）。 */
let clipboardText: string | null = "剪贴板内容";
/** webviewClipboardRead（RPC 桥）的返回值；null 表示桥也失败。 */
let bridgeText: string | null = "桥接内容";
let bridgeReadCalls = 0;

/** happy-dom 自带 clipboard.readText（返回空串），会盖过我们想测的分支 —— 用 stub 整个替换掉。 */
function stubNavigatorClipboard(mode: "text" | "throw" | "absent") {
  const value =
    mode === "absent"
      ? undefined
      : {
          readText: async () => {
            if (mode === "throw") throw new Error("not allowed");
            return clipboardText;
          },
          writeText: async () => undefined,
        };
  Object.defineProperty(globalThis.navigator, "clipboard", { value, configurable: true });
}

mock.module("@lib/rpc", () => ({
  rpcClient: {
    webviewClipboardRead: async () => {
      bridgeReadCalls++;
      return bridgeText == null
        ? { ok: false, error: "bridge unavailable" }
        : { ok: true, text: bridgeText };
    },
    webviewClipboardWrite: async () => ({ ok: true }),
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { EditContextMenu } = await import("./edit-context-menu");

const savedExecCommand = document.execCommand;

beforeAll(() => {
  // happy-dom 没有 execCommand：stub 出浏览器主路径的行为（对聚焦的 input 做选区感知插入），
  // 让测试覆盖「execCommand 成功」这条真实 webview 走的路。
  document.execCommand = ((command: string, _ui: boolean, value?: string) => {
    if (command === "insertText") {
      const el = document.activeElement;
      if (el instanceof HTMLInputElement) {
        const start = el.selectionStart ?? el.value.length;
        const end = el.selectionEnd ?? el.value.length;
        el.value = el.value.slice(0, start) + (value ?? "") + el.value.slice(end);
        el.dispatchEvent(new Event("input", { bubbles: true }));
        return true;
      }
      return false;
    }
    return false;
  }) as typeof document.execCommand;
});

afterAll(() => {
  document.execCommand = savedExecCommand;
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

let mounted: { root: ReturnType<typeof createRoot>; container: HTMLElement } | null = null;

async function setup() {
  for (const el of Array.from(document.body.children)) el.remove();
  clipboardText = "剪贴板内容";
  bridgeText = "桥接内容";
  bridgeReadCalls = 0;
  stubNavigatorClipboard("text");
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(EditContextMenu, null));
  });
  mounted = { root, container };
  return {
    container,
    /** 建一个输入框（受控语义无关紧要，这里只验证 DOM 行为）。 */
    input(props: { value?: string; readOnly?: boolean } = {}) {
      const input = document.createElement("input");
      if (props.value !== undefined) input.value = props.value;
      if (props.readOnly) input.readOnly = true;
      container.appendChild(input);
      return input;
    },
    async rightClick(target: Element) {
      await act(async () => {
        target.dispatchEvent(
          new MouseEvent("contextmenu", {
            bubbles: true,
            cancelable: true,
            clientX: 30,
            clientY: 30,
          }),
        );
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
    },
    menu(): HTMLElement | null {
      return document.body.querySelector<HTMLElement>('[role="menu"]');
    },
    item(label: string): HTMLButtonElement | null {
      const menu = this.menu();
      if (!menu) return null;
      return (
        [...menu.querySelectorAll<HTMLButtonElement>('button[role="menuitem"]')].find(
          (b) => b.textContent === label,
        ) ?? null
      );
    },
    async click(button: HTMLButtonElement) {
      await act(async () => {
        button.click();
        // 粘贴是异步链（读剪贴板 → 恢复选区 → 插入），让微任务跑完
        await new Promise((resolve) => setTimeout(resolve, 0));
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
    },
    async unmount() {
      await act(async () => {
        root.unmount();
      });
      container.remove();
      mounted = null;
    },
  };
}

test("右键输入框弹菜单，粘贴走主进程桥静默插入并收起", async () => {
  const view = await setup();
  try {
    const input = view.input({ value: "hello" });
    input.focus();
    input.setSelectionRange(5, 5); // 光标在末尾

    await view.rightClick(input);
    const menu = view.menu();
    expect(menu).not.toBeNull();

    const paste = view.item("粘贴")!;
    expect(paste).not.toBeNull();
    expect(paste.disabled).toBe(false);
    // 无选区：剪切/复制应禁用
    expect(view.item("剪切")!.disabled).toBe(true);
    expect(view.item("复制")!.disabled).toBe(true);
    // 有内容：全选可用
    expect(view.item("全选")!.disabled).toBe(false);

    await view.click(paste);
    // 桥优先（静默粘贴，不触发 WebView2 剪贴板权限弹窗）：插的是桥接内容。
    expect(bridgeReadCalls).toBe(1);
    expect(input.value).toBe("hello桥接内容");
    expect(view.menu()).toBeNull();
    await view.unmount();
  } finally {
    if (mounted) await view.unmount();
  }
});

test("主进程桥不可用时回落 navigator.clipboard", async () => {
  const view = await setup();
  try {
    bridgeText = null; // 桥返回失败 → 回落浏览器剪贴板 API
    const input = view.input({ value: "" });
    input.focus();

    await view.rightClick(input);
    await view.click(view.item("粘贴")!);
    expect(input.value).toBe("剪贴板内容");
    await view.unmount();
  } finally {
    if (mounted) await view.unmount();
  }
});

test("只读框不给剪切/粘贴，右键非编辑区不接管", async () => {
  const view = await setup();
  try {
    const input = view.input({ value: "锁定", readOnly: true });
    await view.rightClick(input);
    expect(view.menu()).not.toBeNull();
    expect(view.item("粘贴")!.disabled).toBe(true);
    expect(view.item("剪切")!.disabled).toBe(true);
    await view.unmount();

    // 非编辑区：不 preventDefault、不出菜单
    const div = document.createElement("div");
    view.container.appendChild(div);
    await view.rightClick(div);
    expect(view.menu()).toBeNull();
    await view.unmount();
  } finally {
    if (mounted) await view.unmount();
  }
});
