import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { LocateFixedIcon, MinusIcon, PlusIcon, SearchIcon, WaypointsIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Spinner } from "@ui/spinner";
import { cn } from "@lib/utils";
import { useT } from "@stores/ui-lang";
import type {
  MemoryGraphData,
  MemoryGraphLink,
  MemoryGraphMode,
  MemoryGraphNode,
} from "@/shared/memory";

interface Props {
  /** 点击"在记忆列表查看"时，把节点名回填到记忆库搜索。 */
  onOpenMemory: (query: string) => void;
}

interface ViewState {
  x: number;
  y: number;
  k: number;
}

interface PanState {
  sx: number;
  sy: number;
  x: number;
  y: number;
  moved: boolean;
}

const NODE_TEXT_MAX = 14;

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v));
}

function truncateLabel(label: string): string {
  return label.length > NODE_TEXT_MAX ? `${label.slice(0, NODE_TEXT_MAX)}…` : label;
}

/**
 * 记忆图谱视图。
 *
 * 坐标来自主进程 memory-graph-layout（离线计算），这里只做 SVG 渲染 + 缩放/平移，
 * 不运行任何 force / requestAnimationFrame，避免持续闪烁与标签抖动。
 */
export function MemoryGraphView({ onOpenMemory }: Props) {
  const t = useT();
  const [mode, setMode] = useState<MemoryGraphMode>("tag");
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoverId, setHoverId] = useState<string | null>(null);
  const [view, setView] = useState<ViewState>({ x: 0, y: 0, k: 1 });
  const [size, setSize] = useState({ w: 0, h: 0 });

  const wrapRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const panRef = useRef<PanState | null>(null);
  const suppressClickRef = useRef(false);

  const { data, isLoading } = useQuery({
    queryKey: ["memory-graph", mode],
    queryFn: () => rpcClient.memoryGraph({ mode }),
    placeholderData: (prev) => prev,
    staleTime: 30_000,
    refetchOnWindowFocus: false,
  });
  const graph = data?.graph;

  useEffect(() => {
    setSelectedId(null);
  }, [mode]);

  // 容器尺寸：首帧与窗口变化时重算视图。
  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (rect) setSize({ w: rect.width, h: rect.height });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const nodes = graph?.nodes ?? [];
  const links = graph?.links ?? [];

  const byId = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const adjacency = useMemo(() => {
    const map = new Map<string, { id: string; weight: number }[]>();
    for (const n of nodes) map.set(n.id, []);
    for (const l of links) {
      map.get(l.source)?.push({ id: l.target, weight: l.weight });
      map.get(l.target)?.push({ id: l.source, weight: l.weight });
    }
    return map;
  }, [nodes, links]);

  // 总览只显示 14 个核心标签，放大后再显示第二层。
  const tier1 = useMemo(() => {
    return new Set(
      nodes
        .slice()
        .sort((a, b) => b.degree - a.degree || b.count - a.count || a.id.localeCompare(b.id))
        .slice(0, 14)
        .map((n) => n.id),
    );
  }, [nodes]);

  const fit = useCallback(() => {
    if (!graph || nodes.length === 0 || size.w === 0 || size.h === 0) return;
    let x1 = Infinity;
    let y1 = Infinity;
    let x2 = -Infinity;
    let y2 = -Infinity;
    for (const n of nodes) {
      const padX = n.labelOn ? 54 : 18;
      x1 = Math.min(x1, n.x - padX);
      x2 = Math.max(x2, n.x + padX);
      y1 = Math.min(y1, n.y - n.r - 12);
      y2 = Math.max(y2, n.y + n.r + 24);
    }
    const bw = Math.max(1, x2 - x1);
    const bh = Math.max(1, y2 - y1);
    const k = clamp(Math.min(size.w / bw, size.h / bh) * 0.94, 0.2, 2.4);
    setView({
      k,
      x: size.w / 2 - ((x1 + x2) / 2) * k,
      y: size.h / 2 - ((y1 + y2) / 2) * k,
    });
  }, [graph, nodes, size.w, size.h]);

  useEffect(() => {
    fit();
  }, [fit]);

  // 原生 wheel 监听：React 的 onWheel 无法稳定 preventDefault。
  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      setView((v) => {
        const k = clamp(v.k * (e.deltaY < 0 ? 1.14 : 1 / 1.14), 0.2, 4);
        const ratio = k / v.k;
        return { k, x: mx - (mx - v.x) * ratio, y: my - (my - v.y) * ratio };
      });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  const selected = selectedId ? byId.get(selectedId) : null;
  const neighbors = useMemo(() => {
    if (!selected) return [];
    return (adjacency.get(selected.id) ?? [])
      .slice()
      .sort((a, b) => b.weight - a.weight)
      .map((item) => byId.get(item.id))
      .filter((n): n is MemoryGraphNode => Boolean(n));
  }, [selected, adjacency, byId]);

  const q = query.trim().toLowerCase();
  const isMatch = (n: MemoryGraphNode) => !q || n.label.toLowerCase().includes(q);
  const focusNode = (n: MemoryGraphNode) => {
    const k = Math.max(view.k, 1.15);
    setView({ k, x: size.w / 2 - n.x * k, y: size.h / 2 - n.y * k });
  };

  const highlight = useMemo(() => {
    if (!selected) return null;
    const keep = new Set<string>([selected.id]);
    for (const n of neighbors) keep.add(n.id);
    return keep;
  }, [selected, neighbors]);

  const showLabel = (n: MemoryGraphNode): boolean => {
    if (selectedId === n.id || hoverId === n.id) return true;
    if (highlight?.has(n.id)) return true;
    if (q) return isMatch(n);
    if (!n.labelOn) return false;
    return view.k >= 0.72 || tier1.has(n.id);
  };

  const linkVisible = (l: MemoryGraphLink): boolean => {
    if (!q) return true;
    const a = byId.get(l.source);
    const b = byId.get(l.target);
    return Boolean(a && b && (isMatch(a) || isMatch(b)));
  };

  const onNodeClick = (e: React.MouseEvent, n: MemoryGraphNode) => {
    if (suppressClickRef.current) return;
    e.stopPropagation();
    setSelectedId((prev) => (prev === n.id ? null : n.id));
  };

  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if (e.button !== 0) return;
    if ((e.target as Element).closest("[data-node]")) return;
    panRef.current = { sx: e.clientX, sy: e.clientY, x: view.x, y: view.y, moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const pan = panRef.current;
    if (!pan) return;
    const dx = e.clientX - pan.sx;
    const dy = e.clientY - pan.sy;
    if (Math.abs(dx) + Math.abs(dy) > 3) pan.moved = true;
    setView((v) => ({ ...v, x: pan.x + dx, y: pan.y + dy }));
  };

  const endPan = (e: React.PointerEvent<SVGSVGElement>) => {
    const pan = panRef.current;
    if (!pan) return;
    suppressClickRef.current = pan.moved;
    panRef.current = null;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
  };

  const submitSearch = () => {
    const hit = nodes.find((n) => n.label.toLowerCase().includes(q) && isMatch(n));
    if (!hit) return;
    setSelectedId(hit.id);
    focusNode(hit);
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1 rounded-lg border p-0.5">
          <Button
            size="sm"
            variant={mode === "tag" ? "default" : "ghost"}
            className="h-7 text-xs"
            onClick={() => setMode("tag")}
          >
            {t("memory.graph.mode.tag")}
          </Button>
          <Button
            size="sm"
            variant={mode === "entity" ? "default" : "ghost"}
            className="h-7 text-xs"
            onClick={() => setMode("entity")}
          >
            {t("memory.graph.mode.entity")}
          </Button>
        </div>

        <div className="relative">
          <SearchIcon className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submitSearch();
              if (e.key === "Escape") setQuery("");
            }}
            placeholder={t("memory.graph.searchPh")}
            className="h-7 w-52 pl-7 text-xs"
          />
        </div>

        <span className="text-[11px] text-muted-foreground">
          {t("memory.graph.stats", { nodes: String(nodes.length), links: String(links.length) })}
        </span>

        <div className="ml-auto flex items-center gap-1">
          <Button
            size="icon-sm"
            variant="ghost"
            title={t("memory.graph.zoomOut")}
            onClick={() => setView((v) => ({ ...v, k: clamp(v.k / 1.2, 0.2, 4) }))}
          >
            <MinusIcon className="size-3.5" />
          </Button>
          <Button
            size="icon-sm"
            variant="ghost"
            title={t("memory.graph.zoomIn")}
            onClick={() => setView((v) => ({ ...v, k: clamp(v.k * 1.2, 0.2, 4) }))}
          >
            <PlusIcon className="size-3.5" />
          </Button>
          <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={fit}>
            <LocateFixedIcon className="size-3.5" />
            {t("memory.graph.fit")}
          </Button>
        </div>
      </div>

      <div
        ref={wrapRef}
        className="relative min-h-[420px] flex-1 overflow-hidden rounded-xl border bg-card"
      >
        {isLoading && nodes.length === 0 ? (
          <div className="absolute inset-0 flex items-center justify-center">
            <Spinner />
          </div>
        ) : nodes.length === 0 ? (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 px-8 text-center text-xs text-muted-foreground">
            <WaypointsIcon className="size-6" />
            <p>{t("memory.graph.empty")}</p>
          </div>
        ) : (
          <svg
            ref={svgRef}
            className="size-full cursor-grab touch-none select-none text-foreground active:cursor-grabbing"
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={endPan}
            onPointerCancel={endPan}
            onClick={() => {
              if (suppressClickRef.current) {
                suppressClickRef.current = false;
                return;
              }
              setSelectedId(null);
            }}
          >
            <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
              <g>
                {links.map((l) => {
                  if (!linkVisible(l)) return null;
                  const a = byId.get(l.source);
                  const b = byId.get(l.target);
                  if (!a || !b) return null;
                  const active =
                    selectedId === l.source ||
                    selectedId === l.target ||
                    (highlight?.has(l.source) && highlight?.has(l.target));
                  const faded = Boolean(selectedId) && !active;
                  return (
                    <line
                      key={`${l.source}\u0000${l.target}`}
                      x1={a.x}
                      y1={a.y}
                      x2={b.x}
                      y2={b.y}
                      stroke={active ? "var(--primary)" : "var(--border)"}
                      strokeWidth={active ? 1.8 : Math.min(2, 0.8 + Math.log2(l.weight + 1) * 0.5)}
                      opacity={faded ? 0.06 : active ? 0.9 : 0.38}
                    />
                  );
                })}
              </g>
              <g>
                {nodes.map((n) => {
                  const match = isMatch(n);
                  const dim = (Boolean(selectedId) && !highlight?.has(n.id)) || !match;
                  const label = showLabel(n);
                  return (
                    <g
                      key={n.id}
                      data-node
                      transform={`translate(${n.x} ${n.y})`}
                      className="cursor-pointer"
                      opacity={dim ? 0.14 : 1}
                      onMouseEnter={() => setHoverId(n.id)}
                      onMouseLeave={() => setHoverId((prev) => (prev === n.id ? null : prev))}
                      onClick={(e) => onNodeClick(e, n)}
                    >
                      <title>
                        {n.label} · {n.count}
                      </title>
                      <circle r={n.r + 7} fill="transparent" />
                      <circle
                        r={n.r}
                        fill={n.color}
                        stroke={selectedId === n.id ? "var(--foreground)" : "var(--background)"}
                        strokeWidth={selectedId === n.id ? 3 : 1.5}
                      />
                      <text
                        y={n.r + 14}
                        textAnchor="middle"
                        fontSize={n.id && tier1.has(n.id) ? 14 : 12}
                        fill="var(--foreground)"
                        stroke="var(--background)"
                        strokeWidth={3}
                        paintOrder="stroke"
                        pointerEvents="none"
                        opacity={label ? 1 : 0}
                      >
                        {truncateLabel(n.label)}
                      </text>
                    </g>
                  );
                })}
              </g>
            </g>
          </svg>
        )}

        {selected ? (
          <div className="absolute inset-y-3 right-3 flex w-72 flex-col overflow-hidden rounded-xl border bg-card/95 shadow-lg backdrop-blur">
            <div className="flex items-start gap-2 border-b px-4 py-3">
              <div className="min-w-0 flex-1">
                <h3 className="truncate text-sm font-semibold">{selected.label}</h3>
                <p className="text-[11px] text-muted-foreground">
                  {t("memory.graph.nodeMeta", {
                    kind:
                      selected.kind === "entity"
                        ? t("memory.graph.kind.entity")
                        : t("memory.graph.kind.tag"),
                    count: String(selected.count),
                    degree: String(selected.degree),
                  })}
                </p>
              </div>
              <Button
                size="icon-sm"
                variant="ghost"
                className="h-6 w-6 shrink-0"
                onClick={() => setSelectedId(null)}
              >
                ×
              </Button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
              <h4 className="mb-2 text-[10px] font-medium tracking-wide text-muted-foreground uppercase">
                {t("memory.graph.related")}
              </h4>
              <div className="flex flex-wrap gap-1.5">
                {neighbors.length === 0 ? (
                  <span className="text-[11px] text-muted-foreground">—</span>
                ) : (
                  neighbors.map((n) => (
                    <button
                      key={n.id}
                      type="button"
                      className="inline-flex items-center gap-1.5 rounded-md border bg-background px-2 py-1 text-[11px] hover:border-primary hover:text-primary"
                      onClick={() => {
                        setSelectedId(n.id);
                        focusNode(n);
                      }}
                    >
                      <span className="size-1.5 rounded-full" style={{ background: n.color }} />
                      {n.label}
                    </button>
                  ))
                )}
              </div>

              <h4 className="mt-4 mb-2 text-[10px] font-medium tracking-wide text-muted-foreground uppercase">
                {t("memory.graph.samples")}
              </h4>
              <div className="flex flex-col gap-2">
                {selected.samples.length === 0 ? (
                  <span className="text-[11px] text-muted-foreground">—</span>
                ) : (
                  selected.samples.map((s) => (
                    <p
                      key={s.id}
                      className="rounded-md border bg-background px-2.5 py-2 text-[11px] leading-relaxed"
                    >
                      {s.content}
                    </p>
                  ))
                )}
              </div>
            </div>

            <div className="border-t p-3">
              <Button
                size="sm"
                variant="outline"
                className="w-full text-xs"
                onClick={() => onOpenMemory(selected.label)}
              >
                {t("memory.graph.openInList")}
              </Button>
            </div>
          </div>
        ) : null}

        <div className="pointer-events-none absolute bottom-3 left-3 rounded-lg border bg-card/90 px-2.5 py-1.5 text-[10px] text-muted-foreground backdrop-blur">
          {t("memory.graph.hint")}
        </div>

        {graph ? (
          <div className="pointer-events-none absolute top-3 left-3 rounded-lg border bg-card/90 px-2.5 py-1.5 text-[10px] text-muted-foreground backdrop-blur">
            {t("memory.graph.caption", {
              mode:
                graph.mode === "entity"
                  ? t("memory.graph.mode.entity")
                  : t("memory.graph.mode.tag"),
              memories: String(graph.stats.memories),
              dropped: String(graph.stats.droppedNodes),
            })}
          </div>
        ) : null}
      </div>
    </div>
  );
}


