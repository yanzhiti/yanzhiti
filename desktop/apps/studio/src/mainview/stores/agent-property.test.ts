import { describe, it, expect } from "bun:test";
import { useAgentStore, panelTabKey, type AgentPanelTab } from "./agent";

function mulberry32(seed: number): () => number {
  let s = seed;
  return () => {
    s |= 0;
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function randomTab(rng: () => number): AgentPanelTab {
  const kind = Math.floor(rng() * 8);
  switch (kind) {
    case 0:
      return { kind: "artifacts" };
    case 1:
      return { kind: "stats" };
    case 2:
      return { kind: "review" };
    case 3:
      return { kind: "files" };
    case 4:
      return { kind: "terminal" };
    case 5:
      return { kind: "browser" };
    case 6:
      return { kind: "artifact", artifactId: Math.floor(rng() * 20) };
    default:
      return {
        kind: "workspace-file",
        path: `/path/${Math.floor(rng() * 20)}`,
        name: "f",
        rootId: "r",
      };
  }
}

describe("agent store 属性测试（1000条随机状态序列）", () => {
  it("openPanelTab/closePanelTab/setActiveTabIndex 保持 activeTabIndex 有效 + panelTabKey 唯一", () => {
    for (let seed = 0; seed < 1000; seed++) {
      const rng = mulberry32(seed);
      useAgentStore.setState({ panelTabs: [], activeTabIndex: 0 });

      const ops = 20 + Math.floor(rng() * 30);
      for (let j = 0; j < ops; j++) {
        const op = Math.floor(rng() * 3);
        const s = useAgentStore.getState();

        if (op === 0) {
          s.openPanelTab(randomTab(rng));
        } else if (op === 1 && s.panelTabs.length > 0) {
          s.closePanelTab(Math.floor(rng() * s.panelTabs.length));
        } else if (op === 2 && s.panelTabs.length > 0) {
          s.setActiveTabIndex(Math.floor(rng() * s.panelTabs.length));
        }

        const after = useAgentStore.getState();

        expect(after.activeTabIndex).toBeGreaterThanOrEqual(0);
        if (after.panelTabs.length > 0) {
          expect(after.activeTabIndex).toBeLessThan(after.panelTabs.length);
        }

        const keys = after.panelTabs.map(panelTabKey);
        expect(new Set(keys).size).toBe(keys.length);
      }
    }
  });

  it("openPanelTab 相同 key 聚焦不重复开", () => {
    for (let seed = 0; seed < 200; seed++) {
      const rng = mulberry32(seed + 10000);
      useAgentStore.setState({ panelTabs: [], activeTabIndex: 0 });

      const tab = randomTab(rng);
      useAgentStore.getState().openPanelTab(tab);
      const len1 = useAgentStore.getState().panelTabs.length;
      useAgentStore.getState().openPanelTab(tab);
      const len2 = useAgentStore.getState().panelTabs.length;

      expect(len2).toBe(len1);
    }
  });

  it("closePanelTab 关掉所有页签后 activeTabIndex=0", () => {
    for (let seed = 0; seed < 200; seed++) {
      const rng = mulberry32(seed + 20000);
      useAgentStore.setState({ panelTabs: [], activeTabIndex: 0 });

      const count = 1 + Math.floor(rng() * 10);
      for (let i = 0; i < count; i++) {
        useAgentStore.getState().openPanelTab(randomTab(rng));
      }

      const s = useAgentStore.getState();
      for (let i = s.panelTabs.length - 1; i >= 0; i--) {
        useAgentStore.getState().closePanelTab(i);
      }

      const final = useAgentStore.getState();
      expect(final.panelTabs.length).toBe(0);
      expect(final.activeTabIndex).toBe(0);
    }
  });
});
