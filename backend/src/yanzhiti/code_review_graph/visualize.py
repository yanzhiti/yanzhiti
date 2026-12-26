# -*- coding: utf-8 -*-
"""Export the code graph (and an impact report) as an interactive D3.js HTML.

Produces a single self-contained ``.html`` file (D3 loaded from CDN) with a
force-directed graph.  Nodes are symbols; edges are call/use/import/inherit
relations.  When given an :class:`ImpactReport`, the *blast radius* nodes are
highlighted and the rest dimmed, so architecture bottlenecks / coupling
hotspots are visible at a glance — no code leaves the machine.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

from .graph_store import GraphStore
from .impact import ImpactReport

_logger = logging.getLogger(__name__)

_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>CodeReview Graphs</title>
<script src="https://d3js.org/d3.v7.min.js"></script>
<style>
  body { margin: 0; font-family: -apple-system, system-ui, sans-serif; background: #0f1117; color: #e6e6e6; }
  #hud { position: fixed; top: 12px; left: 12px; z-index: 10; background: rgba(20,24,33,.9);
         padding: 10px 14px; border-radius: 8px; font-size: 13px; max-width: 320px; }
  #hud b { color: #7fd1ff; }
  .legend span { display: inline-block; margin-right: 10px; }
  .dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 4px; }
  svg { width: 100vw; height: 100vh; display: block; }
  .link { stroke: #3a4150; stroke-opacity: .5; }
  .node text { fill: #cfd6e4; font-size: 10px; pointer-events: none; }
  .affected { stroke: #ff5d5d; stroke-width: 2px; }
  .changed { stroke: #ffd166; stroke-width: 3px; }
  .dim { opacity: .15; }
  #tip { position: fixed; pointer-events: none; background: #1b2030; border: 1px solid #333;
         padding: 6px 9px; border-radius: 6px; font-size: 12px; opacity: 0; z-index: 20; }
</style>
</head>
<body>
<div id="hud">
  <div><b>CodeReview Graphs</b></div>
  <div>Nodes: <span id="ncount">0</span> · Edges: <span id="ecount">0</span></div>
  <div id="risk"></div>
  <div class="legend" style="margin-top:6px">
    <span><i class="dot" style="background:#ffd166"></i>changed</span>
    <span><i class="dot" style="background:#ff5d5d"></i>affected</span>
    <span><i class="dot" style="background:#6cb4ff"></i>other</span>
  </div>
  <div style="margin-top:6px;opacity:.7">scroll=zoom · drag=pan · hover=detail</div>
</div>
<div id="tip"></div>
<svg></svg>
<script>
const DATA = __DATA__;
const REPORT = __REPORT__;
const affected = new Set(REPORT.affected_symbols || []);
const changed = new Set(REPORT.changed_symbols || []);
const svg = d3.select("svg");
const tip = d3.select("#tip");
let width = window.innerWidth, height = window.innerHeight;
svg.attr("viewBox", [0,0,width,height]);
const sim = d3.forceSimulation(DATA.nodes)
  .force("link", d3.forceLink(DATA.links).id(d=>d.id).distance(60))
  .force("charge", d3.forceManyBody().strength(-120))
  .force("center", d3.forceCenter(width/2, height/2))
  .force("collide", d3.forceCollide(14));
const link = svg.append("g").selectAll("line").data(DATA.links).join("line").attr("class","link");
const node = svg.append("g").selectAll("g").data(DATA.nodes).join("g")
  .attr("class", d => {
    if (changed.has(d.id)) return "node changed";
    if (affected.has(d.id)) return "node affected";
    return "node";
  })
  .call(d3.drag()
    .on("start",(e,d)=>{ if(!e.active) sim.alphaTarget(.3).restart(); d.fx=d.x; d.fy=d.y; })
    .on("drag",(e,d)=>{ d.fx=e.x; d.fy=e.y; })
    .on("end",(e,d)=>{ if(!e.active) sim.alphaTarget(0); d.fx=null; d.fy=null; }));
node.append("circle").attr("r", d => changed.has(d.id)?8: affected.has(d.id)?6:4)
  .attr("fill", d => changed.has(d.id)?"#ffd166": affected.has(d.id)?"#ff5d5d":"#6cb4ff");
node.append("text").text(d => d.name).attr("x", 9).attr("y", 3);
// dim non-affected when a report is present
if (REPORT && REPORT.changed_symbols && REPORT.changed_symbols.length) {
  node.classed("dim", d => !changed.has(d.id) && !affected.has(d.id));
  link.classed("dim", d => !affected.has(d.src) && !affected.has(d.dst));
}
node.on("mouseover",(e,d)=>{
  tip.style("opacity",1).html(`<b>${d.name}</b><br>${d.kind} · ${d.file}:${d.line}`);
}).on("mousemove",(e)=>tip.style("left",(e.clientX+12)+"px").style("top",(e.clientY+12)+"px"))
  .on("mouseout",()=>tip.style("opacity",0));
sim.on("tick",()=>{
  link.attr("x1",d=>d.source.x).attr("y1",d=>d.source.y)
      .attr("x2",d=>d.target.x).attr("y2",d=>d.target.y);
  node.attr("transform",d=>`translate(${d.x},${d.y})`);
});
d3.select("#ncount").text(DATA.nodes.length);
d3.select("#ecount").text(DATA.links.length);
if (REPORT && REPORT.risk_score != null) {
  d3.select("#risk").html(`Risk: <b>${REPORT.risk_score}/100</b>` +
    (REPORT.test_gap && REPORT.test_gap.length ? ` · test gap: ${REPORT.test_gap.length}` : ""));
}
svg.call(d3.zoom().on("zoom",(e)=>{
  svg.selectAll("g").attr("transform", e.transform);
}));
</script>
</body>
</html>
"""


def export_html(
    store: GraphStore,
    out_path: Path,
    report: Optional[ImpactReport] = None,
    max_nodes: int = 1500,
) -> Path:
    """Write an interactive D3 graph HTML to *out_path*. Returns the path."""
    data, report_dict = _build_graph_data(store, report, max_nodes)
    html = _HTML_TEMPLATE.replace("__DATA__", json.dumps(data)).replace(
        "__REPORT__", json.dumps(report_dict)
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    _logger.info("Wrote graph HTML (%d nodes, %d links) -> %s",
                 len(data["nodes"]), len(links := data["links"]), out_path)
    return out_path


def _build_graph_data(
    store: GraphStore,
    report: Optional[ImpactReport],
    max_nodes: int,
) -> tuple[dict, dict]:
    """Return ``(graph_data, report_dict)`` for both HTML and JSON export."""
    g = store.load_full()

    # Optionally restrict to the blast radius for readability.
    if report is not None and report.affected_symbols:
        keep = set(report.affected_symbols) | set(report.changed_symbols)
        nodes = [s for sid, s in g.symbols.items() if sid in keep]
        # Always include up to max_nodes if radius is tiny.
        if len(nodes) < 50:
            nodes = list(g.symbols.values())[:max_nodes]
    else:
        nodes = list(g.symbols.values())[:max_nodes]

    node_ids = {s.id for s in nodes}
    links = [
        {"source": e.src, "target": e.dst, "kind": e.kind}
        for e in g.edges
        if e.src in node_ids and e.dst in node_ids
    ][:20000]

    data = {
        "nodes": [
            {
                "id": s.id,
                "name": s.name,
                "kind": s.kind,
                "file": s.file,
                "line": s.start_line,
            }
            for s in nodes
        ],
        "links": links,
    }
    report_dict = report.to_dict() if report is not None else {}
    return data, report_dict


def graph_json(
    store: GraphStore,
    report: Optional[ImpactReport] = None,
    max_nodes: int = 1500,
) -> dict:
    """Return the graph as a JSON-serializable dict (for a REST API).

    Same payload the D3 HTML consumes, plus ``report`` and the raw
    ``risk_score`` so the React page can render blast-radius highlights.
    """
    data, report_dict = _build_graph_data(store, report, max_nodes)
    return {
        "nodes": data["nodes"],
        "links": data["links"],
        "report": report_dict,
    }
