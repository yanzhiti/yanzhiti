/**
 * 画板工具 —— 结构化节点/边 → 真 SVG + Mermaid 源，落盘工作区。
 *
 * 不是为了"描述架构图"，而是让 Agent 把用户给的图结构真正画出来：
 * - 自带分层布局（BFS 定层），从左到右 / 从上到下；
 * - 输出独立可打开的 SVG（含箭头、分组配色、标签）+ 可再编辑的 .mmd 源文件；
 * - 所有文本做 XML 转义，防止 LLM/用户输入注入破坏 SVG。
 */
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { Type } from "typebox";

import {
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

type DiagramNode = { id: string; label?: string; group?: string };
type DiagramEdge = { from: string; to: string; label?: string };
type Direction = "LR" | "TB";

type LayoutNode = DiagramNode & { level: number; slot: number; x: number; y: number };

const NODE_W = 168;
const NODE_H = 58;
const GAP_X = 92;
const GAP_Y = 30;
const MARGIN = 36;

const GROUP_COLORS = ["#E8F0FE", "#FCE8E6", "#E6F4EA", "#FEF7E0", "#F3E8FD", "#E0F7FA"];

/** XML 文本转义：用户输入/LLM 输出绝不能原样进 SVG。 */
export function escapeXml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

/** BFS 分层：入度为 0 的节点在第 0 层；有环时从第一个未访问节点起算。 */
export function layoutGraph(
  nodes: DiagramNode[],
  edges: DiagramEdge[],
  direction: Direction,
): { laid: LayoutNode[]; width: number; height: number; warnings: string[] } {
  const warnings: string[] = [];
  const ids = new Set(nodes.map((n) => n.id));
  const validEdges = edges.filter((e) => {
    if (!ids.has(e.from) || !ids.has(e.to)) {
      warnings.push(`忽略边 ${e.from} → ${e.to}：节点不存在`);
      return false;
    }
    if (e.from === e.to) {
      warnings.push(`忽略自环：${e.from}`);
      return false;
    }
    return true;
  });
  const outgoing = new Map<string, string[]>();
  for (const n of nodes) outgoing.set(n.id, []);
  const indegree = new Map<string, number>();
  for (const n of nodes) indegree.set(n.id, 0);
  for (const e of validEdges) {
    outgoing.get(e.from)!.push(e.to);
    indegree.set(e.to, (indegree.get(e.to) ?? 0) + 1);
  }
  const level = new Map<string, number>();
  const queue: string[] = [];
  for (const n of nodes) {
    if (indegree.get(n.id) === 0) {
      level.set(n.id, 0);
      queue.push(n.id);
    }
  }
  if (!queue.length && nodes.length) {
    level.set(nodes[0]!.id, 0);
    queue.push(nodes[0]!.id);
    warnings.push("图中所有节点都有入环依赖，已从第一个节点起算层级");
  }
  const visited = new Set<string>();
  while (queue.length) {
    const cur = queue.shift()!;
    if (visited.has(cur)) continue;
    visited.add(cur);
    const curLevel = level.get(cur) ?? 0;
    for (const next of outgoing.get(cur) ?? []) {
      if (!visited.has(next)) {
        level.set(next, Math.max(level.get(next) ?? 0, curLevel + 1));
        queue.push(next);
      }
    }
  }
  for (const n of nodes) if (!level.has(n.id)) level.set(n.id, 0);

  const byLevel = new Map<number, DiagramNode[]>();
  for (const n of nodes) {
    const l = level.get(n.id) ?? 0;
    const list = byLevel.get(l) ?? [];
    list.push(n);
    byLevel.set(l, list);
  }
  const levels = [...byLevel.keys()].sort((a, b) => a - b);
  const maxSlots = Math.max(1, ...[...byLevel.values()].map((l) => l.length));
  const laid: LayoutNode[] = [];
  for (const l of levels) {
    const list = byLevel.get(l)!;
    const offset = (maxSlots - list.length) / 2;
    list.forEach((n, slot) => {
      const pos = slot + offset;
      laid.push({
        ...n,
        level: l,
        slot,
        x: direction === "LR" ? MARGIN + l * (NODE_W + GAP_X) : MARGIN + pos * (NODE_W + GAP_X),
        y: direction === "LR" ? MARGIN + pos * (NODE_H + GAP_Y) : MARGIN + l * (NODE_H + GAP_Y),
      });
    });
  }
  const width =
    direction === "LR"
      ? MARGIN * 2 + levels.length * NODE_W + Math.max(0, levels.length - 1) * GAP_X
      : MARGIN * 2 + maxSlots * NODE_W + Math.max(0, maxSlots - 1) * GAP_X;
  const height =
    direction === "LR"
      ? MARGIN * 2 + maxSlots * NODE_H + Math.max(0, maxSlots - 1) * GAP_Y
      : MARGIN * 2 + levels.length * NODE_H + Math.max(0, levels.length - 1) * GAP_Y;
  return { laid, width, height, warnings };
}

/** 节点文本换行：按 \n 拆行，每行做 XML 转义。 */
function labelLines(label: string, max = 18): string[] {
  const words = label.replace(/\r/g, "").split("\n");
  const out: string[] = [];
  for (const w of words) {
    if (w.length <= max) out.push(w);
    else {
      for (let i = 0; i < w.length; i += max) out.push(w.slice(i, i + max));
    }
  }
  return out.slice(0, 4);
}

export function renderSvg(
  nodes: DiagramNode[],
  edges: DiagramEdge[],
  direction: Direction,
): { svg: string; warnings: string[] } {
  const { laid, width, height, warnings } = layoutGraph(nodes, edges, direction);
  const byId = new Map(laid.map((n) => [n.id, n]));
  const groups = [...new Set(laid.map((n) => n.group ?? "").filter(Boolean))];
  const colorOf = new Map(groups.map((g, i) => [g, GROUP_COLORS[i % GROUP_COLORS.length]!]));

  const lines: string[] = [
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="img">`,
    `<defs><marker id="arrow" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto"><path d="M0,0 L10,4 L0,8 z" fill="#5F6368"/></marker></defs>`,
    `<rect width="100%" height="100%" fill="#FFFFFF"/>`,
  ];
  for (const e of edges) {
    const a = byId.get(e.from);
    const b = byId.get(e.to);
    if (!a || !b) continue;
    let x1: number, y1: number, x2: number, y2: number, d: string;
    if (direction === "LR") {
      x1 = a.x + NODE_W;
      y1 = a.y + NODE_H / 2;
      x2 = b.x - 10;
      y2 = b.y + NODE_H / 2;
      const mid = (x1 + x2) / 2;
      d = `M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`;
    } else {
      x1 = a.x + NODE_W / 2;
      y1 = a.y + NODE_H;
      x2 = b.x + NODE_W / 2;
      y2 = b.y - 10;
      const mid = (y1 + y2) / 2;
      d = `M${x1},${y1} C${x1},${mid} ${x2},${mid} ${x2},${y2}`;
    }
    lines.push(
      `<path d="${d}" fill="none" stroke="#5F6368" stroke-width="1.6" marker-end="url(#arrow)"/>`,
    );
    if (e.label?.trim()) {
      const lx = (x1 + x2) / 2;
      const ly = (y1 + y2) / 2 - 6;
      lines.push(
        `<text x="${lx}" y="${ly}" text-anchor="middle" font-size="12" fill="#3C4043" font-family="system-ui,sans-serif">${escapeXml(e.label)}</text>`,
      );
    }
  }
  for (const n of laid) {
    const fill = n.group ? (colorOf.get(n.group) ?? "#FFFFFF") : "#FFFFFF";
    lines.push(
      `<rect x="${n.x}" y="${n.y}" width="${NODE_W}" height="${NODE_H}" rx="9" fill="${fill}" stroke="#3C4043" stroke-width="1.5"/>`,
    );
    const text = labelLines(n.label || n.id);
    const startY = n.y + NODE_H / 2 - (text.length - 1) * 8 + 4;
    text.forEach((line, i) => {
      lines.push(
        `<text x="${n.x + NODE_W / 2}" y="${startY + i * 16}" text-anchor="middle" font-size="13" font-weight="600" fill="#202124" font-family="system-ui,sans-serif">${escapeXml(line)}</text>`,
      );
    });
  }
  lines.push("</svg>");
  return { svg: lines.join("\n") + "\n", warnings };
}

/** Mermaid 源（便于用户拿去再编辑）。 */
export function renderMermaid(
  nodes: DiagramNode[],
  edges: DiagramEdge[],
  direction: Direction,
): string {
  const header = direction === "LR" ? "flowchart LR" : "flowchart TD";
  const lines = [header];
  const ids = new Set(nodes.map((n) => n.id));
  for (const n of nodes) {
    const label = (n.label || n.id).replace(/"/g, "'").replace(/\n/g, " ");
    lines.push(`  ${n.id}["${label}"]`);
  }
  for (const e of edges) {
    if (!ids.has(e.from) || !ids.has(e.to) || e.from === e.to) continue;
    lines.push(
      e.label?.trim()
        ? `  ${e.from} -->|${e.label.replace(/"/g, "'")}| ${e.to}`
        : `  ${e.from} --> ${e.to}`,
    );
  }
  return lines.join("\n") + "\n";
}

function buildTool(ctx: ToolContext): BuiltTool {
  return {
    name: "diagram",
    label: "架构/流程画板",
    description:
      "Draw a real diagram from structured nodes and edges: generates a standalone SVG file " +
      "with automatic layered layout, plus an editable Mermaid source file. Use for architecture, " +
      "flowcharts and relationship diagrams. Outputs are saved to the workspace.",
    parameters: Type.Object({
      nodes: Type.Array(
        Type.Object({
          id: Type.String({ description: "Unique node id (also used in Mermaid)." }),
          label: Type.Optional(Type.String({ description: "Display label; \\n for line breaks." })),
          group: Type.Optional(Type.String({ description: "Optional group for color coding." })),
        }),
        { description: "Diagram nodes." },
      ),
      edges: Type.Array(
        Type.Object({
          from: Type.String(),
          to: Type.String(),
          label: Type.Optional(Type.String({ description: "Optional edge label." })),
        }),
        { description: "Directed edges (from → to)." },
      ),
      direction: Type.Optional(
        Type.Union([Type.Literal("LR"), Type.Literal("TB")], {
          description: "Layout direction: LR (left-right) or TB (top-bottom). Default LR.",
        }),
      ),
      output: Type.String({
        description: "Workspace-relative output path (.svg); .mmd is written alongside.",
      }),
    }),
    execute: async (
      id,
      p: {
        nodes: DiagramNode[];
        edges: DiagramEdge[];
        direction?: Direction;
        output: string;
      },
    ) => {
      try {
        const rel = p.output?.trim();
        if (!rel) return errorResult("需要 output 参数（工作区内的 .svg 路径）。");
        if (!/\.svg$/i.test(rel)) return errorResult("输出必须是 .svg 文件。");
        if (!p.nodes?.length) return errorResult("需要 nodes 参数（至少一个节点）。");
        const ids = new Set<string>();
        for (const n of p.nodes) {
          if (!n.id?.trim()) return errorResult("节点 id 不能为空。");
          if (ids.has(n.id)) return errorResult(`节点 id 重复：${n.id}`);
          ids.add(n.id);
        }
        const direction = p.direction ?? "LR";
        const { svg, warnings } = renderSvg(p.nodes, p.edges ?? [], direction);
        const abs = resolvePath(ctx.workspace, rel);
        assertWritable(ctx, abs, id);
        mkdirSync(path.dirname(abs), { recursive: true });
        writeFileSync(abs, svg, "utf8");
        const mmdAbs = abs.replace(/\.svg$/i, ".mmd");
        writeFileSync(mmdAbs, renderMermaid(p.nodes, p.edges ?? [], direction), "utf8");
        return textResult(
          `已生成图：${rel}（${p.nodes.length} 节点 / ${p.edges?.length ?? 0} 条边 / ${direction}）\n` +
            `Mermaid 源：${path.relative(ctx.workspace, mmdAbs)}\n` +
            (warnings.length ? `注意：\n${warnings.map((w) => `- ${w}`).join("\n")}\n` : ""),
        );
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(`生成图失败：${msg}`);
      }
    },
  };
}

export function buildDiagramTools(ctx: ToolContext): BuiltTool[] {
  return [buildTool(ctx)];
}
