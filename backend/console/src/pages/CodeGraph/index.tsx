import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Input, Spin, Empty, Tag } from "@/components/ui";
import {
  RefreshCw,
  Network,
  Sparkles,
  Crosshair,
  FileCode2,
} from "lucide-react";
import { codeReviewGraphApi, CodeGraphData } from "../../api/modules/codeReviewGraph";
import { useCodingTabsStore } from "../../stores/codingTabsStore";
import { useAgentStore } from "../../stores/agentStore";
import styles from "./index.module.less";

// ---------------------------------------------------------------------------
// Tiny self-contained force-directed graph (no external graph lib needed).
// ---------------------------------------------------------------------------
interface SimNode {
  id: string;
  name: string;
  kind: string;
  file: string;
  line: number;
  x: number;
  y: number;
  vx: number;
  vy: number;
  affected?: boolean;
  changed?: boolean;
}
interface SimLink {
  source: string;
  target: string;
  kind: string;
}

function buildSim(data: CodeGraphData): { nodes: SimNode[]; links: SimLink[] } {
  const nodesIn = data.nodes ?? [];
  const linksIn = data.links ?? [];
  const affected = new Set(data.report?.affected_symbols ?? []);
  const changed = new Set(data.report?.changed_symbols ?? []);
  const nodes: SimNode[] = nodesIn.map((n: any, i: any) => ({
    ...n,
    x: Math.cos((i / Math.max(1, nodesIn.length)) * Math.PI * 2) * 220 + 400,
    y: Math.sin((i / Math.max(1, nodesIn.length)) * Math.PI * 2) * 220 + 300,
    vx: 0,
    vy: 0,
    affected: affected.has(n.id),
    changed: changed.has(n.id),
  }));
  const links: SimLink[] = linksIn.map((l) => ({
    source: l.source,
    target: l.target,
    kind: l.kind,
  }));
  return { nodes, links };
}

function tickSim(
  nodes: SimNode[],
  links: SimLink[],
  width: number,
  height: number,
) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  // repulsion
  for (let i = 0; i < nodes.length; i++) {
    for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i];
      const b = nodes[j];
      let dx = a.x - b.x;
      let dy = a.y - b.y;
      let d2 = dx * dx + dy * dy;
      if (d2 < 1) d2 = 1;
      const f = 1400 / d2;
      const d = Math.sqrt(d2);
      const fx = (dx / d) * f;
      const fy = (dy / d) * f;
      a.vx += fx;
      a.vy += fy;
      b.vx -= fx;
      b.vy -= fy;
    }
  }
  // attraction along links
  for (const l of links) {
    const a = byId.get(l.source);
    const b = byId.get(l.target);
    if (!a || !b) continue;
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const d = Math.sqrt(dx * dx + dy * dy) || 1;
    const f = (d - 70) * 0.02;
    const fx = (dx / d) * f;
    const fy = (dy / d) * f;
    a.vx += fx;
    a.vy += fy;
    b.vx -= fx;
    b.vy -= fy;
  }
  // gravity to center
  for (const n of nodes) {
    n.vx += (width / 2 - n.x) * 0.002;
    n.vy += (height / 2 - n.y) * 0.002;
    n.vx *= 0.85;
    n.vy *= 0.85;
    n.x += n.vx;
    n.y += n.vy;
  }
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function CodeGraphPage() {
  const navigate = useNavigate();
  const [data, setData] = useState<CodeGraphData | null>(null);
  const [loading, setLoading] = useState(false);
  const [changedInput, setChangedInput] = useState("");
  const [selected, setSelected] = useState<SimNode | null>(null);
  const [error, setError] = useState<string | null>(null);

  const svgRef = useRef<SVGSVGElement | null>(null);
  const simRef = useRef<{ nodes: SimNode[]; links: SimLink[] } | null>(null);
  const rafRef = useRef<number>(0);

  const selectedAgent = useAgentStore((s) => s.selectedAgent);
  const openTab = useCodingTabsStore((s) => s.openTab);
  const setActiveTab = useCodingTabsStore((s) => s.setActiveTab);

  const load = useCallback(
    async (changedFiles: string[]) => {
      setLoading(true);
      setError(null);
      try {
        const g = await codeReviewGraphApi.getGraph(changedFiles, 1500);
        setData(g);
        simRef.current = buildSim(g);
      } catch (e: any) {
        setError(e?.message ?? "failed to load graph");
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    load([]);
  }, [load]);

  // Animation loop
  useEffect(() => {
    const loop = () => {
      const sim = simRef.current;
      const svg = svgRef.current;
      if (sim && svg) {
        const rect = svg.getBoundingClientRect();
        tickSim(sim.nodes, sim.links, rect.width || 800, rect.height || 600);
        // trigger re-render by bumping a state-less transform via direct DOM
        const nodeG = svg.querySelector("[data-nodes]");
        if (nodeG) {
          sim.nodes.forEach((n) => {
            const el = nodeG.querySelector<SVGGElement>(`[data-id="${cssEscape(n.id)}"]`);
            if (el) el.setAttribute("transform", `translate(${n.x},${n.y})`);
          });
        }
        const linkG = svg.querySelector("[data-links]");
        if (linkG) {
          sim.links.forEach((l: any, i: any) => {
            const a = sim.nodes.find((n) => n.id === l.source);
            const b = sim.nodes.find((n) => n.id === l.target);
            const el = linkG.querySelector<SVGLineElement>(`[data-i="${i}"]`);
            if (a && b && el) {
              el.setAttribute("x1", String(a.x));
              el.setAttribute("y1", String(a.y));
              el.setAttribute("x2", String(b.x));
              el.setAttribute("y2", String(b.y));
            }
          });
        }
      }
      rafRef.current = requestAnimationFrame(loop);
    };
    rafRef.current = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(rafRef.current);
  }, []);

  const onOpenFile = useCallback(
    (node: SimNode) => {
      setSelected(node);
      // Open the file in the Coding editor and jump to the symbol line.
      const path = node.file;
      openTab(selectedAgent, { path, content: "", dirty: false });
      setActiveTab(selectedAgent, path);
      navigate("/coding");
    },
    [navigate, openTab, setActiveTab, selectedAgent],
  );

  const onRefine = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      await codeReviewGraphApi.refine(
        changedInput.split(/[\s,]+/).filter(Boolean),
      );
      await load(changedInput.split(/[\s,]+/).filter(Boolean));
    } catch (e: any) {
      setError(e?.message ?? "refine failed");
    } finally {
      setLoading(false);
    }
  }, [changedInput, load]);

  const onApplyChanged = useCallback(() => {
    const files = changedInput.split(/[\s,]+/).filter(Boolean);
    load(files);
  }, [changedInput, load]);

  const sim = simRef.current;
  const report = data?.report ?? null;

  return (
    <div className={styles.page}>
      <div className={styles.toolbar}>
        <Network size={18} />
        <span className={styles.title}>Code Review Graph</span>
        <Input
          className={styles.changedInput}
          placeholder="changed files (space/comma separated) — blast-radius highlight"
          value={changedInput}
          onChange={(e: any) => setChangedInput(e.target.value)}
          onPressEnter={onApplyChanged}
        />
        <Button icon={<Crosshair size={14} />} onClick={onApplyChanged}>
          Analyze
        </Button>
        <Button icon={<Sparkles size={14} />} onClick={onRefine}>
          LSP Refine
        </Button>
        <Button
          icon={<RefreshCw size={14} />}
          onClick={() => load(changedInput.split(/[\s,]+/).filter(Boolean))}
        >
          Refresh
        </Button>
        {report && (
          <Tag color={report.risk_score >= 60 ? "red" : report.risk_score >= 30 ? "gold" : "green"}>
            risk {report.risk_score}/100
          </Tag>
        )}
        {loading && <Spin size="small" />}
      </div>

      {error && <div className={styles.error}>{error}</div>}

      <div className={styles.canvasWrap}>
        {!data && loading && (
          <div className={styles.center}>
            <Spin tip="Building code graph…" />
          </div>
        )}
        {data && (data.nodes?.length ?? 0) === 0 && (
          <div className={styles.center}>
            <Empty description="No graph yet — open a Coding project first" />
          </div>
        )}
        <svg ref={svgRef} className={styles.svg}>
          <g data-links>
            {sim?.links.map((l: any, i: any) => {
              const a = sim.nodes.find((n) => n.id === l.source);
              const b = sim.nodes.find((n) => n.id === l.target);
              if (!a || !b) return null;
              const dim =
                report && (report.affected_symbols?.length ?? 0) > 0 &&
                !a.affected && !b.affected;
              return (
                <line
                  key={i}
                  data-i={i}
                  x1={a.x}
                  y1={a.y}
                  x2={b.x}
                  y2={b.y}
                  className={dim ? styles.linkDim : styles.link}
                />
              );
            })}
          </g>
          <g data-nodes>
            {sim?.nodes.map((n) => {
              const dim =
                report && (report.affected_symbols?.length ?? 0) > 0 &&
                !n.affected && !n.changed;
              return (
                <g
                  key={n.id}
                  data-id={n.id}
                  transform={`translate(${n.x},${n.y})`}
                  className={`${styles.node} ${dim ? styles.nodeDim : ""} ${
                    n.changed ? styles.nodeChanged : n.affected ? styles.nodeAffected : ""
                  }`}
                  onClick={() => onOpenFile(n)}
                >
                  <circle
                    r={n.changed ? 8 : n.affected ? 6 : 4}
                    className={
                      n.changed ? styles.cChanged : n.affected ? styles.cAffected : styles.cOther
                    }
                  />
                  <text x={9} y={3} className={styles.nodeLabel}>
                    {n.name}
                  </text>
                </g>
              );
            })}
          </g>
        </svg>
      </div>

      {selected && (
        <div className={styles.detail}>
          <FileCode2 size={14} />
          <span>
            <b>{selected.name}</b> · {selected.kind}
          </span>
          <span className={styles.detailPath}>
            {selected.file}:{selected.line}
          </span>
          <span className={styles.hint}>click node to open in editor</span>
        </div>
      )}

      <div className={styles.legend}>
        <span><i className={styles.dotChanged} /> changed</span>
        <span><i className={styles.dotAffected} /> affected (blast radius)</span>
        <span><i className={styles.dotOther} /> other</span>
        <span className={styles.legendHint}>
          drag to pan · scroll to zoom · click to jump
        </span>
      </div>
    </div>
  );
}

// Minimal CSS.escape fallback (ids contain ":" and "/").
function cssEscape(s: string): string {
  if (typeof (window as any).CSS?.escape === "function") {
    return (window as any).CSS.escape(s);
  }
  return s.replace(/[^a-zA-Z0-9_-]/g, "\\$&");
}
