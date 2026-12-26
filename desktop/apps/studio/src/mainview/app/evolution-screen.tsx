import { useEffect, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  DnaIcon,
  FlaskConicalIcon,
  HeartPulseIcon,
  LightbulbIcon,
  PlayIcon,
  ScrollTextIcon,
  SparklesIcon,
} from "lucide-react";

import { Badge } from "@ui/badge";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import { Spinner } from "@ui/spinner";
import { Switch } from "@ui/switch";
import { rpcClient } from "@lib/rpc";
import { AppAsideResizer } from "@components/sidebar-resizer";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";

function fmtTime(ms: number | null): string {
  if (!ms) return "—";
  const d = new Date(ms);
  const now = new Date();
  const md = `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return d.getFullYear() === now.getFullYear() ? `${md} ${hm}` : `${d.getFullYear()}-${md} ${hm}`;
}

/** 0–1 分值 → 颜色档（红 / 黄 / 绿）。 */
function scoreTone(v: number): string {
  if (v >= 0.7) return "text-success-intense dark:text-success-strong";
  if (v >= 0.4) return "text-amber-600 dark:text-amber-400";
  return "text-destructive";
}

/** 进化 phase 枚举 → 用户可读文案（i18n 里有 evo.phase.<phase> 的映射）。 */
function phaseLabel(t: (key: string) => string, phase: string | null | undefined): string {
  if (!phase) return "—";
  const key = `evo.phase.${phase}`;
  const translated = t(key);
  return translated !== key ? translated : phase;
}

function barTone(v: number): string {
  if (v >= 0.7) return "bg-success-emphasis";
  if (v >= 0.4) return "bg-amber-500";
  return "bg-destructive";
}

/** 能力评分进度条。 */
function ScoreBar({ label, value }: { label: string; value: number }) {
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100);
  return (
    <div>
      <div className="mb-1 flex items-center justify-between text-[11px]">
        <span className="text-muted-foreground">{label}</span>
        <span className={cn("font-medium tabular-nums", scoreTone(value))}>{pct}%</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-muted">
        <div
          className={cn("h-full rounded-full transition-all", barTone(value))}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

/** 六模块卡片容器。 */
function ModuleCard({
  icon,
  title,
  hint,
  children,
}: {
  icon: ReactNode;
  title: string;
  hint: string;
  children: ReactNode;
}) {
  return (
    <div className="rounded-lg border bg-card p-3.5">
      <div className="mb-2 flex items-center gap-2">
        <span className="text-primary">{icon}</span>
        <span className="text-xs font-semibold">{title}</span>
      </div>
      <p className="mb-2.5 text-[11px] leading-relaxed text-muted-foreground">{hint}</p>
      {children}
    </div>
  );
}

/** 汇总数字卡。 */
function StatCard({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="rounded-lg border bg-card px-3.5 py-3">
      <p className="text-[10px] text-muted-foreground">{label}</p>
      <p className={cn("mt-0.5 text-lg font-bold tabular-nums", tone)}>{value}</p>
    </div>
  );
}

/**
 * 自进化中心：主界面独立页。
 *
 * 左侧控制面板（模式 / 闲置阈值 / 巡检间隔 / 手动触发一轮），
 * 右侧仪表盘（能力评分 / 健康状态 / 六模块统计 / 最近轮次 / 策略）。
 * 数据来自 getAgentEvolution（5s 轮询）+ getEvolutionDashboard（10s 轮询）。
 */
export function EvolutionScreen() {
  const t = useT();
  const queryClient = useQueryClient();

  // 运行状态：5 秒轮询兜底（主进程每轮跑完还会主动推 agentEvolutionChanged）。
  const evoQuery = useQuery({
    queryKey: ["agent-evolution"],
    queryFn: () => rpcClient.getAgentEvolution(undefined),
    refetchInterval: 5000,
  });
  // 仪表盘：聚合能力评分 / 策略 / 宪章 / 健康 / 下一代六模块统计。
  const dashQuery = useQuery({
    queryKey: ["agent-evolution-dashboard"],
    queryFn: () => rpcClient.getEvolutionDashboard({}),
    refetchInterval: 10000,
  });
  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const evolveCloudConfigured =
    (settingsQuery.data?.settings?.AGENT_EVOLVE_PROVIDER_ID ?? "").trim() !== "" &&
    (settingsQuery.data?.settings?.AGENT_EVOLVE_PROVIDER_MODEL ?? "").trim() !== "";

  const evo = evoQuery.data;
  const dash = dashQuery.data;
  const mode = evo?.mode ?? "off";

  // 闲置阈值 / 巡检间隔：本地草稿 + 失焦提交（与设置页同一套路，避免每次按键都写库）。
  const [idleMsDraft, setIdleMsDraft] = useState("");
  const [intervalMsDraft, setIntervalMsDraft] = useState("");
  useEffect(() => {
    setIdleMsDraft(String(evo?.idleMs ?? ""));
  }, [evo?.idleMs]);
  useEffect(() => {
    setIntervalMsDraft(String(evo?.intervalMs ?? ""));
  }, [evo?.intervalMs]);

  const invalidateEvo = () => {
    queryClient.invalidateQueries({ queryKey: ["agent-evolution"] });
    queryClient.invalidateQueries({ queryKey: ["agent-evolution-dashboard"] });
    queryClient.invalidateQueries({ queryKey: ["settings"] });
  };

  const setEvolve = useMutation({
    mutationFn: (values: Record<string, string>) => rpcClient.updateSettings({ settings: values }),
    onSuccess: invalidateEvo,
  });

  const commitTiming = () => {
    const values: Record<string, string> = {};
    const idle = Number(idleMsDraft);
    const interval = Number(intervalMsDraft);
    if (Number.isFinite(idle) && idle >= 0 && String(evo?.idleMs ?? "") !== idleMsDraft) {
      values.AGENT_EVOLVE_IDLE_MS = String(idle);
    }
    if (
      Number.isFinite(interval) &&
      interval >= 0 &&
      String(evo?.intervalMs ?? "") !== intervalMsDraft
    ) {
      values.AGENT_EVOLVE_INTERVAL_MS = String(interval);
    }
    if (Object.keys(values).length > 0) setEvolve.mutate(values);
  };

  // 手动触发一轮进化循环。
  const trigger = useMutation({
    mutationFn: () => rpcClient.triggerEvolutionCycle({}),
    onSuccess: invalidateEvo,
  });

  // 防御性取值：后端字段缺省 / 类型不对时不能整页崩。
  const state = evo?.state;
  const rawRecent = evo?.recent;
  const recentRuns = Array.isArray(rawRecent) ? rawRecent : [];
  const comp = dash?.competence;
  const health = dash?.health;
  const ng = dash?.nextGen;
  const strategies = dash?.strategies;
  const rawRecentStrategies = strategies?.recent;
  const recentStrategies = Array.isArray(rawRecentStrategies) ? rawRecentStrategies : [];

  const running = !!state?.running;
  const competencePct = comp ? Math.round(comp.overall * 100) : null;
  const healthPct = health ? Math.round(health.score) : null;

  return (
    <div className="flex h-full min-h-0">
      {/* 左：340px 控制面板（与其他工具页同款布局） */}
      <aside className="relative w-[var(--app-aside-w-user,340px)] shrink-0 overflow-y-auto border-r p-4">
        <AppAsideResizer />
        <div className="flex flex-col gap-5">
          <div className="flex items-center gap-2.5">
            <DnaIcon className="size-5 shrink-0 text-primary" />
            <div className="min-w-0">
              <h2 className="text-sm font-semibold">{t("evo.title")}</h2>
              <p className="text-[11px] leading-relaxed text-muted-foreground">{t("evo.desc")}</p>
            </div>
          </div>

          {/* 模式三段切换 */}
          <div>
            <Label className="mb-1.5 block text-xs">{t("settings.agentCaps.evolve.mode")}</Label>
            <div className="flex overflow-hidden rounded-lg border">
              {(["off", "idle", "always"] as const).map((key) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setEvolve.mutate({ AGENT_EVOLVE_MODE: key })}
                  className={cn(
                    "flex-1 px-2 py-1.5 text-xs transition-colors",
                    mode === key
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:bg-muted hover:text-foreground",
                  )}
                >
                  {t(`settings.agentCaps.evolve.mode.${key}`)}
                </button>
              ))}
            </div>
            <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
              {evolveCloudConfigured ? t("evo.cloudModel") : t("evo.localOnly")}
            </p>
          </div>

          {/* 真裁判开关：之前只能改 DB，攒数据期用户需要一键开 Bench-Loop */}
          <div className="flex items-center justify-between gap-3 rounded-lg border px-3 py-2.5">
            <div className="min-w-0">
              <p className="text-xs font-medium">{t("evo.benchToggle")}</p>
              <p className="text-[11px] leading-relaxed text-muted-foreground">
                {t("evo.benchHint")}
              </p>
            </div>
            <Switch
              checked={settingsQuery.data?.settings?.AGENT_EVOLVE_BENCH_ENABLED === "1"}
              onCheckedChange={(checked) =>
                setEvolve.mutate({ AGENT_EVOLVE_BENCH_ENABLED: checked ? "1" : "0" })
              }
              disabled={setEvolve.isPending}
            />
          </div>

          {/* 闲置阈值 + 巡检间隔 */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <Label className="mb-1 block text-xs">{t("settings.agentCaps.evolve.idleMs")}</Label>
              <Input
                className="h-8 text-xs"
                type="number"
                min={0}
                value={idleMsDraft}
                onChange={(e) => setIdleMsDraft(e.target.value)}
                onBlur={commitTiming}
                onKeyDown={(e) => e.key === "Enter" && commitTiming()}
              />
            </div>
            <div>
              <Label className="mb-1 block text-xs">
                {t("settings.agentCaps.evolve.intervalMs")}
              </Label>
              <Input
                className="h-8 text-xs"
                type="number"
                min={0}
                value={intervalMsDraft}
                onChange={(e) => setIntervalMsDraft(e.target.value)}
                onBlur={commitTiming}
                onKeyDown={(e) => e.key === "Enter" && commitTiming()}
              />
            </div>
          </div>

          {/* 手动触发一轮进化 */}
          <div className="flex flex-col gap-2">
            <Button
              size="sm"
              disabled={running || trigger.isPending}
              onClick={() => trigger.mutate()}
            >
              {trigger.isPending || running ? (
                <Spinner className="size-3.5" data-icon="inline-start" />
              ) : (
                <PlayIcon data-icon="inline-start" className="size-3.5" />
              )}
              {trigger.isPending || running ? t("evo.triggering") : t("evo.trigger")}
            </Button>
            {trigger.isSuccess && !trigger.isPending && (
              <div className="space-y-0.5 text-[11px]">
                <p
                  className={cn(
                    trigger.data?.phase?.startsWith("skipped") || trigger.data?.phase === "error"
                      ? "text-amber-600 dark:text-amber-400"
                      : "text-success-intense dark:text-success-strong",
                  )}
                >
                  {phaseLabel(t, trigger.data?.phase)}
                </p>
                {trigger.data?.conclusion && (
                  <p className="line-clamp-3 text-muted-foreground">{trigger.data.conclusion}</p>
                )}
              </div>
            )}
            {trigger.isError && (
              <p className="text-[11px] text-destructive">{String(trigger.error)}</p>
            )}
          </div>

          {/* 当前状态摘要 */}
          <div className="rounded-lg border bg-card px-3 py-2.5 text-xs">
            <div className="flex flex-col gap-1 text-muted-foreground">
              <span>
                {t("settings.agentCaps.evolve.round")}：
                <span className="text-foreground tabular-nums">{state?.round ?? 0}</span>
              </span>
              <span>
                {t("settings.agentCaps.evolve.phase")}：
                <span className="text-foreground">{phaseLabel(t, state?.phase)}</span>
              </span>
              <span>
                {t("settings.agentCaps.evolve.lastRun")}：{fmtTime(state?.lastRunAt ?? null)}
              </span>
              <span
                className={
                  state?.usedModel
                    ? "text-success-intense dark:text-success-strong"
                    : "text-amber-600 dark:text-amber-400"
                }
              >
                {state?.usedModel
                  ? t("settings.agentCaps.evolve.usedModel")
                  : t("settings.agentCaps.evolve.ruleOnly")}
              </span>
            </div>
            {state?.conclusion && (
              <p className="mt-1.5 rounded bg-muted px-2 py-1 text-[11px] leading-relaxed text-muted-foreground">
                {state.conclusion}
              </p>
            )}
          </div>
        </div>
      </aside>

      {/* 右：仪表盘 */}
      <div className="flex min-w-0 flex-1 flex-col gap-5 overflow-y-auto p-5">
        {/* 汇总卡片行 */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <StatCard
            label={t("evo.summary.rounds")}
            value={String(dash?.evolution.totalRounds ?? state?.round ?? 0)}
          />
          <StatCard
            label={t("evo.summary.competence")}
            value={competencePct != null ? `${competencePct}%` : "—"}
            tone={comp ? scoreTone(comp.overall) : undefined}
          />
          <StatCard
            label={t("evo.summary.health")}
            value={healthPct != null ? `${healthPct}%` : "—"}
            tone={health ? scoreTone(health.score / 100) : undefined}
          />
          <StatCard
            label={t("evo.summary.pending")}
            value={String(ng?.meta.pendingProposals ?? 0)}
            tone={
              (ng?.meta.pendingProposals ?? 0) > 0
                ? "text-amber-600 dark:text-amber-400"
                : undefined
            }
          />
          <StatCard
            label={t("evo.summary.verification")}
            value={
              dash?.verification && dash.verification.total > 0
                ? `${Math.round(dash.verification.passRate * 100)}%`
                : "—"
            }
            tone={
              dash?.verification && dash.verification.total > 0
                ? scoreTone(dash.verification.passRate)
                : undefined
            }
          />
        </div>

        {/* 能力评分 */}
        {comp && (
          <div className="rounded-lg border bg-card p-4">
            <h3 className="mb-3 flex items-center gap-1.5 text-sm font-medium">
              <SparklesIcon className="size-4 text-primary" />
              {t("evo.competence.title")}
            </h3>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <ScoreBar label={t("evo.competence.overall")} value={comp.overall} />
              <ScoreBar label={t("evo.competence.toolSuccess")} value={comp.toolSuccess} />
              <ScoreBar
                label={t("evo.competence.userSatisfaction")}
                value={comp.userSatisfaction}
              />
              <ScoreBar label={t("evo.competence.selfHealRate")} value={comp.selfHealRate} />
              <ScoreBar
                label={t("evo.competence.compactionRobustness")}
                value={comp.compactionRobustness}
              />
              <ScoreBar label={t("evo.competence.independence")} value={comp.independence} />
            </div>
            <p className="mt-2.5 text-[11px] text-muted-foreground">
              {t("evo.competence.sampleSize")}：{comp.sampleSize} · {t("evo.competence.trend")}：
              {comp.trend}
            </p>
          </div>
        )}

        {/* 健康状态 */}
        {health && (
          <div className="rounded-lg border bg-card p-4">
            <h3 className="mb-3 flex items-center gap-1.5 text-sm font-medium">
              <HeartPulseIcon className="size-4 text-primary" />
              {t("evo.health.title")}
            </h3>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-1.5 text-xs text-muted-foreground">
              <span>
                {t("evo.health.score")}：
                <span
                  className={cn("ml-1 font-semibold tabular-nums", scoreTone(health.score / 100))}
                >
                  {Math.round(health.score)}%
                </span>
              </span>
              <span>
                {t("evo.health.level")}：
                <Badge variant="secondary" className="ml-1 text-[10px]">
                  {health.level}
                </Badge>
              </span>
              <span>
                {t("evo.health.stagnant")}：
                <span className="tabular-nums">{health.stagnantRounds}</span>
              </span>
            </div>
            {health.recommendations.length > 0 && (
              <ul className="mt-2.5 flex flex-col gap-1 text-[11px] text-muted-foreground">
                {health.recommendations.map((r, i) => (
                  <li key={i} className="flex items-start gap-1.5">
                    <LightbulbIcon className="mt-0.5 size-3 shrink-0 text-amber-500" />
                    <span>{r}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {/* 采纳验证统计：verifierStats 落库后的真实通过率 + 按来源分布 */}
        {dash?.verification && dash.verification.total > 0 && (
          <div className="rounded-lg border bg-card p-4">
            <h3 className="mb-3 flex items-center gap-1.5 text-sm font-medium">
              <FlaskConicalIcon className="size-4 text-primary" />
              {t("evo.verification.title")}
            </h3>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-1.5 text-xs text-muted-foreground">
              <span>
                {t("evo.verification.total")}：
                <span className="ml-1 font-semibold text-foreground tabular-nums">
                  {dash.verification.total}
                </span>
              </span>
              <span>
                {t("evo.verification.passed")}：
                <span className="ml-1 font-semibold text-success-intense tabular-nums dark:text-success-strong">
                  {dash.verification.verified}
                </span>
              </span>
              <span>
                {t("evo.verification.failed")}：
                <span className="ml-1 font-semibold text-destructive tabular-nums">
                  {dash.verification.failed}
                </span>
              </span>
              <span>
                {t("evo.verification.passRate")}：
                <span
                  className={cn(
                    "ml-1 font-semibold tabular-nums",
                    scoreTone(dash.verification.passRate),
                  )}
                >
                  {Math.round(dash.verification.passRate * 100)}%
                </span>
              </span>
            </div>
            {Object.keys(dash.verification.bySource).length > 0 && (
              <div className="mt-3 flex flex-wrap gap-1.5">
                {Object.entries(dash.verification.bySource).map(([source, counts]) => (
                  <Badge key={source} variant="secondary" className="text-[10px]">
                    {source}: {counts.verified}/{counts.verified + counts.failed}
                  </Badge>
                ))}
              </div>
            )}
          </div>
        )}

        {/* 六模块状态 */}
        {ng && (
          <div>
            <h3 className="mb-2.5 flex items-center gap-1.5 text-sm font-medium">
              <FlaskConicalIcon className="size-4 text-primary" />
              {t("settings.agentCaps.nextGen.title")}
            </h3>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              {/* 模块A：反思引擎 */}
              <ModuleCard
                icon={<ScrollTextIcon className="size-4" />}
                title={t("settings.agentCaps.nextGen.reflection")}
                hint={t("settings.agentCaps.nextGen.reflection.hint")}
              >
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  <span>
                    {t("settings.agentCaps.nextGen.total")}：
                    <span className="text-foreground tabular-nums">{ng.reflection.total}</span>
                  </span>
                  <span>
                    {t("settings.agentCaps.nextGen.active")}：
                    <span className="text-amber-600 tabular-nums dark:text-amber-400">
                      {ng.reflection.active}
                    </span>
                  </span>
                  <span>
                    {t("settings.agentCaps.nextGen.resolved")}：
                    <span className="text-success-intense tabular-nums dark:text-success-strong">
                      {ng.reflection.resolved}
                    </span>
                  </span>
                </div>
              </ModuleCard>

              {/* 模块F：经验池 */}
              <ModuleCard
                icon={<DnaIcon className="size-4" />}
                title={t("settings.agentCaps.nextGen.experience")}
                hint={t("settings.agentCaps.nextGen.experience.hint")}
              >
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  <span>
                    {t("settings.agentCaps.nextGen.total")}：
                    <span className="text-foreground tabular-nums">{ng.experience.total}</span>
                  </span>
                  <span>
                    {t("settings.agentCaps.nextGen.active")}：
                    <span className="text-success-intense tabular-nums dark:text-success-strong">
                      {ng.experience.active}
                    </span>
                  </span>
                </div>
                {ng.experience.topPatterns.length > 0 && (
                  <ul className="mt-1.5 flex flex-col gap-0.5 text-[11px] text-muted-foreground">
                    {ng.experience.topPatterns.slice(0, 3).map((p) => (
                      <li key={p.pattern} className="flex items-center gap-2">
                        <span className="max-w-40 truncate text-foreground">{p.pattern}</span>
                        <span className="tabular-nums">×{p.count}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </ModuleCard>

              {/* 模块E：基准评测 */}
              <ModuleCard
                icon={<SparklesIcon className="size-4" />}
                title={t("settings.agentCaps.nextGen.bench")}
                hint={t("settings.agentCaps.nextGen.bench.hint")}
              >
                <div className="flex items-center gap-3 text-xs text-muted-foreground">
                  <span>
                    {t("settings.agentCaps.nextGen.lastScore")}：
                    <span className="font-semibold text-foreground tabular-nums">
                      {ng.bench.lastScore != null ? ng.bench.lastScore.toFixed(1) : "—"}
                    </span>
                  </span>
                  {ng.bench.history.length > 1 &&
                    (() => {
                      const last = ng.bench.history[ng.bench.history.length - 1];
                      const prev = ng.bench.history[ng.bench.history.length - 2];
                      if (!last || !prev) return null;
                      return (
                        <span
                          className={cn(
                            "tabular-nums",
                            last.overallScore >= prev.overallScore
                              ? "text-success-intense dark:text-success-strong"
                              : "text-destructive",
                          )}
                        >
                          {last.overallScore >= prev.overallScore ? "↑" : "↓"}
                        </span>
                      );
                    })()}
                </div>
              </ModuleCard>

              {/* 模块C：元代理 */}
              <ModuleCard
                icon={<FlaskConicalIcon className="size-4" />}
                title={t("settings.agentCaps.nextGen.meta")}
                hint={t("settings.agentCaps.nextGen.meta.hint")}
              >
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  <span>
                    {t("settings.agentCaps.nextGen.pending")}：
                    <span className="text-amber-600 tabular-nums dark:text-amber-400">
                      {ng.meta.pendingProposals}
                    </span>
                  </span>
                  <span>
                    {t("settings.agentCaps.nextGen.executed")}：
                    <span className="tabular-nums">{ng.meta.executedProposals}</span>
                  </span>
                  <span>
                    {t("settings.agentCaps.nextGen.rejected")}：
                    <span className="tabular-nums">{ng.meta.rejectedProposals}</span>
                  </span>
                </div>
                <p className="mt-1 text-[11px] text-muted-foreground">
                  {t("settings.agentCaps.nextGen.harnessVer")}：
                  <span className="font-mono text-foreground">
                    {ng.meta.activeHarnessVersion ?? "—"}
                  </span>
                </p>
              </ModuleCard>

              {/* 模块D：提示进化 */}
              <ModuleCard
                icon={<ScrollTextIcon className="size-4" />}
                title={t("settings.agentCaps.nextGen.promptEvo")}
                hint={t("settings.agentCaps.nextGen.promptEvo.hint")}
              >
                <div className="flex flex-col gap-0.5 text-[11px] text-muted-foreground">
                  {ng.promptEvo.length === 0 && <span>{t("evo.noData")}</span>}
                  {ng.promptEvo.map((seg) => (
                    <div key={seg.segmentId} className="flex items-center gap-2">
                      <span className="text-foreground">{seg.segmentName}</span>
                      {seg.activeVersionId && (
                        <span className="rounded bg-emerald-100 px-1 text-[10px] text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300">
                          v{seg.versionCount}
                        </span>
                      )}
                      {seg.locked && (
                        <span className="rounded bg-amber-100 px-1 text-[10px] text-amber-700 dark:bg-amber-900/40 dark:text-amber-300">
                          🔒
                        </span>
                      )}
                      <span className="max-w-48 truncate">{seg.contentPreview}</span>
                    </div>
                  ))}
                </div>
              </ModuleCard>

              {/* 策略统计 */}
              <ModuleCard
                icon={<LightbulbIcon className="size-4" />}
                title={t("evo.strategies.title")}
                hint={t("settings.agentCaps.nextGen.meta.hint")}
              >
                <div className="text-xs text-muted-foreground">
                  <span>
                    {t("evo.strategies.total")}：
                    <span className="text-foreground tabular-nums">
                      {strategies?.totalGenerated ?? 0}
                    </span>
                  </span>
                </div>
                {recentStrategies.length > 0 && (
                  <ul className="mt-1.5 flex flex-col gap-0.5 text-[11px] text-muted-foreground">
                    {recentStrategies.slice(0, 4).map((s) => (
                      <li key={s.strategyId} className="flex items-center gap-2">
                        <Badge variant="secondary" className="shrink-0 text-[10px]">
                          {s.type}
                        </Badge>
                        <span className="min-w-0 flex-1 truncate">{s.action}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </ModuleCard>
            </div>
          </div>
        )}

        {/* 最近轮次 */}
        <div>
          <h3 className="mb-2.5 text-sm font-medium">{t("evo.runs.title")}</h3>
          {recentRuns.length === 0 ? (
            <p className="rounded-lg border border-dashed px-4 py-6 text-center text-xs text-muted-foreground">
              {t("evo.runs.empty")}
            </p>
          ) : (
            <div className="overflow-hidden rounded-lg border">
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b bg-muted/40 text-muted-foreground">
                    <th className="px-3 py-1.5 text-left font-normal">#</th>
                    <th className="px-3 py-1.5 text-left font-normal">
                      {t("settings.agentCaps.evolve.phase")}
                    </th>
                    <th className="px-3 py-1.5 text-left font-normal">
                      {t("settings.agentCaps.evolve.status")}
                    </th>
                    <th className="px-3 py-1.5 text-right font-normal">
                      {t("settings.agentCaps.evolve.lastRun")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {recentRuns.slice(0, 10).map((run) => (
                    <tr key={run.round} className="border-b last:border-b-0">
                      <td className="px-3 py-1.5 text-muted-foreground tabular-nums">
                        {run.round}
                      </td>
                      <td className="px-3 py-1.5">{phaseLabel(t, run.phase)}</td>
                      <td className="px-3 py-1.5">
                        <span
                          className={
                            run.usedModel
                              ? "text-success-intense dark:text-success-strong"
                              : "text-amber-600 dark:text-amber-400"
                          }
                        >
                          {run.usedModel
                            ? t("settings.agentCaps.evolve.usedModel")
                            : t("settings.agentCaps.evolve.ruleOnly")}
                        </span>
                      </td>
                      <td className="px-3 py-1.5 text-right text-muted-foreground tabular-nums">
                        {fmtTime(run.createdAt)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* 空状态 */}
        {!dash && !evo && (
          <div className="flex flex-1 items-center justify-center">
            <p className="rounded-lg border border-dashed px-6 py-10 text-center text-xs text-muted-foreground">
              {t("evo.noData")}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
