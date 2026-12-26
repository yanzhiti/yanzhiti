import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 回归测试：首次引导-远程流程里，切换服务商不再把页面打崩。
 *
 * 背景（1000 轮模拟用户测试 seed 20261014 抓到）：进入「填入 API Key」步骤后，
 * 往 Select 的隐藏输入框（Base UI 为表单自动填充渲染的 visually-hidden input）
 * 打字会 forceMount 打开下拉（items 注册进 map）；随后点另一个服务商选项时，
 * 模型 Select 的选项集合随服务商切换而变化，Base UI 的 SelectPositioner 发现
 * 「当前选中值已不在选项里」，会 setValue(null) 发出清空信号。remote-flow 原样
 * onValueChange={setModelName}，null 流进 state，渲染时 modelName.trim() 抛
 * "null is not an object" 整页崩溃。修复：把 null/undefined 收敛为空串。
 */

const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "sessionStorage",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "HTMLTextAreaElement",
  "HTMLSelectElement",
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
{
  const ElProto = (globalThis as unknown as { Element?: { prototype: Record<string, unknown> } })
    .Element?.prototype;
  if (ElProto) {
    if (typeof ElProto.hasPointerCapture !== "function") {
      ElProto.hasPointerCapture = () => false;
      ElProto.setPointerCapture = () => {};
      ElProto.releasePointerCapture = () => {};
    }
    if (typeof ElProto.scrollIntoView !== "function") ElProto.scrollIntoView = () => {};
  }
}

function magic(): unknown {
  const fn = function () {} as unknown as Record<string, unknown>;
  return new Proxy(fn, {
    get(_t, prop) {
      if (prop === Symbol.iterator) return function* () {};
      if (prop === "then") return undefined;
      if (prop === "length") return 0;
      if (prop === "map" || prop === "filter" || prop === "slice") return () => [];
      if (prop === "find" || prop === "some" || prop === "every") return () => undefined;
      if (prop === "toString") return () => "";
      if (prop === Symbol.toPrimitive) return () => 0;
      if (prop === "valueOf") return () => 0;
      if (typeof prop === "symbol") return undefined;
      return magic();
    },
    apply() {
      return magic();
    },
  });
}
const RESPONSE_DEFAULTS: Record<string, unknown> = {
  ok: true,
  settings: {},
  models: [],
  items: [],
  list: [],
  data: [],
  providers: [],
  servers: [],
  total: 0,
  status: "stopped",
};
const fallbackResponse = new Proxy(RESPONSE_DEFAULTS, {
  get(t, prop) {
    if (prop in t) return t[prop as string];
    return magic();
  },
});
mock.module("@lib/rpc", () => ({
  rpcClient: new Proxy(
    {
      getSettings: async () => ({ settings: {} }),
      updateSettings: async () => ({ settings: {} }),
    } as Record<string, unknown>,
    {
      get(t, prop) {
        if (typeof prop !== "string") return undefined;
        if (prop in t) return t[prop as string];
        return async () => fallbackResponse;
      },
    },
  ),
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { RemoteFlow } = await import("./setup-screen/remote-flow");
const { useUILang } = await import("@stores/ui-lang");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function flush(times = 3) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

/** React 受控输入必须走原型上的原生 setter 才会进 state。 */
function setNativeValue(el: HTMLInputElement, value: string): void {
  const proto = (globalThis as unknown as { HTMLInputElement: { prototype: unknown } })
    .HTMLInputElement.prototype;
  const desc = Object.getOwnPropertyDescriptor(proto as object, "value");
  if (desc?.set) (desc.set as (v: string) => void).call(el, value);
  else el.value = value;
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

async function mountRemoteFlow() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(
          RemoteFlow as never,
          {
            onComplete: () => {},
            onSwitchToLocal: () => {},
          } as never,
        ),
      ),
    );
  });
  await flush();
  return {
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
      document.body.innerHTML = "";
    },
  };
}

test("回归：引导-远程流程切换服务商不再抛 null is not an object（modelName.trim）", async () => {
  // 固定中文，保证按钮/选项文案确定
  await act(async () => {
    useUILang.setState({ lang: "zh" });
  });
  const { cleanup } = await mountRemoteFlow();
  const problems: string[] = [];

  // 第一步：点「下一步：填入 API Key」进入 credentials 步骤
  const nextBtn = [...document.querySelectorAll("button")].find((b) =>
    (b.textContent ?? "").includes("填入 API Key"),
  ) as HTMLElement | undefined;
  if (!nextBtn) {
    problems.push("找不到「下一步：填入 API Key」按钮");
    await cleanup();
    expect(problems).toEqual([]);
    return;
  }
  await act(async () => {
    nextBtn.click();
  });
  await flush();

  // 第二步：往 Select 的隐藏输入框打字（Base UI 的 autofill 通道）。
  // 这会 forceMount 下拉、把 items 注册进 map——崩溃路径的前置条件。
  const hiddenInputs = [
    ...document.querySelectorAll<HTMLInputElement>('input[id$="-hidden-input"]'),
  ];
  if (hiddenInputs.length < 2) {
    problems.push(`预期 2 个 Select 隐藏输入框，实际 ${hiddenInputs.length} 个`);
  }
  for (const input of hiddenInputs) {
    try {
      await act(async () => {
        setNativeValue(input, "模拟用户输入");
      });
      await flush(1);
    } catch (err) {
      problems.push(`往隐藏输入框打字抛异常: ${err instanceof Error ? err.stack : String(err)}`);
    }
  }

  // 第三步：点一个非默认服务商的选项（如 OpenRouter）→ 模型选项集合随服务商切换
  // → Base UI 发现旧选中值不在新选项里 → setValue(null) → onValueChange(null)
  const options = [...document.querySelectorAll('[role="option"]')] as HTMLElement[];
  const openRouter = options.find((o) => (o.textContent ?? "").includes("OpenRouter"));
  const target = openRouter ?? options[1];
  if (!target) {
    problems.push("服务商下拉里找不到 OpenRouter 选项");
  } else {
    try {
      await act(async () => {
        target.click();
      });
      await flush(2);
    } catch (err) {
      problems.push(`切换服务商抛异常: ${err instanceof Error ? err.stack : String(err)}`);
    }
  }

  // 第四步：页面必须还活着——有渲染内容、无脏值
  const text = document.body.textContent ?? "";
  if (!text.trim()) problems.push("切换服务商后页面渲染为空");
  if (/\bundefined\b/.test(text)) problems.push("切换服务商后界面出现 undefined");
  if (/\bNaN\b/.test(text)) problems.push("切换服务商后界面出现 NaN");

  await cleanup();
  expect(problems).toEqual([]);
}, 60_000);
