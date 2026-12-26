/**
 * 记忆图谱确定性布局。
 *
 * 坐标只在主进程算一次：社区（标签传播）→ 岛内螺旋排布 → 标签感知碰撞消解 →
 * 岛间货架式打包。前端只拿固定 x/y 渲染，不跑任何 force / requestAnimationFrame，
 * 避免闪烁；碰撞半径把常显标签也算进去，保证总览时文字不互相压住。
 */
import type { MemoryGraphLink, MemoryGraphNode, MemoryGraphSample } from "../shared/memory";

export interface LayoutNodeInput {
  id: string;
  label: string;
  kind: "tag" | "entity";
  count: number;
  samples: MemoryGraphSample[];
}

export interface LayoutLinkInput {
  source: string;
  target: string;
  weight: number;
  relation?: string;
}

export interface MemoryGraphLayout {
  nodes: MemoryGraphNode[];
  links: MemoryGraphLink[];
  overlaps: number;
}

const PALETTE = [
  "#4da3ff",
  "#5fd0a5",
  "#c792ea",
  "#ff8f6b",
  "#f2c94c",
  "#6fd3e8",
  "#e77fb3",
  "#9bb3ff",
];

const MAX_LABELS = 40;
const MAX_ISLAND_WIDTH = 1700;
const ISLAND_GAP = 54;

function textWidth(label: string): number {
  let w = 0;
  for (const ch of label) w += ch.charCodeAt(0) > 127 ? 12 : 7;
  return w;
}

function nodeRadius(count: number): number {
  return Math.min(20, 6 + Math.sqrt(Math.max(1, count)) * 3);
}

function degreesOf(ids: string[], links: LayoutLinkInput[]): Map<string, number> {
  const degree = new Map<string, number>(ids.map((id) => [id, 0]));
  for (const l of links) {
    degree.set(l.source, (degree.get(l.source) ?? 0) + 1);
    degree.set(l.target, (degree.get(l.target) ?? 0) + 1);
  }
  return degree;
}

function adjacencyOf(
  ids: string[],
  links: LayoutLinkInput[],
): Map<string, { id: string; weight: number }[]> {
  const adj = new Map<string, { id: string; weight: number }[]>(ids.map((id) => [id, []]));
  for (const l of links) {
    if (l.source === l.target) continue;
    adj.get(l.source)?.push({ id: l.target, weight: l.weight });
    adj.get(l.target)?.push({ id: l.source, weight: l.weight });
  }
  return adj;
}

/**
 * 标签传播社区检测（确定性）：高度节点先表态，每个节点跟随邻居里权重最高的标签。
 * 不需要引入图算法依赖，180 节点内几毫秒完成。
 */
function detectCommunities(
  ids: string[],
  adj: Map<string, { id: string; weight: number }[]>,
  degree: Map<string, number>,
): Map<string, string> {
  const labels = new Map<string, string>(ids.map((id) => [id, id]));
  const order = ids
    .slice()
    .sort((a, b) => (degree.get(b) ?? 0) - (degree.get(a) ?? 0) || a.localeCompare(b));

  for (let round = 0; round < 12; round++) {
    let changed = false;
    for (const id of order) {
      const votes = new Map<string, number>();
      for (const n of adj.get(id) ?? []) {
        const lab = labels.get(n.id);
        if (!lab) continue;
        votes.set(lab, (votes.get(lab) ?? 0) + n.weight);
      }
      if (votes.size === 0) continue;
      let best = "";
      let bestWeight = -1;
      for (const [lab, w] of votes) {
        if (w > bestWeight || (w === bestWeight && lab < best)) {
          best = lab;
          bestWeight = w;
        }
      }
      if (best && labels.get(id) !== best) {
        labels.set(id, best);
        changed = true;
      }
    }
    if (!changed) break;
  }
  return labels;
}

export function layoutMemoryGraph(
  inputNodes: LayoutNodeInput[],
  inputLinks: LayoutLinkInput[],
): MemoryGraphLayout {
  const ids = inputNodes.map((n) => n.id);
  const idSet = new Set(ids);
  const links = inputLinks.filter(
    (l) => idSet.has(l.source) && idSet.has(l.target) && l.source !== l.target,
  );
  const degree = degreesOf(ids, links);
  const adj = adjacencyOf(ids, links);

  const rank = inputNodes
    .slice()
    .sort(
      (a, b) =>
        (degree.get(b.id) ?? 0) - (degree.get(a.id) ?? 0) ||
        b.count - a.count ||
        a.id.localeCompare(b.id),
    );
  const labelIds = new Set(rank.slice(0, MAX_LABELS).map((n) => n.id));

  const radius = new Map<string, number>(inputNodes.map((n) => [n.id, nodeRadius(n.count)]));
  const radiusX = (id: string): number => {
    const r = radius.get(id) ?? 8;
    if (!labelIds.has(id)) return r + 6;
    const label = inputNodes.find((n) => n.id === id)?.label ?? "";
    return Math.max(r, textWidth(label) / 2 + 8);
  };
  const radiusY = (id: string): number => {
    const r = radius.get(id) ?? 8;
    return labelIds.has(id) ? r + 15 : r + 6;
  };

  const communities = detectCommunities(ids, adj, degree);
  const groups = new Map<string, string[]>();
  for (const n of inputNodes) {
    const key = communities.get(n.id) ?? n.id;
    const list = groups.get(key) ?? [];
    list.push(n.id);
    groups.set(key, list);
  }

  const islands: { pos: Map<string, [number, number]>; w: number; h: number; ox: number; oy: number }[] =
    [];

  // 孤立点单独排成一个网格岛，避免上百个单点岛把画布拉得又长又散。
  const singletons: string[] = [];
  for (const [key, group] of [...groups]) {
    if (group.length === 1) {
      singletons.push(group[0]!);
      groups.delete(key);
    }
  }

  for (const group of groups.values()) {
    const ordered = group
      .slice()
      .sort(
        (a, b) =>
          (degree.get(b) ?? 0) - (degree.get(a) ?? 0) ||
          (radius.get(b) ?? 0) - (radius.get(a) ?? 0) ||
          a.localeCompare(b),
      );
    const pos = new Map<string, [number, number]>();
    ordered.forEach((id, i) => {
      if (i === 0) {
        pos.set(id, [0, 0]);
        return;
      }
      // 黄金角螺旋：节点越多自然铺开，再交给碰撞消解微调。
      const ring = 34 + 27 * Math.sqrt(i);
      const angle = i * 2.399963229728653;
      pos.set(id, [Math.cos(angle) * ring, Math.sin(angle) * ring]);
    });

    // 标签感知碰撞消解（一次性，确定顺序）
    for (let step = 0; step < 600; step++) {
      const move = new Map<string, [number, number]>();
      const items = ordered.map((id) => ({ id, p: pos.get(id)! }));
      for (let a = 0; a < items.length; a++) {
        const A = items[a]!;
        const rax = radiusX(A.id);
        const ray = radiusY(A.id);
        for (let b = a + 1; b < items.length; b++) {
          const B = items[b]!;
          const rbx = radiusX(B.id);
          const rby = radiusY(B.id);
          let dx = B.p[0] - A.p[0];
          let dy = B.p[1] - A.p[1];
          if (dx === 0 && dy === 0) {
            dx = 1;
            dy = 0;
          }
          const nx = Math.abs(dx) / (rax + rbx + 8);
          const ny = Math.abs(dy) / (ray + rby + 8);
          if (nx >= 1 || ny >= 1) continue;
          const ma = move.get(A.id) ?? [0, 0];
          const mb = move.get(B.id) ?? [0, 0];
          if (nx > ny) {
            const push = (1 - nx) * (rax + rbx + 8) * 0.5;
            const sign = dx >= 0 ? 1 : -1;
            move.set(A.id, [ma[0] - push * sign, ma[1]]);
            move.set(B.id, [mb[0] + push * sign, mb[1]]);
          } else {
            const push = (1 - ny) * (ray + rby + 8) * 0.5;
            const sign = dy >= 0 ? 1 : -1;
            move.set(A.id, [ma[0], ma[1] - push * sign]);
            move.set(B.id, [mb[0], mb[1] + push * sign]);
          }
        }
      }
      const damp = step < 450 ? 0.8 : 0.55;
      for (const [id, m] of move) {
        const p = pos.get(id)!;
        pos.set(id, [p[0] + m[0] * damp, p[1] + m[1] * damp]);
      }
    }

    let x1 = Infinity;
    let y1 = Infinity;
    let x2 = -Infinity;
    let y2 = -Infinity;
    for (const id of ordered) {
      const p = pos.get(id)!;
      x1 = Math.min(x1, p[0] - radiusX(id));
      y1 = Math.min(y1, p[1] - radiusY(id));
      x2 = Math.max(x2, p[0] + radiusX(id));
      y2 = Math.max(y2, p[1] + radiusY(id));
    }
    islands.push({ pos, w: x2 - x1, h: y2 - y1, ox: x1, oy: y1 });
  }

  if (singletons.length > 0) {
    const cols = Math.ceil(Math.sqrt(singletons.length));
    const cellW = 130;
    const cellH = 54;
    const pos = new Map<string, [number, number]>();
    singletons
      .slice()
      .sort((a, b) => a.localeCompare(b))
      .forEach((id, i) => {
        const col = i % cols;
        const row = Math.floor(i / cols);
        pos.set(id, [col * cellW, row * cellH]);
      });
    let x1 = Infinity;
    let y1 = Infinity;
    let x2 = -Infinity;
    let y2 = -Infinity;
    for (const id of singletons) {
      const p = pos.get(id)!;
      x1 = Math.min(x1, p[0] - radiusX(id));
      y1 = Math.min(y1, p[1] - radiusY(id));
      x2 = Math.max(x2, p[0] + radiusX(id));
      y2 = Math.max(y2, p[1] + radiusY(id));
    }
    islands.push({ pos, w: x2 - x1, h: y2 - y1, ox: x1, oy: y1 });
  }

  // 岛间货架式打包：按高度降序，尽量排成接近 16:10 的画布。
  islands.sort((a, b) => b.h - a.h);
  let cursorX = 0;
  let cursorY = 0;
  let rowHeight = 0;
  for (const island of islands) {
    if (cursorX > 0 && cursorX + island.w > MAX_ISLAND_WIDTH) {
      cursorX = 0;
      cursorY += rowHeight + ISLAND_GAP;
      rowHeight = 0;
    }
    const dx = cursorX - island.ox;
    const dy = cursorY - island.oy;
    for (const [id, p] of island.pos) island.pos.set(id, [p[0] + dx, p[1] + dy]);
    cursorX += island.w + ISLAND_GAP;
    rowHeight = Math.max(rowHeight, island.h);
  }

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const island of islands) {
    for (const [id, p] of island.pos) {
      minX = Math.min(minX, p[0] - radiusX(id));
      minY = Math.min(minY, p[1] - radiusY(id));
      maxX = Math.max(maxX, p[0] + radiusX(id));
      maxY = Math.max(maxY, p[1] + radiusY(id));
    }
  }
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;

  const groupIndex = new Map<string, number>();
  [...groups.keys()].forEach((key, i) => groupIndex.set(key, i));

  const outNodes: MemoryGraphNode[] = inputNodes.map((n) => {
    const p = islands
      .map((island) => island.pos.get(n.id))
      .find((v): v is [number, number] => Boolean(v)) ?? [0, 0];
    const groupKey = communities.get(n.id) ?? n.id;
    const gi = groupIndex.get(groupKey) ?? 0;
    return {
      id: n.id,
      label: n.label,
      kind: n.kind,
      count: n.count,
      degree: degree.get(n.id) ?? 0,
      x: Math.round((p[0] - cx) * 10) / 10,
      y: Math.round((p[1] - cy) * 10) / 10,
      r: Math.round((radius.get(n.id) ?? 8) * 10) / 10,
      labelOn: labelIds.has(n.id),
      color: n.kind === "entity" ? "#ffb454" : (PALETTE[gi % PALETTE.length] ?? PALETTE[0]!),
      group: gi,
      samples: n.samples,
    };
  });

  return { nodes: outNodes, links, overlaps: countOverlaps(outNodes) };
}

/** 供测试使用：按同一套半径规则统计重叠对数。 */
export function countOverlaps(nodes: MemoryGraphNode[]): number {
  let overlaps = 0;
  for (let a = 0; a < nodes.length; a++) {
    const A = nodes[a]!;
    const rax = A.labelOn ? Math.max(A.r, textWidth(A.label) / 2 + 8) : A.r + 6;
    const ray = A.labelOn ? A.r + 15 : A.r + 6;
    for (let b = a + 1; b < nodes.length; b++) {
      const B = nodes[b]!;
      const rbx = B.labelOn ? Math.max(B.r, textWidth(B.label) / 2 + 8) : B.r + 6;
      const rby = B.labelOn ? B.r + 15 : B.r + 6;
      if (Math.abs(B.x - A.x) < rax + rbx + 2 && Math.abs(B.y - A.y) < ray + rby + 2) {
        overlaps++;
      }
    }
  }
  return overlaps;
}



