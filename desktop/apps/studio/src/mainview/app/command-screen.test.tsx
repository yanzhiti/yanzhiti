import { afterAll, expect, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 多屏指挥中心页渲染测试（移植自 YANZHITI04 前端的对应页面）。
 *
 * 数据通道 mock 两条：全局 fetch（commandRpc 直连 127.0.0.1:19784，
 * 按 body.method 分发假数据）与 WebSocket（SignalingClient 用，
 * 假实现保持「未连接」状态不触发重连定时器泄漏）。
 * happy-dom 提供真实 DOM（Radix Tabs 需要），afterAll 还原全局。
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

// ---------------------------------------------------------------------------
// mock 数据通道
// ---------------------------------------------------------------------------

const RPC_DATA: Record<string, unknown> = {
  ping: { ok: true },
  listCommandSessions: { ok: true, sessions: [] },
  listRecordings: { ok: true, recordings: [] },
  listPendingDrafts: { ok: true, drafts: [] },
  getScreenStreamStatus: { ok: true, streams: [], captureAvailable: true },
};

savedGlobals.set("fetch", globalThis.fetch);
(globalThis as unknown as Record<string, unknown>).fetch = async (input: any, init?: any) => {
  const url = String(input);
  if (!url.includes("127.0.0.1:19784")) {
    throw new Error(`测试不应访问指挥服务之外的地址: ${url}`);
  }
  // commandRpc 走 fetch(url, { body }) 形式；兼容 Request 对象形式
  let raw = init?.body;
  if (raw == null && typeof input === "object" && typeof input.text === "function") {
    raw = await input.text();
  }
  let method = "ping";
  try {
    const parsed = raw ? JSON.parse(String(raw)) : {};
    method = parsed.method ?? "ping";
  } catch {
    // health 等无 body 请求
  }
  return new Response(
    JSON.stringify(RPC_DATA[method] ?? { ok: false, error: `测试未覆盖: ${method}` }),
    {
      status: 200,
      headers: { "Content-Type": "application/json" },
    },
  );
};

/** 假 WebSocket：只记录 send，不触发 open（保持「信令 未连接」态）。 */
class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  readyState = 0;
  sent: string[] = [];
  constructor(public url: string) {
    FakeWebSocket.instances.push(this);
  }
  addEventListener(_type: string, _cb: unknown) {
    /* 不触发任何事件 */
  }
  removeEventListener(_type: string, _cb: unknown) {
    /* noop */
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.readyState = 3;
  }
}
savedGlobals.set("WebSocket", globalThis.WebSocket);
(globalThis as unknown as Record<string, unknown>).WebSocket = FakeWebSocket;

// ---------------------------------------------------------------------------
// 渲染
// ---------------------------------------------------------------------------

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { CommandScreen } = await import("./command-screen");
const { useUILang } = await import("@stores/ui-lang");
useUILang.setState({ lang: "zh" });

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function renderScreen() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(CommandScreen));
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    container,
    text: () => container.textContent ?? "",
    clickTab: async (label: string) => {
      const tab = [...container.querySelectorAll("button")].find(
        (b) => b.textContent?.trim() === label,
      );
      if (!tab) throw new Error(`找不到页签按钮「${label}」`);
      await act(async () => {
        tab.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
      });
      await act(async () => {
        await Promise.resolve();
      });
    },
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

test("页面骨架：标题 + 状态徽标 + 两页签", async () => {
  const r = await renderScreen();
  try {
    expect(r.text()).toContain("多屏指挥中心");
    expect(r.text()).toContain("指挥中心");
    expect(r.text()).toContain("Work2Skill 技能工坊");
    expect(r.text()).toContain("指挥服务 在线");
    expect(r.text()).toContain("信令 未连接");
    expect(r.text()).toContain("指挥会话");
    expect(r.text()).toContain("创建房间");
    expect(r.text()).toContain("远程控制 · 安全闸");
    expect(r.text()).toContain("查看审计日志");
  } finally {
    await r.cleanup();
  }
});

test("切到 Work2Skill 页签：录制与复核空态渲染", async () => {
  const r = await renderScreen();
  try {
    await r.clickTab("Work2Skill 技能工坊");
    expect(r.text()).toContain("终端录制");
    expect(r.text()).toContain("开始录制");
    expect(r.text()).toContain("还没有录制记录");
    expect(r.text()).toContain("技能草稿复核");
    expect(r.text()).toContain("暂无待复核草稿");
  } finally {
    await r.cleanup();
  }
});

test("命令录制真实执行链路：executeRecordingStep 的 mock 数据回填实时步骤", async () => {
  // 覆盖录制链路的三个方法（其余保持空态）
  RPC_DATA.startRecording = { ok: true, recordingId: "rec-test-1" };
  RPC_DATA.executeRecordingStep = {
    ok: true,
    step: { command: "echo hi", output: "hi", timestamp: 1, duration: 5, exitCode: 0 },
    steps: [{ command: "echo hi", output: "hi", timestamp: 1, duration: 5, exitCode: 0 }],
  };
  RPC_DATA.stopRecording = {
    ok: true,
    steps: [{ command: "echo hi", output: "hi", timestamp: 1, duration: 5, exitCode: 0 }],
  };

  const r = await renderScreen();
  try {
    await r.clickTab("Work2Skill 技能工坊");
    const startBtn = [...r.container.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === "开始录制",
    );
    if (!startBtn) throw new Error("找不到开始录制按钮");
    await act(async () => {
      startBtn.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(r.text()).toContain("录制中");
    expect(r.text()).toContain("运行并记录");
  } finally {
    await r.cleanup();
    delete RPC_DATA.startRecording;
    delete RPC_DATA.executeRecordingStep;
    delete RPC_DATA.stopRecording;
  }
});
