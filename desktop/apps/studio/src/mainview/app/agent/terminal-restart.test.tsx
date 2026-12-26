import { test, expect, beforeAll, afterAll } from "bun:test";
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
  "CustomEvent",
  "Event",
  "MouseEvent",
  "getComputedStyle",
];
const savedGlobals: [string, unknown][] = [];

beforeAll(() => {
  for (const key of DOM_GLOBALS) {
    savedGlobals.push([key, (globalThis as unknown as Record<string, unknown>)[key]]);
    (globalThis as unknown as Record<string, unknown>)[key] = (
      dom as unknown as Record<string, unknown>
    )[key];
  }
  (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
});

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const { act, useState, useRef, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");

let startCalls = 0;
let closeCalls = 0;

function TerminalRestartApp({ useGuard }: { useGuard: boolean }) {
  const [, setSessionId] = useState<string | null>(null);
  const sessionIdRef = useRef<string | null>(null);
  const restartingRef = useRef(false);

  const restart = () => {
    if (useGuard && restartingRef.current) return;
    if (useGuard) restartingRef.current = true;

    const id = sessionIdRef.current;
    if (id) closeCalls++;
    sessionIdRef.current = null;
    setSessionId(null);

    startCalls++;
    const fakeId = `t${startCalls}`;
    Promise.resolve().then(() => {
      sessionIdRef.current = fakeId;
      setSessionId(fakeId);
      if (useGuard) restartingRef.current = false;
    });
  };

  return createElement(
    "div",
    null,
    createElement(
      "button",
      {
        id: "restart-btn",
        onClick: () => {
          restart();
          restart();
        },
      },
      "restart",
    ),
    createElement("span", { id: "starts" }, String(startCalls)),
  );
}

test("有重入守卫：双击 restart 只启动一次", async () => {
  startCalls = 0;
  closeCalls = 0;
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);

  await act(async () => {
    root.render(createElement(TerminalRestartApp, { useGuard: true }));
  });
  const btn = document.getElementById("restart-btn") as HTMLButtonElement;
  await act(async () => {
    btn.click();
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 10));
  });

  expect(startCalls).toBe(1);

  await act(async () => {
    root.unmount();
  });
  container.remove();
});

test("无守卫（旧 bug）：双击 restart 启动两次", async () => {
  startCalls = 0;
  closeCalls = 0;
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);

  await act(async () => {
    root.render(createElement(TerminalRestartApp, { useGuard: false }));
  });
  const btn = document.getElementById("restart-btn") as HTMLButtonElement;
  await act(async () => {
    btn.click();
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 10));
  });

  expect(startCalls).toBe(2);

  await act(async () => {
    root.unmount();
  });
  container.remove();
});

test("已有会话时重启：先关闭旧会话（closeCalls）再启动新会话", async () => {
  startCalls = 0;
  closeCalls = 0;
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);

  await act(async () => {
    root.render(createElement(TerminalRestartApp, { useGuard: true }));
  });
  const btn = document.getElementById("restart-btn") as HTMLButtonElement;

  // 首次启动：空会话直接 start，不触发 close。
  await act(async () => {
    btn.click();
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 10));
  });
  expect(startCalls).toBe(1);
  expect(closeCalls).toBe(0);

  // 会话已建立（sessionIdRef = "t1"）后再次 restart：必须先 close 旧的再 start 新的。
  await act(async () => {
    btn.click();
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 10));
  });

  expect(closeCalls).toBe(1);
  expect(startCalls).toBe(2);

  await act(async () => {
    root.unmount();
  });
  container.remove();
});
