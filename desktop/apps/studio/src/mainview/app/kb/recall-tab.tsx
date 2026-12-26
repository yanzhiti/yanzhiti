import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import {
  ChevronRightIcon,
  FlaskConicalIcon,
  GaugeIcon,
  Loader2Icon,
  SearchIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Badge } from "@ui/badge";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { useT } from "@stores/ui-lang";
import type { KbView } from "@/bun/knowledge";
import type { KbEvalResult, KbHit, KbStageScore } from "@/shared/knowledge";

function MethodBadge({ method }: { method: KbHit["method"] }) {
  const t = useT();
  return (
    <Badge variant="secondary" className="h-5 px-1.5 text-[10px] text-muted-foreground">
      {t(`kb.recall.method.${method}`)}
    </Badge>
  );
}

function RerankBadge() {
  const t = useT();
  return (
    <Badge variant="secondary" className="h-5 px-1.5 text-[10px] text-muted-foreground">
      {t("kb.recall.reranked")}
    </Badge>
  );
}

/** 单条命中的分阶段分数条（bm25 / vector / rrf / rerank / graph 原始分对比）。 */
function StageRows({ stages }: { stages: KbStageScore[] }) {
  const t = useT();
  const max = Math.max(...stages.map((s) => s.score), 0.0001);
  return (
    <div className="mt-1.5 flex flex-col gap-1 border-t pt-1.5">
      {stages.map((s) => (
        <div key={s.stage} className="flex items-center gap-2">
          <span className="w-12 shrink-0 font-mono text-[10px] text-muted-foreground">
            {t(`kb.recall.stage.${s.stage}`)}
          </span>
          <span className="h-1 flex-1 overflow-hidden rounded-full bg-muted">
            <span
              className="block h-full rounded-full bg-primary/70"
              style={{ width: `${Math.max(4, Math.round((s.score / max) * 100))}%` }}
            />
          </span>
          <span className="w-14 shrink-0 text-right font-mono text-[10px] text-muted-foreground tabular-nums">
            {s.score.toFixed(3)}
          </span>
        </div>
      ))}
    </div>
  );
}

/** 评估汇总卡：avgHitRate / avgBestRank / 逐条用例结果。 */
function EvalCard({ result }: { result: KbEvalResult }) {
  const t = useT();
  return (
    <div className="mb-3 rounded-lg border bg-card px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span className="text-xs font-medium">{t("kb.eval.title")}</span>
        <span className="font-mono text-[11px] text-muted-foreground">
          {t("kb.eval.avgHitRate")}: {(result.avgHitRate * 100).toFixed(1)}%
        </span>
        <span className="font-mono text-[11px] text-muted-foreground">
          {t("kb.eval.avgBestRank")}: {result.avgBestRank.toFixed(1)}
        </span>
        <span className="font-mono text-[11px] text-muted-foreground">
          {t("kb.eval.total")}: {result.total}
        </span>
        <span className="font-mono text-[11px] text-muted-foreground">
          {t("kb.eval.elapsed")}: {result.elapsedMs}ms
        </span>
      </div>
      {result.cases.length > 0 && (
        <div className="mt-2 flex flex-col gap-1">
          {result.cases.map((c, i) => (
            <div key={i} className="flex min-w-0 items-center gap-2 text-[11px]">
              <span className="font-mono text-muted-foreground">#{i + 1}</span>
              <span className="min-w-0 flex-1 truncate">{c.query}</span>
              <span className="shrink-0 font-mono text-muted-foreground tabular-nums">
                {(c.hitRate * 100).toFixed(0)}%
              </span>
              <span className="shrink-0 font-mono text-muted-foreground tabular-nums">
                {c.bestRank != null ? `#${c.bestRank}` : t("kb.eval.miss")}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function KbRecallTab({ kb }: { kb: KbView }) {
  const t = useT();
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<KbHit[] | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [evalResult, setEvalResult] = useState<KbEvalResult | null>(null);

  const runMutation = useMutation({
    mutationFn: () => rpcClient.kbRecall({ kbIds: [kb.id], query }),
    onSuccess: (data) => {
      setHits(data.hits);
      setNotes(data.notes ?? []);
      setExpanded(new Set());
    },
  });

  const evalMutation = useMutation({
    mutationFn: () => rpcClient.kbEval({ kbId: kb.id }),
    onSuccess: (data) => setEvalResult(data.result),
  });

  const run = () => {
    if (!query.trim() || runMutation.isPending) return;
    runMutation.mutate();
  };

  const toggleExpand = (i: number) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* 查询条 */}
      <div className="shrink-0 px-6 py-3">
        <div className="relative">
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                run();
              }
            }}
            placeholder={t("kb.recall.placeholder")}
            className="h-9 pr-24 pl-9 text-sm"
          />
          <SearchIcon className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground/60" />
          <Button
            size="sm"
            className="absolute top-1/2 right-1.5 h-7 -translate-y-1/2 gap-1 px-2.5 text-xs"
            onClick={run}
            disabled={!query.trim() || runMutation.isPending}
          >
            {runMutation.isPending ? (
              <Loader2Icon className="size-3.5 animate-spin" />
            ) : (
              <FlaskConicalIcon className="size-3.5" />
            )}
            {t("kb.recall.run")}
          </Button>
        </div>
        {/* 评估入口：跑评估集，看量化指标（调参不再凭体感） */}
        <div className="mt-2 flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            className="h-7 gap-1 px-2.5 text-xs"
            onClick={() => evalMutation.mutate()}
            disabled={evalMutation.isPending}
          >
            {evalMutation.isPending ? (
              <Loader2Icon className="size-3.5 animate-spin" />
            ) : (
              <GaugeIcon className="size-3.5" />
            )}
            {t("kb.eval.run")}
          </Button>
          {evalMutation.isError && (
            <span className="text-[11px] text-destructive">
              {evalMutation.error instanceof Error
                ? evalMutation.error.message
                : String(evalMutation.error)}
            </span>
          )}
        </div>
      </div>

      {/* 结果 */}
      <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-6">
        {evalResult && <EvalCard result={evalResult} />}

        {notes.length > 0 && (
          <div className="mb-3 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[11px] leading-4 text-amber-700 dark:text-amber-400">
            {notes.map((n, i) => (
              <p key={i}>{n}</p>
            ))}
          </div>
        )}

        {hits == null ? (
          <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
            <div className="flex size-11 items-center justify-center rounded-xl bg-muted text-muted-foreground">
              <FlaskConicalIcon className="size-5" />
            </div>
            <p className="text-sm font-medium">{t("kb.recall.emptyTitle")}</p>
            <p className="max-w-md text-xs leading-5 text-muted-foreground">
              {t("kb.recall.emptyHint")}
            </p>
          </div>
        ) : hits.length === 0 ? (
          <div className="py-16 text-center text-xs text-muted-foreground">
            {t("kb.recall.noResults")}
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            {hits.map((h, i) => {
              const hasStages = !!h.stages && h.stages.length > 0;
              const isOpen = expanded.has(i);
              return (
                <div key={`${h.chunkId}-${i}`} className="rounded-lg border bg-card px-3 py-2.5">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    {hasStages && (
                      <button
                        type="button"
                        onClick={() => toggleExpand(i)}
                        className="shrink-0 rounded p-0.5 text-muted-foreground hover:text-foreground"
                        aria-label="stages"
                      >
                        <ChevronRightIcon
                          className={`size-3.5 transition-transform ${isOpen ? "rotate-90" : ""}`}
                        />
                      </button>
                    )}
                    <span className="font-mono text-[10px] text-muted-foreground">#{i + 1}</span>
                    <span className="truncate text-xs font-medium">{h.docName}</span>
                    <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
                      {t("kb.recall.chunkSeq", { seq: String(h.seq) })}
                    </span>
                    <MethodBadge method={h.method} />
                    {h.reranked && <RerankBadge />}
                    <span className="ml-auto flex shrink-0 items-center gap-1.5">
                      <span className="h-1 w-16 overflow-hidden rounded-full bg-muted">
                        <span
                          className="block h-full rounded-full bg-primary"
                          style={{ width: `${Math.max(4, Math.round(h.score * 100))}%` }}
                        />
                      </span>
                      <span className="w-9 text-right font-mono text-[10px] text-muted-foreground tabular-nums">
                        {h.score.toFixed(2)}
                      </span>
                    </span>
                  </div>
                  <p className="mt-1.5 line-clamp-4 text-xs leading-5 whitespace-pre-wrap text-muted-foreground">
                    {h.content}
                  </p>
                  {hasStages && isOpen && <StageRows stages={h.stages!} />}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
