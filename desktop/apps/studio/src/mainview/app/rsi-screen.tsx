/**
 * 源码自进化（RSI）控制台。
 *
 * 与 CLI `yanzhiti rsi` 共用同一套 RPC：探测本地模型、跑循环、后台开关、
 * 回滚、验证基线、L3 架构搜索、查看采纳/拒绝记录。
 * 只做展示与触发，所有安全判断（沙箱 / 红线 / 12 门 / 回滚）都在主进程。
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArchiveRestoreIcon,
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
import { RsiFoundryStatusPanel } from "./rsi-foundry-status-panel";

function Stat({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return (
    <div className="rounded-lg border bg-card px-3 py-2.5">
      <p className="text-[10px] text-muted-foreground">{label}</p>
      <p className={cn("mt-0.5 text-lg font-semibold tabular-nums", tone)}>{value}</p>
    </div>
  );
}

export function RsiScreen() {
  const t = useT();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState("");
  const [rounds, setRounds] = useState("1");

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
  const busy =
    probe.isPending ||
    cycle.isPending ||
    start.isPending ||
    stop.isPending ||
    rollback.isPending ||
    baseline.isPending ||
    architecture.isPending;

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <div className="shrink-0 border-b px-6 py-4">
        <div className="flex items-center gap-2">
          <DnaIcon className="size-5 text-primary" />
          <h1 className="text-lg font-semibold">{t("rsi.title")}</h1>
          {s?.running ? (
            <Badge variant="default" className="ml-1">
              {t("rsi.start")}
            </Badge>
          ) : null}
        </div>
        <p className="mt-1 text-xs text-muted-foreground">{t("rsi.desc")}</p>
      </div>

      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 py-4">
        <RsiFoundryStatusPanel />
        {notice ? (
          <div className="rounded-md border bg-muted/40 px-3 py-2 text-xs">{notice}</div>
        ) : null}
        {!s?.model.available ? (
          <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
            {t("rsi.noModel")}
          </div>
        ) : null}

        <div className="grid grid-cols-2 gap-2 md:grid-cols-3 lg:grid-cols-6">
          <Stat label={t("rsi.round")} value={s?.round ?? 0} />
          <Stat label={t("rsi.phase")} value={s?.phase ?? "—"} />
          <Stat label={t("rsi.adopted")} value={s?.adopted ?? 0} tone="text-emerald-600" />
          <Stat label={t("rsi.rejected")} value={s?.rejected ?? 0} tone="text-destructive" />
          <Stat label={t("rsi.rollbackCount")} value={s?.rollbackCount ?? 0} />
          <Stat label={t("rsi.skillsExtracted")} value={s?.skillsExtracted ?? 0} />
        </div>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-sm">
              <RadarIcon className="size-4 text-primary" />
              {t("rsi.model")}
            </CardTitle>
            <CardDescription className="text-[11px]">{t("rsi.hint")}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={s?.model.available ? "default" : "secondary"}>
                {s?.model.model || "—"}
              </Badge>
              <span className="text-muted-foreground">{s?.model.source || "—"}</span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {(s?.sandboxRoots ?? []).map((root) => (
                <Badge key={root} variant="outline" className="font-mono text-[10px]">
                  {root}
                </Badge>
              ))}
            </div>
            <p className="text-[11px] text-muted-foreground">{t("rsi.safety")}</p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">{t("rsi.title")}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-wrap items-end gap-3">
              <div className="w-24 space-y-1">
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
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => baseline.mutate()}>
                <GaugeIcon className="size-4" /> {t("rsi.baseline")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => architecture.mutate()}>
                <WorkflowIcon className="size-4" /> {t("rsi.architecture")}
              </Button>
              <Button size="sm" variant="destructive" disabled={busy} onClick={() => rollback.mutate()}>
                <RotateCcwIcon className="size-4" /> {t("rsi.rollback")}
              </Button>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-sm">
              <ArchiveRestoreIcon className="size-4 text-primary" />
              {t("rsi.history")}
            </CardTitle>
          </CardHeader>
          <CardContent>
            {entries.length === 0 ? (
              <p className="py-3 text-center text-xs text-muted-foreground">{t("rsi.emptyArchive")}</p>
            ) : (
              <div className="space-y-1.5">
                {entries.map((entry) => (
                  <div
                    key={entry.id}
                    className="flex items-center justify-between gap-3 rounded-md border px-2.5 py-1.5 text-[11px]"
                  >
                    <span className="font-mono text-muted-foreground">#{entry.round}</span>
                    <span className="min-w-0 flex-1 truncate font-mono">{entry.file}</span>
                    <Badge variant={entry.adopted ? "default" : "secondary"}>
                      {entry.adopted ? t("rsi.adopted") : t("rsi.rejected")}
                    </Badge>
                    <span className="w-10 text-right tabular-nums">{entry.score.toFixed(2)}</span>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
