import { describe, expect, test } from "bun:test";
import { BrowserTabRegistry, pickAgentTab, type BrowserPanelTab } from "./registry";
import { PANEL_PARTITION } from "./policy";

function makeTab(overrides: Partial<BrowserPanelTab> = {}): BrowserPanelTab {
  return {
    id: "tab-1",
    url: "https://example.com/a",
    title: "example.com",
    owner: "user",
    partition: PANEL_PARTITION,
    webviewId: null,
    agentBusy: false,
    loading: false,
    nativeFailed: false,
    createdAt: 1,
    ...overrides,
  };
}

describe("BrowserTabRegistry CRUD", () => {
  test("create 默认 owner=user，并把新 tab 设为激活", () => {
    const registry = new BrowserTabRegistry();
    const tab = registry.create({ url: "https://example.com" });
    expect(tab.owner).toBe("user");
    expect(tab.url).toBe("https://example.com");
    expect(tab.partition).toBe(PANEL_PARTITION);
    expect(tab.title).toBe("example.com");
    expect(registry.getActiveId()).toBe(tab.id);
    expect(registry.activeTab()?.id).toBe(tab.id);
  });

  test("create 可指定 owner=agent，空 url 用占位标题", () => {
    const registry = new BrowserTabRegistry();
    const tab = registry.create({ owner: "agent" });
    expect(tab.owner).toBe("agent");
    expect(tab.url).toBe("");
    expect(tab.title).not.toBe("");
  });

  test("list 按创建顺序排列，snapshot 不含 partition/createdAt", () => {
    const registry = new BrowserTabRegistry();
    const first = registry.create();
    const second = registry.create();
    const list = registry.list();
    expect(list.map((tab) => tab.id)).toEqual([first.id, second.id]);
    const snapshot = registry.snapshot();
    expect(snapshot).toHaveLength(2);
    expect(Object.keys(snapshot[0] ?? {}).sort()).toEqual(
      [
        "agentBusy",
        "id",
        "loading",
        "nativeFailed",
        "owner",
        "title",
        "url",
        "webviewId",
      ].sort(),
    );
  });

  test("bind / update / activate 命中与未命中", () => {
    const registry = new BrowserTabRegistry();
    const tab = registry.create();
    expect(registry.bind(tab.id, 42)?.webviewId).toBe(42);
    expect(registry.bind("missing", 1)).toBeUndefined();

    expect(registry.update(tab.id, { title: "新标题", loading: true })?.title).toBe("新标题");
    expect(registry.update("missing", { title: "x" })).toBeUndefined();

    expect(registry.activate(tab.id)).toBe(true);
    expect(registry.activate("missing")).toBe(false);
    expect(registry.getActiveId()).toBe(tab.id);
  });

  test("close 关闭激活 tab 后激活落到最后一个", () => {
    const registry = new BrowserTabRegistry();
    const first = registry.create();
    const second = registry.create();
    expect(registry.getActiveId()).toBe(second.id);
    expect(registry.close(second.id)?.id).toBe(second.id);
    expect(registry.getActiveId()).toBe(first.id);
    expect(registry.close("missing")).toBeNull();
    expect(registry.activeTab()?.id).toBe(first.id);
    registry.close(first.id);
    expect(registry.activeTab()).toBeNull();
  });

  test("closeAll 清空并返回被关闭的 tab", () => {
    const registry = new BrowserTabRegistry();
    const a = registry.create();
    const b = registry.create();
    const closed = registry.closeAll();
    expect(closed.map((tab) => tab.id)).toEqual([a.id, b.id]);
    expect(registry.list()).toHaveLength(0);
    expect(registry.getActiveId()).toBeNull();
  });

  test("detachMissing 跳过未绑定 webview 的 iframe 回退 tab", () => {
    const registry = new BrowserTabRegistry();
    const fallback = registry.create();
    const live = registry.create();
    const gone = registry.create();
    registry.bind(live.id, 100);
    registry.bind(gone.id, 200);

    const detached = registry.detachMissing(new Set([100]));
    expect(detached.map((tab) => tab.id)).toEqual([gone.id]);
    expect(registry.get(fallback.id)?.id).toBe(fallback.id);
    expect(registry.list()).toHaveLength(3);
  });

  test("detachMissing 保留激活 tab（销毁重建的正常路径），只清 webviewId", () => {
    const registry = new BrowserTabRegistry();
    const keep = registry.create();
    const active = registry.create();
    registry.bind(keep.id, 1);
    registry.bind(active.id, 2);
    expect(registry.getActiveId()).toBe(active.id);

    registry.detachMissing(new Set([1]));
    expect(registry.getActiveId()).toBe(active.id);
    expect(registry.get(active.id)?.webviewId).toBeNull();
    expect(registry.list()).toHaveLength(2);
  });

  test("subscribe 在变更时推送快照，取消订阅后不再收到", () => {
    const registry = new BrowserTabRegistry();
    const calls: Array<{ count: number; activeId: string | null }> = [];
    const off = registry.subscribe((tabs, activeId) => {
      calls.push({ count: tabs.length, activeId });
    });

    const tab = registry.create();
    expect(calls).toEqual([{ count: 1, activeId: tab.id }]);
    registry.update(tab.id, { title: "x" });
    expect(calls.at(-1)).toEqual({ count: 1, activeId: tab.id });

    off();
    registry.create();
    expect(calls).toHaveLength(2);
  });
});

describe("pickAgentTab：页签选择（Agent 默认可操作全部页签）", () => {
  test("显式请求命中返回该 tab，不存在返回 null", () => {
    const tabs = [makeTab({ id: "a" })];
    expect(pickAgentTab(tabs, "a", null)?.id).toBe("a");
    expect(pickAgentTab(tabs, "missing", "a")).toBeNull();
  });

  test("未显式请求时优先激活 tab", () => {
    const tabs = [makeTab({ id: "a", createdAt: 1 }), makeTab({ id: "b", createdAt: 2 })];
    expect(pickAgentTab(tabs, null, "b")?.id).toBe("b");
  });

  test("激活 tab 不存在时退回最早的 tab", () => {
    const tabs = [
      makeTab({ id: "user-tab", createdAt: 1 }),
      makeTab({ id: "agent-tab", createdAt: 2 }),
    ];
    expect(pickAgentTab(tabs, null, "gone")?.id).toBe("user-tab");
  });

  test("没有任何 tab 返回 null（走回退建签路径）", () => {
    expect(pickAgentTab([], null, null)).toBeNull();
  });
});
