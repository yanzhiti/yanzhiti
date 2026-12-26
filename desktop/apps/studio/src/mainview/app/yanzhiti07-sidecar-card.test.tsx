import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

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

type ViewResponse = Record<string, unknown>;
let viewResponse: ViewResponse = {};
let toggleResult: Record<string, unknown> = { ok: true, status: { state: "stopped" } };
const toggleCalls: boolean[] = [];

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getYanzhiti07SidecarStatus: async () => viewResponse,
    setYanzhiti07SidecarEnabled: async ({ enabled }: { enabled: boolean }) => {
      toggleCalls.push(enabled);
      return toggleResult;
    },
    updateSettings: async () => ({ settings: {} }),
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { Yanzhiti07SidecarCard } = await import("./yanzhiti07-sidecar-card");

let root: ReturnType<typeof createRoot> | null = null;
let container: HTMLElement | null = null;

afterEach(async () => {
  await act(async () => {
    root?.unmount();
  });
  root = null;
  container?.remove();
  container = null;
  toggleCalls.length = 0;
  toggleResult = { ok: true, status: { state: "stopped" } };
  document.body.innerHTML = "";
});

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function flush() {
  for (let i = 0; i < 3; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

async function renderCard(view: ViewResponse) {
  viewResponse = view;
  container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchInterval: false } },
  });
  root = createRoot(container);
  await act(async () => {
    root?.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(Yanzhiti07SidecarCard, {}),
      ),
    );
  });
  await flush();
  return container;
}

test("默认关闭视图：展示已关闭/未运行，点击开关调用 setYanzhiti07SidecarEnabled(true)", async () => {
  const el = await renderCard({
    status: { state: "disabled", reason: null, port: null, pid: null },
    config: { mode: "disabled", port: "8655", repoDir: "", pythonConfigured: false },
    health: null,
    rsi: null,
  });
  const card = el.querySelector('[data-testid="yanzhiti07-sidecar-card"]');
  expect(card?.getAttribute("data-sidecar-state")).toBe("disabled");
  expect(el.textContent).toContain("已关闭");
  const toggle = el.querySelector('[data-testid="yanzhiti07-sidecar-toggle"]') as HTMLButtonElement;
  expect(toggle).toBeTruthy();
  await act(async () => {
    toggle.click();
  });
  await flush();
  expect(toggleCalls).toEqual([true]);
});

test("运行中视图：展示健康探针与 /api/rsi/status 摘要（阶段/轮次/端口/pid）", async () => {
  toggleResult = { ok: true, status: { state: "running" } };
  const el = await renderCard({
    status: { state: "running", reason: null, port: 8655, pid: 4321 },
    config: { mode: "enabled", port: "8655", repoDir: "D:\\GIT\\YANZHITI\\MERGED\\backend", pythonConfigured: true },
    health: { ok: true, status: 200, state: "running", elapsedMs: 12 },
    rsi: {
      ok: true,
      state: "running",
      port: 8655,
      status: 200,
      elapsedMs: 30,
      data: { phase: "idle", current_round: 7 },
    },
    models: {
      from07: { ok: true, endpoint: "/api/local-models/models", models: ["07-model-a", "shared-model"] },
      fromDesk: { ok: true, localOnly: true, gatewayRunning: false, models: ["desk-model-x", "shared-model"] },
      diff: { onlyIn07: ["07-model-a"], onlyInDesk: ["desk-model-x"], common: ["shared-model"] },
    },
  });
  expect(el.querySelector('[data-testid="yanzhiti07-sidecar-card"]')?.getAttribute("data-sidecar-state")).toBe("running");
  expect(el.textContent).toContain("运行中");
  expect(el.textContent).toContain("http://127.0.0.1:8655");
  expect(el.textContent).toContain("4321");
  expect(el.textContent).toContain("正常");
  expect(el.textContent).toContain("idle");
  expect(el.textContent).toContain("7");
  expect(el.querySelector('[data-testid="yanzhiti07-sidecar-degraded"]')).toBeNull();
  expect(el.querySelector('[data-testid="yanzhiti07-sidecar-models"]')).toBeTruthy();
  expect(el.textContent).toContain("07-model-a");
  expect(el.textContent).toContain("shared-model");
  const diff = el.querySelector('[data-testid="yanzhiti07-sidecar-models-diff"]');
  expect(diff?.textContent).toContain("仅 07 有 1");
  expect(diff?.textContent).toContain("仅 DESK10 有 1");
  expect(diff?.textContent).toContain("共有 1");
});

test("运行中但 07 模型端点失败：展示模型清单降级提示，不阻塞状态卡", async () => {
  const el = await renderCard({
    status: { state: "running", reason: null, port: 8655, pid: 4321 },
    config: { mode: "enabled", port: "8655", repoDir: "", pythonConfigured: true },
    health: { ok: true, status: 200 },
    rsi: { ok: true, status: 200, data: { phase: "idle", current_round: 1 } },
    models: {
      from07: { ok: false, endpoint: "/api/local-models/models", models: [], error: "http_404" },
      fromDesk: { ok: true, localOnly: true, gatewayRunning: false, models: ["desk-model-x"] },
      diff: { onlyIn07: [], onlyInDesk: ["desk-model-x"], common: [] },
      error: "http_404",
    },
  });
  expect(el.querySelector('[data-testid="yanzhiti07-sidecar-card"]')?.getAttribute("data-sidecar-state")).toBe("running");
  expect(el.querySelector('[data-testid="yanzhiti07-sidecar-models"]')).toBeTruthy();
  expect(el.textContent).toContain("模型清单暂不可用");
  expect(el.textContent).toContain("http_404");
  expect(el.textContent).not.toMatch(/settings\.yanzhiti07\.[a-zA-Z]/);
});

test("失败降级视图：展示降级信息与失败原因，不渲染裸 key/undefined", async () => {
  const el = await renderCard({
    status: { state: "failed", reason: "port_in_use", port: null, pid: null },
    config: { mode: "enabled", port: "8655", repoDir: "", pythonConfigured: false },
    health: null,
    rsi: null,
    error: "port_in_use",
  });
  const degraded = el.querySelector('[data-testid="yanzhiti07-sidecar-degraded"]');
  expect(degraded).toBeTruthy();
  expect(degraded?.textContent).toContain("已降级");
  expect(degraded?.textContent).toContain("port_in_use");
  expect(el.textContent).not.toMatch(/\bundefined\b|\bNaN\b|\[object Object\]/);
  expect(el.textContent).not.toMatch(/settings\.yanzhiti07\.[a-zA-Z]/);
});

test("启用失败：展示 toggleFailed 与脱敏错误信息", async () => {
  toggleResult = { ok: false, status: { state: "failed" }, error: "python_not_found" };
  const el = await renderCard({
    status: { state: "disabled", reason: null, port: null, pid: null },
    config: { mode: "disabled", port: "8655", repoDir: "", pythonConfigured: false },
    health: null,
    rsi: null,
  });
  const toggle = el.querySelector('[data-testid="yanzhiti07-sidecar-toggle"]') as HTMLButtonElement;
  await act(async () => {
    toggle.click();
  });
  await flush();
  expect(toggleCalls).toEqual([true]);
  expect(el.textContent).toContain("切换 YANZHITI07 后端失败");
  expect(el.textContent).toContain("python_not_found");
});

test("异常形态数据（缺字段/未知状态/magic 兜底）不崩不漏脏值", async () => {
  const el = await renderCard({ status: { state: "bogus" }, config: null, health: "x", rsi: "y" });
  expect(el.querySelector('[data-testid="yanzhiti07-sidecar-card"]')?.getAttribute("data-sidecar-state")).toBe("disabled");
  expect(el.textContent).not.toMatch(/\bundefined\b|\bNaN\b|\[object Object\]/);
  expect(el.textContent).not.toMatch(/settings\.yanzhiti07\.[a-zA-Z]/);
});
