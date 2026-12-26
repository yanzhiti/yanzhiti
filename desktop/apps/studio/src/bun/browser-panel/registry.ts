/**
 * 面板浏览器页签注册表（主进程权威）。
 *
 * 这里只做状态管理：页签 id / URL / 标题 / owner / partition / 绑定到的 webviewId。
 * 真正的 webview 生命周期、端口、CDP 在 index.ts / port.ts / cdp.ts 里。
 * 独立出来是为了能纯单测 CRUD 与 owner 越权判定。
 */
import { PANEL_PARTITION } from "./policy";

export type BrowserTabOwner = "user" | "agent";

export type BrowserPanelTab = {
  id: string;
  url: string;
  title: string;
  owner: BrowserTabOwner;
  partition: string;
  webviewId: number | null;
  /** Agent 是否正在操作该 tab（面板上显示指示）。 */
  agentBusy: boolean;
  loading: boolean;
  /** 原生子视图创建失败，前端已回退 iframe。 */
  nativeFailed: boolean;
  createdAt: number;
};

export type BrowserPanelTabSnapshot = Omit<BrowserPanelTab, "partition" | "createdAt">;

let tabCounter = 0;

function nextTabId(): string {
  tabCounter += 1;
  return `panel-${Date.now().toString(36)}-${tabCounter.toString(36)}`;
}

function toSnapshot(tab: BrowserPanelTab): BrowserPanelTabSnapshot {
  const { partition: _partition, createdAt: _createdAt, ...rest } = tab;
  return rest;
}

export class BrowserTabRegistry {
  private tabs = new Map<string, BrowserPanelTab>();
  private activeId: string | null = null;
  private listeners = new Set<(tabs: BrowserPanelTabSnapshot[], activeId: string | null) => void>();

  create(input: { url?: string; owner?: BrowserTabOwner } = {}): BrowserPanelTab {
    const tab: BrowserPanelTab = {
      id: nextTabId(),
      url: input.url ?? "",
      title: input.url ? hostnameOf(input.url) : "新标签页",
      owner: input.owner ?? "user",
      partition: PANEL_PARTITION,
      webviewId: null,
      agentBusy: false,
      loading: false,
      nativeFailed: false,
      createdAt: Date.now(),
    };
    this.tabs.set(tab.id, tab);
    this.activeId = tab.id;
    this.emit();
    return tab;
  }

  get(id: string): BrowserPanelTab | undefined {
    return this.tabs.get(id);
  }

  list(): BrowserPanelTab[] {
    return [...this.tabs.values()].sort((a, b) => a.createdAt - b.createdAt);
  }

  snapshot(): BrowserPanelTabSnapshot[] {
    return this.list().map(toSnapshot);
  }

  activeTab(): BrowserPanelTab | null {
    return this.activeId ? (this.tabs.get(this.activeId) ?? null) : null;
  }

  getActiveId(): string | null {
    return this.activeId;
  }

  bind(id: string, webviewId: number): BrowserPanelTab | undefined {
    const tab = this.tabs.get(id);
    if (!tab) return undefined;
    tab.webviewId = webviewId;
    this.emit();
    return tab;
  }

  update(
    id: string,
    patch: Partial<Omit<BrowserPanelTab, "id" | "partition" | "createdAt">>,
  ): BrowserPanelTab | undefined {
    const tab = this.tabs.get(id);
    if (!tab) return undefined;
    Object.assign(tab, patch);
    this.emit();
    return tab;
  }

  activate(id: string): boolean {
    if (!this.tabs.has(id)) return false;
    this.activeId = id;
    this.emit();
    return true;
  }

  close(id: string): BrowserPanelTab | null {
    const tab = this.tabs.get(id);
    if (!tab) return null;
    this.tabs.delete(id);
    if (this.activeId === id) {
      const last = this.list().at(-1) ?? null;
      this.activeId = last?.id ?? null;
    }
    this.emit();
    return tab;
  }

  closeAll(): BrowserPanelTab[] {
    const closed = this.list();
    this.tabs.clear();
    this.activeId = null;
    this.emit();
    return closed;
  }

  /**
   * 清掉「原生视图已经不在」的页签绑定，但**保留页签本身**。
   *
   * 切标签销毁重建（D1）与收起面板都会正常销毁原生视图，页签必须留下列表里等待
   * 重建；只有用户显式关闭才删除页签。返回被解绑的页签，调用方据此断开 CDP。
   */
  detachMissing(liveWebviewIds: ReadonlySet<number>): BrowserPanelTab[] {
    const detached: BrowserPanelTab[] = [];
    for (const tab of this.list()) {
      if (tab.webviewId == null) continue;
      if (!liveWebviewIds.has(tab.webviewId)) {
        tab.webviewId = null;
        detached.push(tab);
      }
    }
    if (detached.length > 0) this.emit();
    return detached;
  }

  subscribe(
    listener: (tabs: BrowserPanelTabSnapshot[], activeId: string | null) => void,
  ): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private emit(): void {
    const tabs = this.snapshot();
    const activeId = this.activeId;
    for (const listener of this.listeners) listener(tabs, activeId);
  }
}

function hostnameOf(raw: string): string {
  try {
    return new URL(raw).host || raw;
  } catch {
    return raw.slice(0, 80);
  }
}

/**
 * 选中 Agent 目标页签（纯函数，便于测试）：优先显式指定；否则当前激活页签，
 * 再退到最早的页签。所有页签 Agent 默认可读取与操作，不再需要「交给 Agent」交接。
 */
export function pickAgentTab(
  tabs: BrowserPanelTab[],
  requestedId?: string | null,
  activeId?: string | null,
): BrowserPanelTab | null {
  if (requestedId) return tabs.find((tab) => tab.id === requestedId) ?? null;
  const active = activeId ? tabs.find((tab) => tab.id === activeId) : undefined;
  if (active) return active;
  return tabs[0] ?? null;
}
