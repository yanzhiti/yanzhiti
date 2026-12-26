import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 更新内容弹窗的渲染回归：用户能看到的只有这一个界面，
 * 所以「版本号 / 当前版本标记 / 正文 / 空态 / 兜底说明」都要有断言，
 * 尤其要防止 i18n key 原样漏到界面上（`releaseNotes.xxx` 那种）。
 *
 * 与 media-setup-dialog.test.tsx 同样手工挂 DOM 全局（仓库没有 global-registrator），
 * 弹窗内容走 Radix Portal，所以断言取 document.body.textContent。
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
  "DOMRect",
  "CustomElementRegistry",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "KeyboardEvent",
  "FocusEvent",
  "InputEvent",
  "MutationObserver",
  "ResizeObserver",
  "NodeFilter",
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

type ReleaseNotesFixture = {
  currentVersion: string;
  available: boolean;
  fallback: boolean;
  entries: { version: string; date: string | null; body: string; sections: unknown[] }[];
};

let fixture: ReleaseNotesFixture = {
  currentVersion: "0.2.6",
  available: true,
  fallback: false,
  entries: [],
};

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getReleaseNotes: async () => fixture,
  },
}));

// Streamdown 在 happy-dom 里跑不动（异步插件 + 大量 DOM API），
// 这个用例只验弹窗结构，正文用占位渲染，内容原样透出即可被断言。
mock.module("./markdown", () => ({
  Markdown: ({ content }: { content: string }) => `[body]${content}`,
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { ReleaseNotesDialog } = await import("./release-notes-dialog");
const { translate } = await import("../../shared/i18n");

const zh = (key: string) => translate("zh", key);

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function renderDialog(since?: string) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(ReleaseNotesDialog, { open: true, since, onOpenChange: () => {} }),
      ),
    );
  });
  // 让 useQuery 的 promise 落地并触发一次重渲染。
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
  const text = document.body.textContent ?? "";
  await act(async () => {
    root.unmount();
  });
  container.remove();
  return text;
}

test("列出本次更新内容，并标记当前版本", async () => {
  fixture = {
    currentVersion: "0.2.6",
    available: true,
    fallback: false,
    entries: [
      { version: "0.2.6", date: "2026-12-03", body: "### 新增\n\n- 更新内容通知", sections: [] },
      { version: "0.2.5", date: "2026-12-01", body: "### 修复\n\n- 旧修复", sections: [] },
    ],
  };
  const text = await renderDialog("0.2.5");
  expect(text).toContain(zh("releaseNotes.title"));
  expect(text).toContain("v0.2.6");
  expect(text).toContain("v0.2.5");
  expect(text).toContain("2026-12-03");
  expect(text).toContain("[body]");
  expect(text).toContain("更新内容通知");
  // 只有当前版本那条带「当前版本」，且 key 没有漏到界面上
  expect(text.split(zh("releaseNotes.current")).length - 1).toBe(1);
  expect(text).not.toContain("releaseNotes.");
  expect(text).toContain(zh("releaseNotes.gotIt"));
});

test("当前版本没写进 CHANGELOG 时给出兜底说明", async () => {
  fixture = {
    currentVersion: "0.2.6",
    available: true,
    fallback: true,
    entries: [{ version: "0.2.5", date: null, body: "- 旧", sections: [] }],
  };
  const text = await renderDialog("0.2.6");
  expect(text).toContain(zh("releaseNotes.fallbackHint"));
  expect(text).not.toContain(zh("releaseNotes.current"));
});

test("安装包里没有更新日志时给出明确空态，而不是空白弹窗", async () => {
  fixture = { currentVersion: "0.2.6", available: false, fallback: false, entries: [] };
  const text = await renderDialog("0.2.5");
  expect(text).toContain(zh("releaseNotes.unavailable"));
});
