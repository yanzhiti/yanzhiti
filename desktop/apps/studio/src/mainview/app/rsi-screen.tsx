/**
 * 自进化（RSI）控制台 —— 仪器级工作台布局。
 * 复用既有 RPC：探测本地模型 / 跑循环 / 后台开关 / 回滚 / 基线 / 架构搜索 / 记录。
 * 所有安全判断仍在主进程；此处只展示与触发。
 */
import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ActivityIcon,
  ArchiveRestoreIcon,
  CheckIcon,
  DnaIcon,
  GaugeIcon,
  NetworkIcon,
  PlayIcon,
  RadarIcon,
  RotateCcwIcon,
  SquareIcon,
  WorkflowIcon,
} from "lucide-react";

import { Badge } from "@ui/badge";
import { Button } from "@ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@ui/card";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import { Spinner } from "@ui/spinner";
import { rpcClient } from "@lib/rpc";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import { explainRsiDecision, sanitizeRsiText } from "./rsi-gate-explanation";
import { RsiFoundryStatusPanel } from "./rsi-foundry-status-panel";

type StageKey = "observe" | "reflect" | "propose" | "validate" | "adopt" | "rollback";

const STAGES: { key: StageKey; icon: ReactNode }[] = [
  { key: "observe", icon: <RadarIcon className="size-3.5" /> },
  { key: "reflect", icon: <ActivityIcon className="size-3.5" /> },
  { key: "propose", icon: <DnaIcon className="size-3.5" /> },
  { key: "validate", icon: <GaugeIcon className="size-3.5" /> },
  { key: "adopt", icon: <CheckIcon className="size-3.5" /> },
  { key: "rollback", icon: <RotateCcwIcon className="size-3.5" /> },
];

function phaseToStage(phase?: string): StageKey | null {
  const p = (phase ?? "").toLowerCase();
  if (p.includes("observe") || p.includes("idle") || p.includes("sleep")) return "observe";
  if (p.includes("reflect") || p.includes("plan")) return "reflect";
  if (p.includes("propos") || p.includes("generat")) return "propose";
  if (p.includes("validat") || p.includes("verif") || p.includes("test")) return "validate";
  if (p.includes("adopt") || p.includes("land")) return "adopt";
  if (p.includes("rollback") || p.includes("reject") || p.includes("fail")) return "rollback";
  return null;
}

function Stat({
  label,
  value,
  icon,
  tone,
  hint,
}: {
  label: string;
  value: string | number;
  icon: ReactNode;
  tone?: string;
  hint?: string;
}) {
  return (
    <div className="group relative overflow-hidden rounded-xl border bg-card p-3.5 transition-colors hover:border-primary/30">
      <div className="flex items-center justify-between gap-2">
        <p className="text-[11px] font-medium text-muted-foreground">{label}</p>
        <span className={cn("rounded-md bg-muted/70 p-1.5 text-muted-foreground", tone)}>
          {icon}
        </span>
      </div>
      <p className={cn("mt-2 text-2xl leading-none font-semibold tracking-tight tabular-nums", tone)}>
        {value}
      </p>
      {hint ? <p className="mt-1.5 truncate text-[10px] text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

export function RsiScreen() {
  const t = useT();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState("");
  const [rounds, setRounds] = useState("1");
  const [selectedEntryId, setSelectedEntryId] = useState<string | null>(null);

  const status = useQuery({
    queryKey: ["rsi-status"],
    queryFn: () => rpcClient.rsiStatus(undefined),
    refetchInterval: 5000,
  });
  const archive = useQuery({
    queryKey: ["rsi-archive"],
    queryFn: () => rpcClient.rsiArchive({ limit: 20 }),
    refetchInterval: 10_000,
  });

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["rsi-status"] });
    void queryClient.invalidateQueries({ queryKey: ["rsi-archive"] });
  };

  const probe = useMutation({
    mutationFn: () => rpcClient.rsiProbe(undefined),
    onSuccess: (data) => {
      setNotice(data.ok ? t("rsi.probeDone", { model: data.model }) : data.reason);
      refresh();
    },
  });
  const cycle = useMutation({
    mutationFn: () => rpcClient.rsiCycle({ rounds: Number(rounds) || 1 }),
    onSuccess: (data) => {
      setNotice(
        data.ok || data.results.length > 0
          ? t("rsi.cycleDone", { rounds: String(data.results.length) })
          : data.reason,
      );
      refresh();
    },
  });
  const start = useMutation({
    mutationFn: () => rpcClient.rsiStart({}),
    onSuccess: refresh,
  });
  const stop = useMutation({
    mutationFn: () => rpcClient.rsiStop(undefined),
    onSuccess: refresh,
  });
  const rollback = useMutation({
    mutationFn: () => rpcClient.rsiRollback(undefined),
    onSuccess: (data) => {
      setNotice(data.ok ? t("rsi.rollbackDone") : data.reason);
      refresh();
    },
  });
  const baseline = useMutation({
    mutationFn: () => rpcClient.rsiBaseline(undefined),
    onSuccess: (data) => setNotice(t("rsi.baselineDone", { count: String(data.failures) })),
  });
  const architecture = useMutation({
    mutationFn: () => rpcClient.rsiArchitecture(undefined),
    onSuccess: (data) =>
      setNotice(t("rsi.archDone", { modules: String(data.modules), score: data.score.toFixed(2) })),
  });

  const s = status.data;
  const entries = archive.data?.entries ?? [];
  const focusedEntry = entries.find((e) => e.id === selectedEntryId) ?? entries[0] ?? null;
  const explanation = explainRsiDecision(focusedEntry);
  const busy =
    probe.isPending ||
    cycle.isPending ||
    start.isPending ||
    stop.isPending ||
    rollback.isPending ||
    baseline.isPending ||
    architecture.isPending;

  const adopted = s?.adopted ?? 0;
  const rejected = s?.rejected ?? 0;
  const total = adopted + rejected;
  const adoptionRate = total > 0 ? Math.round((adopted / total) * 100) : 0;
  const currentStage = phaseToStage(s?.phase);
  const modelReady = Boolean(s?.model.available);

  return (
    <div className="page-enter flex h-full min-h-0 flex-col overflow-hidden">
      <header className="shrink-0 border-b bg-card/30 px-6 py-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="flex size-10 shrink-0 items-center justify-center rounded-xl border border-[var(--ws-rsi-accent)]/40 bg-primary/10 text-primary">
              <DnaIcon className="size-5" />
            </span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-lg leading-tight font-semibold tracking-tight">
                  {t("rsi.title")}
                </h1>
                <Badge variant={s?.running ? "default" : "secondary"}>
                  {s?.running ? t("rsi.live") : t("rsi.ready")}
                </Badge>
                <Badge variant={modelReady ? "outline" : "secondary"}>
                  {modelReady ? t("rsi.ready") : t("rsi.idle")}
                </Badge>
              </div>
              <p className="mt-1 max-w-2xl text-xs leading-relaxed text-muted-foreground">
                {t("rsi.desc")}
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" disabled={busy} onClick={() => probe.mutate()}>
              <NetworkIcon className="size-4" /> {t("rsi.probe")}
            </Button>
            <Button size="sm" disabled={busy} onClick={() => cycle.mutate()}>
              {cycle.isPending ? <Spinner className="size-4" /> : <PlayIcon className="size-4" />}
              {t("rsi.cycle")}
            </Button>
            {s?.running ? (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => stop.mutate()}>
                <SquareIcon className="size-4" /> {t("rsi.stop")}
              </Button>
            ) : (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => start.mutate()}>
                <PlayIcon className="size-4" /> {t("rsi.start")}
              </Button>
            )}
          </div>
        </div>

        {notice ? (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-primary/25 bg-primary/5 px-3 py-2 text-xs">
            <ActivityIcon className="size-3.5 shrink-0 text-primary" />
            <span>{notice}</span>
          </div>
        ) : null}
        {!modelReady ? (
          <div className="mt-3 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
            {t("rsi.noModel")}
          </div>
        ) : null}
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[1500px] space-y-4 px-6 py-5">
          {/* Evolution pipeline */}
          <section className="rounded-xl border bg-card p-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-xs font-semibold tracking-tight">
                <WorkflowIcon className="size-4 text-primary" />
                {t("rsi.flow")}
              </h2>
              <span className="font-mono text-[11px] text-muted-foreground">
                {t("rsi.phase")}: {s?.phase ?? "—"}
              </span>
            </div>
            <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
              {STAGES.map((stage, index) => {
                const active = currentStage === stage.key;
                return (
                  <div
                    key={stage.key}
                    className={cn(
                      "relative flex items-center gap-2 rounded-lg border px-3 py-2.5 text-xs transition-colors",
                      active
                        ? "border-primary/50 bg-primary/10 text-primary"
                        : "bg-muted/25 text-muted-foreground",
                    )}
                  >
                    <span
                      className={cn(
                        "flex size-7 shrink-0 items-center justify-center rounded-md border",
                        active ? "border-primary/40 bg-primary/10" : "bg-background/60",
                      )}
                    >
                      {stage.icon}
                    </span>
                    <span className="min-w-0">
                      <span className="block text-[10px] text-muted-foreground">
                        {String(index + 1).padStart(2, "0")}
                      </span>
                      <span className="block truncate font-medium">
                        {t(`rsi.stage.${stage.key}`)}
                      </span>
                    </span>
                  </div>
                );
              })}
            </div>
          </section>

          {/* KPI strip */}
          <section className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <Stat
              label={t("rsi.round")}
              value={s?.round ?? 0}
              icon={<ActivityIcon className="size-3.5" />}
              hint={s?.phase ?? "—"}
            />
            <Stat
              label={t("rsi.phase")}
              value={s?.phase ?? "—"}
              icon={<WorkflowIcon className="size-3.5" />}
            />
            <Stat
              label={t("rsi.adopted")}
              value={adopted}
              tone="text-success-intense dark:text-success-strong"
              icon={<CheckIcon className="size-3.5" />}
            />
            <Stat
              label={t("rsi.rejected")}
              value={rejected}
              tone="text-destructive"
              icon={<RotateCcwIcon className="size-3.5" />}
            />
            <Stat
              label={t("rsi.adoptionRate")}
              value={`${adoptionRate}%`}
              icon={<GaugeIcon className="size-3.5" />}
              hint={`${adopted} / ${total}`}
            />
            <Stat
              label={t("rsi.skillsExtracted")}
              value={s?.skillsExtracted ?? 0}
              icon={<DnaIcon className="size-3.5" />}
              hint={`${t("rsi.rollbackCount")}: ${s?.rollbackCount ?? 0}`}
            />
          </section>

          <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.35fr)_minmax(320px,0.9fr)]">
            <div className="space-y-4">
              {/* Control center */}
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="flex items-center gap-2 text-sm">
                    <PlayIcon className="size-4 text-primary" />
                    {t("rsi.control")}
                  </CardTitle>
                  <CardDescription className="text-[11px]">{t("rsi.hint")}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="flex flex-wrap items-end gap-3">
                    <div className="w-24 space-y-1.5">
                      <Label className="text-[11px]">{t("rsi.round")}</Label>
                      <Input
                        type="number"
                        min={1}
                        max={20}
                        value={rounds}
                        onChange={(e) => setRounds(e.target.value)}
                      />
                    </div>
                    <Button size="sm" disabled={busy} onClick={() => probe.mutate()}>
                      <NetworkIcon className="size-4" /> {t("rsi.probe")}
                    </Button>
                    <Button size="sm" disabled={busy} onClick={() => cycle.mutate()}>
                      {cycle.isPending ? (
                        <Spinner className="size-4" />
                      ) : (
                        <PlayIcon className="size-4" />
                      )}
                      {t("rsi.cycle")}
                    </Button>
                    {s?.running ? (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={() => stop.mutate()}
                      >
                        <SquareIcon className="size-4" /> {t("rsi.stop")}
                      </Button>
                    ) : (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={() => start.mutate()}
                      >
                        <PlayIcon className="size-4" /> {t("rsi.start")}
                      </Button>
                    )}
                  </div>
                  <div className="grid grid-cols-1 gap-2 border-t pt-3 sm:grid-cols-3">
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={busy}
                      onClick={() => baseline.mutate()}
                    >
                      <GaugeIcon className="size-4" /> {t("rsi.baseline")}
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={busy}
                      onClick={() => architecture.mutate()}
                    >
                      <WorkflowIcon className="size-4" /> {t("rsi.architecture")}
                    </Button>
                    <Button
                      size="sm"
                      variant="destructive"
                      disabled={busy}
                      onClick={() => rollback.mutate()}
                    >
                      <RotateCcwIcon className="size-4" /> {t("rsi.rollback")}
                    </Button>
                  </div>
                </CardContent>
              </Card>

              {/* Model + safety */}
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="flex items-center gap-2 text-sm">
                      <RadarIcon className="size-4 text-primary" />
                      {t("rsi.model")}
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-3 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant={modelReady ? "default" : "secondary"}>
                        {s?.model.model || "—"}
                      </Badge>
                      <span className="text-muted-foreground">{s?.model.source || "—"}</span>
                    </div>
                    <p className="text-[11px] leading-relaxed text-muted-foreground">
                      {t("rsi.hint")}
                    </p>
                  </CardContent>
                </Card>
                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="flex items-center gap-2 text-sm">
                      <ArchiveRestoreIcon className="size-4 text-primary" />
                      {t("rsi.safetyTitle")}
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-3 text-xs">
                    <p className="text-[11px] leading-relaxed text-muted-foreground">
                      {t("rsi.safety")}
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      {(s?.sandboxRoots ?? []).map((root) => (
                        <Badge key={root} variant="outline" className="font-mono text-[10px]">
                          {root}
                        </Badge>
                      ))}
                    </div>
                  </CardContent>
                </Card>
              </div>
            </div>

            <div className="space-y-4">
              <RsiFoundryStatusPanel />
              <Card data-testid="rsi-gate-explanation">
                <CardHeader className="pb-2">
                  <CardTitle className="flex items-center gap-2 text-sm">
                    <GaugeIcon className="size-4 text-primary" />
                    {t("rsi.gateExplainTitle")}
                  </CardTitle>
                  <CardDescription className="text-[11px]">{t("rsi.gateExplainDesc")}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-2.5 text-[11px]">
                  {focusedEntry ? (
                    <>
                      <div className="flex items-center gap-2">
                        <Badge variant={focusedEntry.adopted ? "default" : "secondary"}>
                          {focusedEntry.adopted ? t("rsi.adopted") : t("rsi.rejected")}
                        </Badge>
                        <span className="min-w-0 truncate font-mono text-muted-foreground">
                          #{focusedEntry.round} {sanitizeRsiText(focusedEntry.file, 60)}
                        </span>
                      </div>
                      <p className="rounded-lg bg-muted/40 px-2.5 py-2 leading-relaxed">
                        {explanation.reason}
                      </p>
                      {explanation.healthSources.length > 0 ? (
                        <div>
                          <p className="mb-1 font-medium text-muted-foreground">
                            {t("rsi.gateExplainSources")}
                          </p>
                          <ul className="space-y-0.5 font-mono text-[10px] text-muted-foreground">
                            {explanation.healthSources.map((source, i) => (
                              <li key={i}>· {source}</li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                      {explanation.gates.length > 0 ? (
                        <div>
                          <p className="mb-1 font-medium text-muted-foreground">
                            {t("rsi.gateExplainGates")}
                          </p>
                          <ul className="space-y-0.5 text-[10px] text-muted-foreground">
                            {explanation.gates.map((gate, i) => (
                              <li key={i} className="flex items-center gap-1.5">
                                <span className={gate.ok ? "text-primary" : "text-destructive"}>
                                  {gate.ok ? "✓" : "✗"}
                                </span>
                                <span className="font-mono">{gate.name}</span>
                                {gate.reason ? (
                                  <span className="min-w-0 truncate">— {gate.reason}</span>
                                ) : null}
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                    </>
                  ) : (
                    <p className="py-3 text-center text-muted-foreground">
                      {t("rsi.gateExplainEmpty")}
                    </p>
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="flex items-center gap-2 text-sm">
                    <ArchiveRestoreIcon className="size-4 text-primary" />
                    {t("rsi.activity")}
                  </CardTitle>
                  <CardDescription className="text-[11px]">{t("rsi.history")}</CardDescription>
                </CardHeader>
                <CardContent>
                  {entries.length === 0 ? (
                    <div className="flex flex-col items-center gap-2 py-6 text-center text-xs text-muted-foreground">
                      <ArchiveRestoreIcon className="size-5 opacity-50" />
                      {t("rsi.emptyArchive")}
                    </div>
                  ) : (
                    <div className="space-y-2">
                      {entries.map((entry) => (
                        <div
                          key={entry.id}
                          role="button"
                          tabIndex={0}
                          onClick={() => setSelectedEntryId(entry.id)}
                          onKeyDown={(e) => e.key === "Enter" && setSelectedEntryId(entry.id)}
                          className={cn(
                            "cursor-pointer rounded-lg border bg-muted/20 px-2.5 py-2 text-[11px] transition-colors hover:bg-muted/40",
                            focusedEntry?.id === entry.id && "border-primary/40 bg-primary/5",
                          )}
                        >
                          <div className="flex items-center gap-2">
                            <span
                              className={cn(
                                "size-1.5 shrink-0 rounded-full",
                                entry.adopted ? "bg-primary" : "bg-destructive",
                              )}
                            />
                            <span className="font-mono text-muted-foreground">
                              #{entry.round}
                            </span>
                            <span className="min-w-0 flex-1 truncate font-mono">
                              {entry.file}
                            </span>
                            <Badge variant={entry.adopted ? "default" : "secondary"}>
                              {entry.adopted ? t("rsi.adopted") : t("rsi.rejected")}
                            </Badge>
                          </div>
                          <div className="mt-2 flex items-center gap-2">
                            <div className="h-1 flex-1 overflow-hidden rounded-full bg-muted">
                              <div
                                className={cn(
                                  "h-full rounded-full",
                                  entry.adopted ? "bg-primary" : "bg-destructive/70",
                                )}
                                style={{
                                  width: `${Math.max(6, Math.min(100, Math.round(entry.score * 100)))}%`,
                                }}
                              />
                            </div>
                            <span className="w-8 text-right font-mono tabular-nums">
                              {entry.score.toFixed(2)}
                            </span>
                          </div>
                          <p className="mt-1.5 truncate text-[10px] text-muted-foreground">
                            {sanitizeRsiText(entry.machineReason || entry.reason, 100)}
                          </p>
                        </div>
                      ))}
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
