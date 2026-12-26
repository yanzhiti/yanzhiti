import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  CheckCircle2Icon,
  XCircleIcon,
  ArrowRightIcon,
  ArrowLeftIcon,
  TerminalSquareIcon,
  GlobeIcon,
  MonitorIcon,
  Loader2Icon,
  AlertTriangleIcon,
  RefreshCwIcon,
  CpuIcon,
  DownloadIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import { useServerStore } from "@stores/server";
import { useModelDownloadStore } from "@stores/model-download";
import { useVllmInstallStore, useSglangInstallStore } from "@stores/engine-install";
import { useT } from "@stores/ui-lang";
import { MODEL_PRESETS, matchQuant, safeRepoId, type InferenceEngine } from "@/shared/modelscope";
import type { SetupEnvironment } from "../../../bun/setup-env";

import { SETUP_MODELS, formatBytes } from "./constants";
import { SetupHeader, ModeCard, LocalStartStep } from "./shared";

type LocalStep = "mode" | "engine" | "model" | "start";

const DEFAULT_MLX_REPO = "pipenetwork/DeepSeek-V4.1-Flash-MLX-mixed-4_8bit";

const ENGINE_LABEL: Record<InferenceEngine, string> = {
  "llama.cpp": "llama-server",
  vllm: "vLLM",
  sglang: "SGLang",
  mlx: "MLX",
  strata: "Strata",
};

/**
 * MLX 预设模型描述的中英文案：预设表在 shared/modelscope.ts（与模型库共用），
 * 描述只有中文；引导页要跟随系统语言，这里按 repo 映射到 i18n 键，
 * 未收录的新预设回落到预设表里的中文描述。
 */
const MLX_PRESET_DESC_KEYS: Record<string, string> = {
  "pipenetwork/DeepSeek-V4.1-Flash-MLX-mixed-4_8bit": "setup.model.mlx.flash48",
  "Vontra/DeepSeek-V4.1-Flash-MLX-2bit-MTP": "setup.model.mlx.flash2bit",
};

type EngineChoice = {
  id: InferenceEngine;
  label: string;
  sub: string;
  /** 描述 / 安装提示的 i18n 键（按当前环境选档），渲染时再由 useT() 取文。 */
  descKey: (env: SetupEnvironment) => string;
  installKey: (env: SetupEnvironment) => string;
  recommended?: boolean;
};

/** 引擎介绍根据当前环境动态生成：Apple 芯片侧重 Metal，NVIDIA GPU 才推荐 vLLM/SGLang。 */
const ENGINE_CHOICES: EngineChoice[] = [
  {
    id: "llama.cpp",
    label: "llama.cpp",
    sub: "llama-server",
    descKey: (env) =>
      env.appleSilicon ? "setup.engine.llama.descApple" : "setup.engine.llama.descDefault",
    installKey: (env) =>
      env.platform === "darwin"
        ? "setup.engine.llama.installMac"
        : "setup.engine.llama.installOther",
    recommended: true,
  },
  {
    id: "vllm",
    label: "vLLM",
    sub: "NVIDIA GPU",
    descKey: (env) =>
      env.hasNvidiaGpu ? "setup.engine.vllm.descReady" : "setup.engine.vllm.descNoGpu",
    installKey: () => "setup.engine.vllm.install",
  },
  {
    id: "sglang",
    label: "SGLang",
    sub: "NVIDIA GPU",
    descKey: (env) =>
      env.hasNvidiaGpu ? "setup.engine.sglang.descReady" : "setup.engine.sglang.descNoGpu",
    installKey: () => "setup.engine.sglang.install",
  },
  {
    id: "mlx",
    label: "MLX",
    sub: "Apple Silicon",
    descKey: (env) =>
      env.platform === "darwin" ? "setup.engine.mlx.descMac" : "setup.engine.mlx.descOther",
    installKey: () => "setup.engine.mlx.install",
  },
];

function engineReady(engine: InferenceEngine, env?: SetupEnvironment): boolean {
  if (!env) return false;
  if (engine === "llama.cpp") return env.llama.found;
  if (engine === "vllm") return env.vllm.found;
  if (engine === "mlx") return env.mlx.found;
  return env.sglang.found;
}

/** 引导每一步都可跳过，直接完成设置进入应用（服务器起不来也不卡住）。 */
function SkipSetupButton({ onComplete }: { onComplete: () => void }) {
  const t = useT();
  return (
    <Button variant="ghost" size="sm" className="self-center" onClick={onComplete}>
      {t("setup.skip")}
    </Button>
  );
}

/** 启动前需要先下载到本地的目标文件（llama.cpp 单个 GGUF；vLLM/SGLang 整个仓库）。 */
type DownloadPlan = {
  repo: string;
  quant?: string;
  files: { name: string; size: number }[];
};

function dirName(p: string): string {
  const i = Math.max(p.lastIndexOf("/"), p.lastIndexOf("\\"));
  return i > 0 ? p.slice(0, i) : p;
}

export function LocalFlow({
  onComplete,
  onSwitchToRemote,
}: {
  onComplete: () => void;
  onSwitchToRemote: () => void;
}) {
  const t = useT();
  const [step, setStep] = useState<LocalStep>("mode");
  const [engine, setEngine] = useState<InferenceEngine>("llama.cpp");
  const [modelId, setModelId] = useState<string>(SETUP_MODELS[0]!.id);
  const [customHfModel, setCustomHfModel] = useState("");
  const [mlxPresetRepo, setMlxPresetRepo] = useState<string>(DEFAULT_MLX_REPO);
  const [quants, setQuants] = useState<Record<string, string>>(
    Object.fromEntries(SETUP_MODELS.map((m) => [m.id, m.defaultQuant])),
  );
  const isCustom = modelId === "custom";
  const activeQuant = quants[modelId] ?? "";

  const serverStatus = useServerStore((s) => s.status);
  const serverLogs = useServerStore((s) => s.logs);

  const envQuery = useQuery({
    queryKey: ["setup-env"],
    queryFn: () => rpcClient.getSetupEnvironment(),
  });
  const env = envQuery.data;

  const downloadTasks = useModelDownloadStore((s) => s.tasks);
  const installedQuery = useQuery({
    queryKey: ["installed-models"],
    queryFn: () => rpcClient.listInstalledModels(),
  });
  const installedModels = installedQuery.data?.models ?? [];

  const [plan, setPlan] = useState<DownloadPlan | null>(null);
  const [planLoading, setPlanLoading] = useState(false);
  const [planNonce, setPlanNonce] = useState(0);

  // 进入「启动」步骤：重新检测引擎二进制 + 同步下载任务列表。
  useEffect(() => {
    if (step !== "start") return;
    void envQuery.refetch();
    if (!isCustom) {
      void rpcClient
        .listDownloads()
        .then(({ tasks }) => useModelDownloadStore.getState().setTasks(tasks))
        .catch(() => {});
    }
  }, [step, isCustom, envQuery]);

  // 解析下载计划：llama.cpp 选匹配量化的单个 GGUF；vLLM/SGLang 下载整个仓库。
  // MLX 不生成文件下载计划——模型由 mlx-lm 首次启动时自动下载（HF 缓存，走镜像）。
  useEffect(() => {
    if (step !== "start" || !env || isCustom || engine === "mlx") return;
    let cancelled = false;
    const model = SETUP_MODELS.find((m) => m.id === modelId);
    if (!model) return;
    const repo = engine === "llama.cpp" ? model.ggufRepo : model.hfRepo;
    setPlanLoading(true);
    (async () => {
      try {
        const { files } = await rpcClient.listModelFiles({ repo, source: "modelscope" });
        if (cancelled) return;
        const picked =
          engine === "llama.cpp"
            ? files.filter(
                (f) => f.kind === "gguf" && f.isWeight && matchQuant(f.name, activeQuant),
              )
            : files.filter((f) => !/\.(md|png|jpe?g|webp|gitignore|txt)$/i.test(f.name));
        setPlan({
          repo,
          quant: engine === "llama.cpp" ? activeQuant : undefined,
          files: picked.map((f) => ({ name: f.name, size: f.size })),
        });
      } catch {
        if (!cancelled) setPlan(null);
      } finally {
        if (!cancelled) setPlanLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [step, env, isCustom, engine, modelId, activeQuant, planNonce]);

  const planRepoDir = plan ? safeRepoId(plan.repo) : "";
  const downloaded =
    !isCustom && plan
      ? installedModels.some(
          (m) =>
            m.repo === planRepoDir &&
            (engine === "llama.cpp" ? matchQuant(m.fileName, plan.quant ?? "") : true),
        )
      : false;

  // 下载全部完成后刷新已安装列表 → downloaded 变 true → 展示启动按钮。
  useEffect(() => {
    if (!plan || isCustom) return;
    const ours = downloadTasks.filter((t) => t.repo === plan.repo && t.status !== "canceled");
    if (ours.length > 0 && ours.every((t) => t.status === "completed")) {
      void installedQuery.refetch();
    }
  }, [downloadTasks, plan, isCustom, installedQuery]);

  // 首次设置流启动推理服务器：{ok:false,error} 走 data.error 通道（下方
  // startError prop 渲染），transport 异常走 state —— 两条路都要可见，
  // 否则用户点「启动」没反应就卡死在设置流里。
  const [serverStartError, setServerStartError] = useState<string | null>(null);
  const startServerMutation = useMutation({
    mutationFn: () => rpcClient.startServer(),
    onMutate: () => setServerStartError(null),
    onError: (e) => setServerStartError(e instanceof Error ? e.message : String(e)),
  });

  // vLLM / SGLang 一键安装
  const vllmLogs = useVllmInstallStore((s) => s.logs);
  const sglangLogs = useSglangInstallStore((s) => s.logs);
  const installVllm = useMutation({
    mutationFn: () => rpcClient.downloadVllmEngine(),
    onSuccess: () => envQuery.refetch(),
  });
  const installSglang = useMutation({
    mutationFn: () => rpcClient.downloadSglangEngine(),
    onSuccess: () => envQuery.refetch(),
  });

  const isInstallingEngine = (e: InferenceEngine) =>
    (e === "vllm" && installVllm.isPending) || (e === "sglang" && installSglang.isPending);

  const handleInstallEngine = (e: InferenceEngine) => {
    if (e === "vllm") installVllm.mutate();
    else if (e === "sglang") installSglang.mutate();
  };

  const engineInstallLogs = (e: InferenceEngine) =>
    e === "vllm" ? vllmLogs : e === "sglang" ? sglangLogs : [];

  const handleDownload = async () => {
    if (!plan) return;
    // 下载必须和上面列文件用同一个平台（ModelScope）：
    // 两边仓库的文件名不一定一致，混用会出现"列表里有、下载 404"。
    for (const f of plan.files) {
      await rpcClient.startModelDownload({
        repo: plan.repo,
        fileName: f.name,
        category: "chat",
        source: "modelscope",
      });
    }
  };

  const handleStartLocal = async () => {
    // MLX：无需文件下载，写入部署模型 repo 后由 mlx-lm 自动拉取。
    if (engine === "mlx") {
      const repo = isCustom ? customHfModel.trim() : mlxPresetRepo;
      await rpcClient.updateSettings({
        settings: {
          SERVER_MODE: "local",
          INFERENCE_ENGINE: "mlx",
          MLX_MODEL: repo,
          VLLM_MODEL_PROFILE: "none",
          CUSTOM_HF_MODEL: "",
        },
      });
      startServerMutation.mutate();
      return;
    }
    const model = SETUP_MODELS.find((m) => m.id === modelId);
    let localPath = "";
    if (!isCustom && plan) {
      const installed = installedModels.find(
        (m) =>
          m.repo === planRepoDir &&
          (engine === "llama.cpp" ? matchQuant(m.fileName, plan.quant ?? "") : true),
      );
      if (installed) {
        // llama.cpp 指向单个 GGUF 文件；vLLM/SGLang 指向仓库目录。
        const target = engine === "llama.cpp" ? installed.path : dirName(installed.path);
        const act = await rpcClient.setActiveModel({ path: target });
        if (act.ok) localPath = target;
      }
    }
    const modelRef = isCustom
      ? customHfModel.trim()
      : engine === "llama.cpp"
        ? `${model!.ggufRepo}:${activeQuant}`
        : model!.hfRepo;
    const settings: Record<string, string> = {
      SERVER_MODE: "local",
      INFERENCE_ENGINE: engine,
      VLLM_MODEL_PROFILE: "none",
      CUSTOM_HF_MODEL: modelRef,
      LOCAL_MODEL_PATH: localPath,
    };
    await rpcClient.updateSettings({ settings });
    startServerMutation.mutate();
  };

  const ready = engineReady(engine, env);
  const isMlx = engine === "mlx";
  const canPickModelNext = !isCustom || customHfModel.trim().length > 0;

  const planTasks = plan ? downloadTasks.filter((t) => t.repo === plan.repo) : [];
  const planTotals = planTasks.reduce((s, t) => s + (t.total ?? 0), 0);
  const planReceived = planTasks.reduce((s, t) => s + (t.received ?? 0), 0);
  const planPercent = planTotals > 0 ? Math.floor((planReceived / planTotals) * 100) : null;
  const planBusy = planTasks.some((t) => ["queued", "downloading", "paused"].includes(t.status));
  const planFailed = planTasks.some((t) => t.status === "failed");
  const planSize = plan ? plan.files.reduce((s, f) => s + f.size, 0) : 0;

  const header = (title: string, subtitle: string) => (
    <SetupHeader
      title={title}
      subtitle={subtitle}
      steps={["mode", "engine", "model", "start"] as LocalStep[]}
      currentStep={step}
    />
  );

  return (
    <>
      {step === "mode" && header(t("setup.mode.local"), t("setup.local.modeSubtitle"))}
      {step === "engine" && header(t("setup.engine.title"), t("setup.engine.subtitle"))}
      {step === "model" && header(t("setup.model.title"), t("setup.model.subtitle"))}
      {step === "start" &&
        header(t("setup.start.title"), t("setup.start.subtitle", { engine: ENGINE_LABEL[engine] }))}

      {step === "mode" && (
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-2 gap-2">
            <ModeCard
              icon={<MonitorIcon className="size-4" />}
              label={t("setup.mode.local")}
              description={t("setup.mode.localDesc")}
              selected
              onClick={() => {}}
            />
            <ModeCard
              icon={<GlobeIcon className="size-4" />}
              label={t("setup.mode.url")}
              description={t("setup.mode.urlDesc")}
              selected={false}
              onClick={onSwitchToRemote}
            />
          </div>
          <Button onClick={() => setStep("engine")}>
            {t("setup.next")}
            <ArrowRightIcon />
          </Button>
          <SkipSetupButton onComplete={onComplete} />
        </div>
      )}

      {step === "engine" && (
        <div className="flex flex-col gap-3">
          {!env ? (
            envQuery.isLoading ? (
              <div className="flex justify-center py-6">
                <Loader2Icon className="size-5 animate-spin text-muted-foreground" />
              </div>
            ) : (
              <div className="flex flex-col items-center gap-3 rounded-lg border border-dashed py-8 text-center">
                <AlertTriangleIcon className="size-5 text-muted-foreground" />
                <p className="text-xs text-muted-foreground">{t("setup.env.failed")}</p>
                <Button variant="outline" size="sm" onClick={() => envQuery.refetch()}>
                  <RefreshCwIcon data-icon="inline-start" />
                  {t("setup.retry")}
                </Button>
              </div>
            )
          ) : (
            <>
              <div className="flex flex-col gap-3">
                {ENGINE_CHOICES.filter((c) => c.id !== "mlx" || env.platform === "darwin").map(
                  (choice) => {
                    const selected = engine === choice.id;
                    const isReady = engineReady(choice.id, env);
                    return (
                      <div
                        key={choice.id}
                        role="button"
                        tabIndex={0}
                        className={`flex cursor-pointer items-start gap-3 rounded-lg border px-4 py-3 text-left transition-colors ${
                          selected
                            ? "border-primary bg-primary/5"
                            : "border-border hover:border-muted-foreground/40"
                        }`}
                        onClick={() => setEngine(choice.id)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") setEngine(choice.id);
                        }}
                      >
                        <div
                          className={`mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md ${
                            selected
                              ? "bg-primary/10 text-primary"
                              : "bg-muted text-muted-foreground"
                          }`}
                        >
                          {choice.id === "llama.cpp" ? (
                            <TerminalSquareIcon className="size-4" />
                          ) : (
                            <CpuIcon className="size-4" />
                          )}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-medium">{choice.label}</span>
                            <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                              {choice.sub}
                            </span>
                            {choice.recommended && (
                              <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary">
                                {t("setup.recommended")}
                              </span>
                            )}
                          </div>
                          <p className="mt-0.5 text-xs text-muted-foreground">
                            {t(choice.descKey(env))}
                          </p>
                          {!isReady && (
                            <div className="mt-1 flex flex-wrap items-center gap-2">
                              <p className="text-[11px] text-muted-foreground/70">
                                {t("setup.engine.notReady")} · {t("setup.start.installLabel")}
                                <code className="rounded bg-muted px-1">
                                  {t(choice.installKey(env))}
                                </code>
                              </p>
                              {(choice.id === "vllm" || choice.id === "sglang") && (
                                <Button
                                  variant="outline"
                                  size="sm"
                                  className="h-6 gap-1 px-2 text-[11px]"
                                  disabled={isInstallingEngine(choice.id)}
                                  onClick={() => handleInstallEngine(choice.id)}
                                >
                                  {isInstallingEngine(choice.id) ? (
                                    <>
                                      <Loader2Icon className="size-3 animate-spin" />
                                      {t("setup.engine.installing")}
                                    </>
                                  ) : (
                                    <>
                                      <DownloadIcon className="size-3" />
                                      {t("setup.engine.installNow")}
                                    </>
                                  )}
                                </Button>
                              )}
                            </div>
                          )}
                          {!isReady &&
                            (choice.id === "vllm" || choice.id === "sglang") &&
                            engineInstallLogs(choice.id).length > 0 && (
                              <pre className="mt-1 max-h-24 overflow-auto rounded bg-muted p-2 text-[10px] leading-tight text-muted-foreground">
                                {engineInstallLogs(choice.id).slice(-8).join("\n")}
                              </pre>
                            )}
                        </div>
                        {isReady ? (
                          <CheckCircle2Icon className="mt-1 size-4 shrink-0 text-primary" />
                        ) : (
                          <XCircleIcon className="mt-1 size-4 shrink-0 text-muted-foreground" />
                        )}
                      </div>
                    );
                  },
                )}
              </div>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" onClick={() => setStep("mode")}>
                  <ArrowLeftIcon data-icon="inline-start" />
                  {t("setup.back")}
                </Button>
                <Button className="flex-1" size="sm" onClick={() => setStep("model")}>
                  {t("setup.next")}
                  <ArrowRightIcon />
                </Button>
              </div>
            </>
          )}
          <SkipSetupButton onComplete={onComplete} />
        </div>
      )}

      {step === "model" && (
        <div className="flex flex-col gap-3">
          {engine === "mlx"
            ? MODEL_PRESETS.filter((p) => p.engine === "mlx" && p.app === "chat").map((p) => {
                const mlxSelected = mlxPresetRepo === p.repo;
                return (
                  <div
                    key={p.repo}
                    role="button"
                    tabIndex={0}
                    className={`flex cursor-pointer items-start gap-3 rounded-lg border px-4 py-3 text-left transition-colors ${
                      mlxSelected
                        ? "border-primary bg-primary/5"
                        : "border-border hover:border-muted-foreground/40"
                    }`}
                    onClick={() => setMlxPresetRepo(p.repo)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") setMlxPresetRepo(p.repo);
                    }}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-medium">{p.label}</span>
                        <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                          MLX
                        </span>
                      </div>
                      <p className="mt-0.5 text-xs text-muted-foreground">
                        {t(MLX_PRESET_DESC_KEYS[p.repo] ?? "") || p.description}
                      </p>
                      <p className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground/70">
                        {p.repo}
                      </p>
                    </div>
                    {mlxSelected && (
                      <CheckCircle2Icon className="mt-1 size-4 shrink-0 text-primary" />
                    )}
                  </div>
                );
              })
            : SETUP_MODELS.map((model) => {
                const selected = modelId === model.id;
                const repo =
                  engine === "llama.cpp" ? `${model.ggufRepo}:${quants[model.id]}` : model.hfRepo;
                const sizeBytes =
                  engine === "llama.cpp"
                    ? model.quants.find((q) => q.name === quants[model.id])?.size
                    : model.hfSizeBytes;
                return (
                  <div
                    key={model.id}
                    role="button"
                    tabIndex={0}
                    className={`flex cursor-pointer items-start gap-3 rounded-lg border px-4 py-3 text-left transition-colors ${
                      selected
                        ? "border-primary bg-primary/5"
                        : "border-border hover:border-muted-foreground/40"
                    }`}
                    onClick={() => setModelId(model.id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") setModelId(model.id);
                    }}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-medium">{model.label}</span>
                        <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                          {model.params}
                        </span>
                      </div>
                      <p className="mt-0.5 text-xs text-muted-foreground">
                        {t(`setup.model.desc.${model.id}`)}
                      </p>
                      <p className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground/70">
                        {repo} · {formatBytes(sizeBytes ?? model.hfSizeBytes)}
                      </p>
                    </div>
                    {engine === "llama.cpp" && model.quants.length > 1 && (
                      <Select
                        value={quants[model.id]}
                        onValueChange={(v) => {
                          setModelId(model.id);
                          setQuants((prev) => ({ ...prev, [model.id]: v }));
                        }}
                      >
                        <SelectTrigger
                          className="h-7 w-[132px] shrink-0 text-xs"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {model.quants.map((q) => (
                            <SelectItem key={q.name} value={q.name}>
                              <p>{q.name}</p>
                              <span className="text-muted-foreground tabular-nums">
                                {formatBytes(q.size)}
                              </span>
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    )}
                  </div>
                );
              })}

          <button
            type="button"
            className={`flex flex-col gap-1 rounded-lg border px-4 py-3 text-left transition-colors ${
              isCustom
                ? "border-primary bg-primary/5"
                : "border-border hover:border-muted-foreground/40"
            }`}
            onClick={() => setModelId("custom")}
          >
            <span className="text-sm font-medium">{t("setup.model.custom")}</span>
            <span className="text-xs text-muted-foreground">
              {engine === "llama.cpp"
                ? t("setup.model.customHintLlama")
                : engine === "mlx"
                  ? t("setup.model.customHintMlx")
                  : t("setup.model.customHintSafetensors")}
            </span>
          </button>
          {isCustom && (
            <Input
              placeholder={
                engine === "llama.cpp"
                  ? t("setup.model.placeholderLlama")
                  : t("setup.model.placeholderSafetensors")
              }
              value={customHfModel}
              onChange={(e) => setCustomHfModel(e.target.value)}
              className="h-8 text-sm"
              autoFocus
            />
          )}

          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => setStep("engine")}>
              <ArrowLeftIcon data-icon="inline-start" />
              {t("setup.back")}
            </Button>
            <Button
              className="flex-1"
              size="sm"
              disabled={!canPickModelNext}
              onClick={() => setStep("start")}
            >
              {t("setup.next")}
              <ArrowRightIcon />
            </Button>
          </div>
          <SkipSetupButton onComplete={onComplete} />
        </div>
      )}

      {step === "start" && (
        <div className="flex flex-col gap-3">
          {!env && (envQuery.isLoading || envQuery.isFetching) && (
            <>
              <div className="flex justify-center py-6">
                <Loader2Icon className="size-5 animate-spin text-muted-foreground" />
              </div>
              <SkipSetupButton onComplete={onComplete} />
            </>
          )}

          {env && !ready && (
            <>
              <div className="flex flex-col gap-3">
                <div className="flex items-start gap-3 rounded-lg border px-4 py-3">
                  <AlertTriangleIcon className="mt-0.5 size-5 shrink-0 text-amber-500" />
                  <div className="flex-1">
                    <p className="text-sm font-medium">
                      {t("setup.start.notReady", { engine: ENGINE_LABEL[engine] })}
                    </p>
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      {t("setup.start.installLabel")}{" "}
                      <code className="rounded bg-muted px-1 text-[11px]">
                        {t(ENGINE_CHOICES.find((c) => c.id === engine)!.installKey(env))}
                      </code>
                    </p>
                    {(engine === "vllm" || engine === "sglang") && (
                      <div className="mt-2 flex items-center gap-2">
                        <Button
                          variant="outline"
                          size="sm"
                          className="h-7 gap-1"
                          disabled={isInstallingEngine(engine)}
                          onClick={() => handleInstallEngine(engine)}
                        >
                          {isInstallingEngine(engine) ? (
                            <>
                              <Loader2Icon className="size-3.5 animate-spin" />
                              {t("setup.engine.installing")}
                            </>
                          ) : (
                            <>
                              <DownloadIcon className="size-3.5" />
                              {t("setup.engine.installNow")}
                            </>
                          )}
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7"
                          onClick={() => envQuery.refetch()}
                        >
                          <RefreshCwIcon className="size-3.5" />
                          {t("setup.start.recheck")}
                        </Button>
                      </div>
                    )}
                    {engineInstallLogs(engine).length > 0 &&
                      (engine === "vllm" || engine === "sglang") && (
                        <pre className="mt-2 max-h-32 overflow-auto rounded bg-muted p-2 text-[10px] leading-tight text-muted-foreground">
                          {engineInstallLogs(engine).slice(-12).join("\n")}
                        </pre>
                      )}
                    <p className="mt-1 text-[11px] text-muted-foreground/70">
                      {t("setup.start.recheckHint")}
                    </p>
                  </div>
                </div>
                <div className="flex gap-2">
                  <Button variant="outline" size="sm" onClick={() => setStep("model")}>
                    <ArrowLeftIcon data-icon="inline-start" />
                    {t("setup.back")}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="flex-1"
                    onClick={() => envQuery.refetch()}
                  >
                    {envQuery.isFetching ? (
                      <Loader2Icon data-icon="inline-start" className="animate-spin" />
                    ) : (
                      <RefreshCwIcon data-icon="inline-start" />
                    )}
                    {t("setup.recheck")}
                  </Button>
                </div>
              </div>
              <SkipSetupButton onComplete={onComplete} />
            </>
          )}

          {env && ready && !isCustom && planLoading && (
            <div className="flex flex-col gap-3">
              <div className="flex justify-center py-6">
                <Loader2Icon className="size-5 animate-spin text-muted-foreground" />
              </div>
              <SkipSetupButton onComplete={onComplete} />
            </div>
          )}

          {env && ready && !isCustom && !isMlx && !planLoading && !plan && (
            <div className="flex flex-col items-center gap-3 rounded-lg border border-dashed py-8 text-center">
              <AlertTriangleIcon className="size-5 text-muted-foreground" />
              <p className="text-xs text-muted-foreground">{t("setup.start.noPlan")}</p>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" onClick={() => setStep("model")}>
                  <ArrowLeftIcon data-icon="inline-start" />
                  {t("setup.back")}
                </Button>
                <Button variant="outline" size="sm" onClick={() => setPlanNonce((n) => n + 1)}>
                  <RefreshCwIcon data-icon="inline-start" />
                  {t("setup.retry")}
                </Button>
              </div>
              <SkipSetupButton onComplete={onComplete} />
            </div>
          )}

          {env && ready && !isCustom && plan && !downloaded && (
            <div className="flex flex-col gap-3">
              <div className="flex items-start gap-3 rounded-lg border px-4 py-3">
                <DownloadIcon className="mt-0.5 size-5 shrink-0 text-primary" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{plan.repo}</p>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    {plan.files.length > 1
                      ? `${t("setup.files.count", { count: String(plan.files.length) })} · `
                      : ""}
                    {formatBytes(planSize)}（{ENGINE_LABEL[engine]}）
                  </p>
                  {plan.files[0] && (
                    <p className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground/70">
                      {plan.files[0].name}
                    </p>
                  )}
                  <p className="mt-0.5 text-[11px] text-muted-foreground/70">
                    {t("setup.download.source")}
                  </p>
                </div>
              </div>

              {planFailed ? (
                <div className="flex items-center gap-2 rounded-md bg-destructive/10 px-3 py-2 text-xs text-destructive">
                  <XCircleIcon className="size-3.5 shrink-0" />
                  {t("setup.download.failed")}
                </div>
              ) : planBusy || planPercent != null ? (
                <div className="flex flex-col gap-1.5">
                  <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>
                      {planFailed
                        ? t("setup.download.statusFailed")
                        : planBusy
                          ? t("setup.download.statusDownloading")
                          : t("setup.download.statusWaiting")}
                    </span>
                    <span className="tabular-nums">
                      {planPercent != null ? `${planPercent}%` : ""}
                    </span>
                  </div>
                  <div className="h-1 w-full overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full rounded-full bg-primary transition-all"
                      style={{ width: `${planPercent ?? 0}%` }}
                    />
                  </div>
                </div>
              ) : plan.files.length === 0 ? (
                <p className="text-xs text-destructive">{t("setup.download.noFiles")}</p>
              ) : (
                <Button onClick={() => void handleDownload()}>
                  <DownloadIcon data-icon="inline-start" />
                  {t("setup.download.button", { size: formatBytes(planSize) })}
                </Button>
              )}

              <p className="text-center text-[11px] text-muted-foreground">
                {t("setup.download.needFirst")}
              </p>

              <div className="flex gap-2">
                <Button variant="outline" size="sm" onClick={() => setStep("model")}>
                  <ArrowLeftIcon data-icon="inline-start" />
                  {t("setup.back")}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  className="flex-1"
                  onClick={() => envQuery.refetch()}
                >
                  <RefreshCwIcon data-icon="inline-start" />
                  {t("setup.recheck")}
                </Button>
              </div>
              <SkipSetupButton onComplete={onComplete} />
            </div>
          )}

          {env && ready && (isMlx || isCustom || (plan !== null && downloaded)) && (
            <LocalStartStep
              onBack={() => setStep("model")}
              onStart={handleStartLocal}
              onComplete={onComplete}
              serverStatus={serverStatus}
              serverLogs={serverLogs}
              startError={startServerMutation.data?.error ?? serverStartError ?? undefined}
              title={ENGINE_LABEL[engine]}
            />
          )}
        </div>
      )}
    </>
  );
}
