import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import {
  buildDiagramTools,
  escapeXml,
  layoutGraph,
  renderMermaid,
  renderSvg,
} from "./agent-diagram";
import { permissionRequestForTool } from "./permissions";
import { rmTree } from "./test-support/rm-tree";
import type { BuiltTool, ToolContext } from "./agent-tools";

let workspace: string;
let ctx: ToolContext;
let tool: BuiltTool;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

const nodes = [
  { id: "a", label: "开始", group: "入口" },
  { id: "b", label: "处理", group: "核心" },
  { id: "c", label: "结束", group: "出口" },
];
const edges = [
  { from: "a", to: "b", label: "输入" },
  { from: "b", to: "c" },
];

beforeAll(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-diagram-"));
  ctx = { workspace, allowShell: true } as ToolContext;
  tool = buildDiagramTools(ctx)[0]!;
});

afterAll(async () => {
  await rmTree(workspace);
});

describe("diagram 工具（真 SVG + Mermaid）", () => {
  test("注册了 diagram 工具", () => {
    expect(tool.name).toBe("diagram");
  });

  test("XML 转义防止注入", () => {
    expect(escapeXml(`<script>alert("x")</script>`)).toBe(
      "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;",
    );
  });

  test("BFS 分层：a→b→c 三层，LR 方向 x 递增", () => {
    const { laid, warnings } = layoutGraph(nodes, edges, "LR");
    expect(warnings.length).toBe(0);
    const a = laid.find((n) => n.id === "a")!;
    const b = laid.find((n) => n.id === "b")!;
    const c = laid.find((n) => n.id === "c")!;
    expect(a.level).toBe(0);
    expect(b.level).toBe(1);
    expect(c.level).toBe(2);
    expect(a.x).toBeLessThan(b.x!);
    expect(b.x).toBeLessThan(c.x!);
  });

  test("无效边与自环被忽略并给出告警", () => {
    const { warnings } = layoutGraph(
      nodes,
      [
        { from: "a", to: "ghost" },
        { from: "a", to: "a" },
      ],
      "TB",
    );
    expect(warnings.join("\n")).toContain("节点不存在");
    expect(warnings.join("\n")).toContain("自环");
  });

  test("SVG 内容含箭头、节点、分组配色，且标签被转义", () => {
    const { svg } = renderSvg(nodes, edges, "LR");
    expect(svg).toContain("<svg");
    expect(svg).toContain("marker-end");
    expect(svg).toContain("#E8F0FE");
    expect(svg).toContain("输入");

    const injected = renderSvg([{ id: "x", label: "<script>bad</script>" }], [], "LR").svg;
    expect(injected).toContain("&lt;script&gt;");
    expect(injected).not.toContain("<script>");
  });

  test("Mermaid 源包含 flowchart 与边", () => {
    const mmd = renderMermaid(nodes, edges, "TB");
    expect(mmd).toContain("flowchart TD");
    expect(mmd).toContain('a["开始"]');
    expect(mmd).toContain("a -->|输入| b");
  });

  test("端到端落盘：SVG + Mermaid 两份文件", async () => {
    const r = await tool.execute(
      "t1",
      {
        nodes,
        edges,
        direction: "LR",
        output: "diagrams/flow.svg",
      },
      undefined,
    );
    expect(textOf(r)).toContain("已生成图");
    const svg = readFileSync(path.join(workspace, "diagrams", "flow.svg"), "utf8");
    expect(svg).toContain("开始");
    expect(existsSync(path.join(workspace, "diagrams", "flow.mmd"))).toBe(true);
  });

  test("缺少 nodes / 非法扩展名时拒绝", async () => {
    expect(
      textOf(await tool.execute("t2", { nodes: [], edges: [], output: "a.svg" }, undefined)),
    ).toContain("nodes");
    expect(
      textOf(await tool.execute("t3", { nodes, edges, output: "a.png" }, undefined)),
    ).toContain(".svg");
  });

  test("节点 id 重复被拒绝", async () => {
    const r = await tool.execute(
      "t4",
      {
        nodes: [{ id: "dup" }, { id: "dup" }],
        edges: [],
        output: "dup.svg",
      },
      undefined,
    );
    expect(textOf(r)).toContain("重复");
  });

  test("权限：生成图走 edit", () => {
    const req = permissionRequestForTool({
      toolCallId: "t5",
      toolName: "diagram",
      args: { output: "diagrams/flow.svg" },
      workspace,
    } as never)!;
    expect(req.permission).toBe("edit");
  });
});
