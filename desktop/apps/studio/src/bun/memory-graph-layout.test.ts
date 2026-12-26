import { describe, expect, it } from "bun:test";

import {
  countOverlaps,
  layoutMemoryGraph,
  type LayoutLinkInput,
  type LayoutNodeInput,
} from "./memory-graph-layout";

function fixture(): { nodes: LayoutNodeInput[]; links: LayoutLinkInput[] } {
  const nodes: LayoutNodeInput[] = [];
  const links: LayoutLinkInput[] = [];
  for (let g = 0; g < 3; g++) {
    for (let i = 0; i < 12; i++) {
      const id = `n${g}-${i}`;
      nodes.push({
        id,
        label: `节点${g}-${i}`,
        kind: i % 4 === 0 ? "entity" : "tag",
        count: (i % 5) + 1,
        samples: [],
      });
      if (i > 0) links.push({ source: `n${g}-${i - 1}`, target: id, weight: (i % 3) + 1 });
    }
    links.push({ source: `n${g}-0`, target: `n${g}-${g + 2}`, weight: 3 });
  }
  return { nodes, links };
}

describe("memory-graph-layout", () => {
  it("同一输入两次布局完全一致（确定性，前端不会跳动）", () => {
    const { nodes, links } = fixture();
    const a = layoutMemoryGraph(nodes, links);
    const b = layoutMemoryGraph(nodes, links);
    expect(a.nodes.map((n) => [n.id, n.x, n.y])).toEqual(b.nodes.map((n) => [n.id, n.x, n.y]));
  });

  it("标签感知碰撞后没有重叠", () => {
    const { nodes, links } = fixture();
    const result = layoutMemoryGraph(nodes, links);
    expect(result.nodes).toHaveLength(nodes.length);
    expect(result.overlaps).toBe(0);
    expect(countOverlaps(result.nodes)).toBe(0);
  });

  it("所有坐标有限，常显标签不超过 40 个", () => {
    const { nodes, links } = fixture();
    const result = layoutMemoryGraph(nodes, links);
    for (const n of result.nodes) {
      expect(Number.isFinite(n.x)).toBe(true);
      expect(Number.isFinite(n.y)).toBe(true);
      expect(n.r).toBeGreaterThan(0);
    }
    expect(result.nodes.filter((n) => n.labelOn).length).toBeLessThanOrEqual(40);
  });

  it("实体节点保留暖色，标签节点按社区着色", () => {
    const { nodes, links } = fixture();
    const result = layoutMemoryGraph(nodes, links);
    const entity = result.nodes.find((n) => n.kind === "entity");
    const tag = result.nodes.find((n) => n.kind === "tag");
    expect(entity?.color).toBe("#ffb454");
    expect(tag?.color).not.toBe("#ffb454");
  });
});
