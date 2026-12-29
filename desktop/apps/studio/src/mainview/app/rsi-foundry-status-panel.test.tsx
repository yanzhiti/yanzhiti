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
let statusCalls = 0;

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getYanzhiti07SidecarStatus: async () => {
      statusCalls += 1;
      return viewResponse;
    },
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { RsiFoundryStatusPanel } = await import("./rsi-foundry-status-panel");

let root: ReturnType<typeof createRoot> | null = null;
let container: HTMLElement | null = null;

afterEach(async () => {
  await act(async () => {
    root?.unmount();
  });
  root = null;
  container?.remove();
  container = null;
  statusCalls = 0;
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

async function renderPanel(view: ViewResponse) {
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
        createElement(RsiFoundryStatusPanel, {}),
      ),
    );
  });
  await flush();
  return container;
}

test("正常态：展示只读标记、侧车健康与 /api/rsi/status 关键字段", async () => {
  const el = await renderPanel({
    status: { state: "running", reason: null, port: 8655, pid: 4321 },
    config: { mode: "enabled", port: "8655", repoDir: "", pythonConfigured: true },
    health: { ok: true, status: 200 },
    rsi: {
      ok: true,
      status: 200,
      error: undefined,
      data: {
        phase: "evolve",
        running: true,
        halted: false,
        current_round: 12,
        total_rounds: 30,
        tokens_used: 4096,
        budget: 16384,
        ts: "2026-12-27T10:00:00Z",
      },
    },
  });
  expect(el.querySelector('[data-testid="rsi-foundry-status-panel"]')?.getAttribute("data-sidecar-state")).toBe("running");
  expect(el.textContent).toContain("只读");
  expect(el.textContent).toContain("RSI / Foundry 状态");
  expect(el.textContent).toContain("运行中");
  expect(el.textContent).toContain("http://127.0.0.1:8655");
  expect(el.querySelector('[data-testid="rsi-foundry-health"]')?.textContent).toContain("正常");
  expect(el.querySelector('[data-testid="rsi-foundry-health"]')?.textContent).toContain("HTTP 200");
  expect(el.querySelector('[data-testid="rsi-foundry-rsi"]')?.textContent).toContain("正常");
  expect(el.querySelector('[data-testid="rsi-foundry-cells"]')).toBeTruthy();
  const text = el.textContent ?? "";
  expect(text).toContain("evolve");
  expect(text).toContain("12");
  expect(text).toContain("30");
  expect(text).toContain("4096 / 16384");
  expect(text).toContain("2026-12-27T10:00:00Z");
  expect(el.querySelector('[data-testid="rsi-foundry-degraded"]')).toBeNull();
  expect(el.querySelector('[data-testid="rsi-foundry-unconfigured"]')).toBeNull();
});

test("未配置/未运行降级态：明确提示且不崩不写数据", async () => {
  const el = await renderPanel({
    status: { state: "disabled", reason: null, port: null, pid: null },
    config: { mode: "disabled", port: "8655", repoDir: "", pythonConfigured: false },
    health: null,
    rsi: null,
  });
  expect(el.querySelector('[data-testid="rsi-foundry-status-panel"]')?.getAttribute("data-sidecar-state")).toBe("disabled");
  expect(el.querySelector('[data-testid="rsi-foundry-unconfigured"]')?.textContent).toContain("未启用或未运行");
  expect(el.querySelector('[data-testid="rsi-foundry-degraded"]')).toBeNull();
  expect(el.querySelector('[data-testid="rsi-foundry-cells"]')).toBeNull();
  expect(el.textContent).not.toMatch(/\bundefined\b|\bNaN\b|\[object Object\]/);
  expect(el.textContent).not.toMatch(/rsiFoundry\.[a-zA-Z]/);
});

test("侧车失败/不可达降级态：展示脱敏原因与降级提示", async () => {
  const el = await renderPanel({
    status: { state: "failed", reason: "port_in_use", port: null, pid: null },
    config: { mode: "enabled", port: "8655", repoDir: "", pythonConfigured: false },
    health: null,
    rsi: null,
    error: "port_in_use",
  });
  expect(el.querySelector('[data-testid="rsi-foundry-status-panel"]')?.getAttribute("data-sidecar-state")).toBe("failed");
  const degraded = el.querySelector('[data-testid="rsi-foundry-degraded"]');
  expect(degraded).toBeTruthy();
  expect(degraded?.textContent).toContain("已降级");
  expect(degraded?.textContent).toContain("port_in_use");
  expect(el.textContent).not.toMatch(/\bundefined\b|\bNaN\b|\[object Object\]/);
});

test("运行中但探针不可达：保留降级提示且不抛异常", async () => {
  const el = await renderPanel({
    status: { state: "running", reason: null, port: 8655, pid: 4321 },
    config: { mode: "enabled", port: "8655", repoDir: "", pythonConfigured: true },
    health: { ok: false, status: null },
    rsi: { ok: false, status: 404, error: "http_404", data: null },
  });
  expect(el.querySelector('[data-testid="rsi-foundry-health"]')?.textContent).toContain("不可达");
  expect(el.querySelector('[data-testid="rsi-foundry-rsi"]')?.textContent).toContain("不可达");
  expect(el.querySelector('[data-testid="rsi-foundry-cells"]')).toBeNull();
  const degraded = el.querySelector('[data-testid="rsi-foundry-degraded"]');
  expect(degraded).toBeTruthy();
  expect(degraded?.textContent).toContain("http_404");
  expect(el.textContent).not.toMatch(/\bundefined\b|\bNaN\b|\[object Object\]/);
});

test("异常形态数据（缺字段/未知状态/magic 兜底）不崩不漏脏值", async () => {
  const el = await renderPanel({ status: { state: "bogus" }, config: null, health: "x", rsi: "y" });
  expect(el.querySelector('[data-testid="rsi-foundry-status-panel"]')?.getAttribute("data-sidecar-state")).toBe("disabled");
  expect(el.textContent).not.toMatch(/\bundefined\b|\bNaN\b|\[object Object\]/);
  expect(el.textContent).not.toMatch(/rsiFoundry\.[a-zA-Z]/);
  expect(statusCalls).toBeGreaterThan(0);
});

test("对账脉搏：展示 queue_audit 搁浅/续接/预算指标与违例", async () => {
  const el = await renderPanel({
    status: { state: "running", reason: null, port: 8655, pid: 4321 },
    config: { mode: "enabled", port: "8655", repoDir: "", pythonConfigured: true },
    health: { ok: true, status: 200 },
    rsi: {
      ok: true,
      status: 200,
      data: {
        phase: "evolve",
        running: true,
        halted: false,
        current_round: 12,
        total_rounds: 30,
        tokens_used: 4096,
        budget: 16384,
        ts: "2026-12-28T10:00:00Z",
        queue_audit: {
          reconcile_ok: false,
          stranded: 2,
          wake_dispatched: 1,
          budget_available_tokens: 12288,
          budget_reservations: 1,
          violations: ["stranded task without wait reason"],
          heartbeat_ts: "2026-12-28T10:00:00Z",
        },
      },
    },
  });
  const audit = el.querySelector('[data-testid="rsi-foundry-queue-audit"]');
  expect(audit).toBeTruthy();
  const text = audit?.textContent ?? "";
  expect(text).toContain("任务对账 / 预算");
  expect(text).toContain("对账异常");
  expect(text).toContain("搁浅任务");
  expect(text).toContain("续接 wake");
  expect(text).toContain("12288");
  expect(text).toContain("对账违例: 1");
  expect(el.textContent).not.toMatch(/\bundefined\b|\bNaN\b|\[object Object\]/);
});

test("queue_audit 为空对象时显示待对账区块（daemon 尚未产出心跳）", async () => {
  const el = await renderPanel({
    status: { state: "running", reason: null, port: 8655, pid: 4321 },
    config: { mode: "enabled", port: "8655", repoDir: "", pythonConfigured: true },
    health: { ok: true, status: 200 },
    rsi: { ok: true, status: 200, data: { phase: "evolve", running: true, queue_audit: {} } },
  });
  const audit = el.querySelector('[data-testid="rsi-foundry-queue-audit"]');
  expect(audit).toBeTruthy();
  expect(audit?.textContent).toContain("待对账");
  expect(audit?.textContent).toContain("搁浅任务");
  expect(el.textContent).not.toMatch(/\bundefined\b|\bNaN\b|\[object Object\]/);
});

test("无 queue_audit 字段时不渲染对账区块（向后兼容旧侧车）", async () => {
  const el = await renderPanel({
    status: { state: "running", reason: null, port: 8655, pid: 4321 },
    config: { mode: "enabled", port: "8655", repoDir: "", pythonConfigured: true },
    health: { ok: true, status: 200 },
    rsi: { ok: true, status: 200, data: { phase: "evolve", running: true } },
  });
  expect(el.querySelector('[data-testid="rsi-foundry-queue-audit"]')).toBeNull();
});
