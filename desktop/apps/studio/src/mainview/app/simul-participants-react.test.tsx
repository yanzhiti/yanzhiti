import { test, expect, afterAll, beforeAll } from "bun:test";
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

type Participant = { id: string; name: string };

function makeParticipant(n: number): Participant {
  return { id: `p${n}`, name: `说话人 ${String.fromCharCode(64 + n)}` };
}

function ParticipantsTestApp({ useUpdater }: { useUpdater: boolean }) {
  const [participants, setParticipants] = useState<Participant[]>([]);
  const seqRef = useRef(0);

  const addParticipant = () => {
    const n = seqRef.current + 1;
    seqRef.current = n;
    if (useUpdater) {
      setParticipants((prev) => [...prev, makeParticipant(n)]);
    } else {
      setParticipants([...participants, makeParticipant(n)]);
    }
  };

  const doubleAdd = () => {
    addParticipant();
    addParticipant();
  };

  return createElement(
    "div",
    null,
    createElement("button", { id: "double-add", onClick: doubleAdd }, "double"),
    createElement("span", { id: "count" }, String(participants.length)),
    ...participants.map((p) => createElement("span", { key: p.id, "data-id": p.id }, p.id)),
  );
}

async function renderApp(useUpdater: boolean) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(ParticipantsTestApp, { useUpdater }));
  });
  return {
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

test("updater 形式：同一 act 块内连调 addParticipant 两次 → 2 个参与者", async () => {
  const { cleanup } = await renderApp(true);
  const btn = document.getElementById("double-add") as HTMLButtonElement;
  await act(async () => {
    btn.click();
  });
  const count = document.getElementById("count")?.textContent;
  expect(count).toBe("2");
  expect(document.querySelector('[data-id="p1"]')).not.toBeNull();
  expect(document.querySelector('[data-id="p2"]')).not.toBeNull();
  await cleanup();
});

test("stale 形式（旧 bug）：同一 act 块内连调 addParticipant 两次 → 只剩 1 个", async () => {
  const { cleanup } = await renderApp(false);
  const btn = document.getElementById("double-add") as HTMLButtonElement;
  await act(async () => {
    btn.click();
  });
  const count = document.getElementById("count")?.textContent;
  expect(count).toBe("1");
  expect(document.querySelector('[data-id="p1"]')).toBeNull();
  expect(document.querySelector('[data-id="p2"]')).not.toBeNull();
  await cleanup();
});

test("updater 形式：同一 act 块内连调 addParticipant 5 次 → 5 个参与者", async () => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);

  function App() {
    const [participants, setParticipants] = useState<Participant[]>([]);
    const seqRef = useRef(0);
    const addFive = () => {
      for (let i = 0; i < 5; i++) {
        const n = seqRef.current + 1;
        seqRef.current = n;
        setParticipants((prev) => [...prev, makeParticipant(n)]);
      }
    };
    return createElement(
      "div",
      null,
      createElement("button", { id: "add-five", onClick: addFive }, "add5"),
      createElement("span", { id: "count" }, String(participants.length)),
    );
  }

  await act(async () => {
    root.render(createElement(App, null));
  });
  const btn = document.getElementById("add-five") as HTMLButtonElement;
  await act(async () => {
    btn.click();
  });
  expect(document.getElementById("count")?.textContent).toBe("5");
  await act(async () => {
    root.unmount();
  });
  container.remove();
});
