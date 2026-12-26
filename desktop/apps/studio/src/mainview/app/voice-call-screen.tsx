import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangleIcon,
  AudioLinesIcon,
  BotIcon,
  CheckIcon,
  ChevronDownIcon,
  CloudIcon,
  CopyIcon,
  CpuIcon,
  Loader2Icon,
  MicIcon,
  PhoneIcon,
  PhoneOffIcon,
  SparklesIcon,
  ZapIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Badge } from "@ui/badge";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import { Markdown } from "@components/markdown";
import { AppAsideResizer } from "@components/sidebar-resizer";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import type { ChatMessage } from "../../bun/chat";
import type { AsrModelItem } from "../../bun/asr";
import { useChatStore } from "@stores/chat";
import { useAppStore } from "@stores/app";
import { useRouter } from "@stores/router";
import { useModelDownloadStore } from "@stores/model-download";
import { useVoiceCallStore, type CallPhase } from "@stores/voice-call";
import { useVoiceCallEngine } from "@hooks/use-voice-call";
import { useSmartFollow } from "@hooks/use-smart-follow";
import { MessageRail } from "./agent/message-rail";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import { formatMb, EngineSetupSteps, type SetupModelRow } from "@components/setup-card";
import { AUDIOCPP_REPO } from "../../shared/audiocpp";
import { DEFAULT_ASR_MODEL_FILE } from "../../shared/modelscope";
// 只从 shared 取值：bun/realtime-voice.ts 会被主进程的 db / paths 拖进来，
// 而 webview 里没有 os / fs，值导入它等于整页白屏（常量本身也不再重复一份）。
import { DEFAULT_REALTIME_MODEL, REALTIME_MODELS } from "../../shared/realtime-voice";

/**
 * 实时语音通话（电话式协作）：
 * 左侧通话记录（复用 conversations.app = "voicecall"），右侧通话面板。
 * 未通话/新会话 → 拨号面板（含三件套就绪检测）；通话中 → 消息区 + 实时字幕 + 挂断控制。
 */

function formatDuration(s: number): string {
  const m = Math.floor(s / 60);
  const sec = s % 60;
  return `${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
}

/** 通话中的状态指示：说话时跳动的频谱条，聆听时话筒图标。 */
function CallStatusChip({ phase, elapsed }: { phase: CallPhase; elapsed: number }) {
  const t = useT();
  return (
    <div className="flex items-center gap-2 text-sm">
      {phase === "speaking" ? (
        <span className="flex h-4 items-end gap-0.5">
          {[0, 1, 2, 3].map((i) => (
            <span
              key={i}
              className="tts-eq w-1 rounded-sm bg-primary"
              style={{ height: `${11 + (i % 3) * 7}px`, animationDelay: `${i * 0.12}s` }}
            />
          ))}
        </span>
      ) : phase === "listening" ? (
        <MicIcon className="size-4 text-primary" />
      ) : (
        <Loader2Icon className="size-4 animate-spin text-primary" />
      )}
      <span className="font-medium">{t(`voicecall.status.${phase}`)}</span>
      {elapsed > 0 && (
        <span className="text-xs text-muted-foreground tabular-nums">
          {formatDuration(elapsed)}
        </span>
      )}
    </div>
  );
}

/** 麦克风电平条：中间高两边低，高度随电平伸缩。 */
function MicLevelBar({ level }: { level: number }) {
  const BARS = 13;
  return (
    <div className="flex h-6 items-end gap-[3px]" aria-hidden>
      {Array.from({ length: BARS }).map((_, i) => {
        const weight = Math.sin((i / (BARS - 1)) * Math.PI);
        const h = Math.max(3, Math.round(Math.max(0.1, level) * weight * 24));
        return (
          <span
            key={i}
            className="w-[3px] rounded-sm bg-primary/70 transition-all duration-100"
            style={{ height: h }}
          />
        );
      })}
    </div>
  );
}

/** 实时语音球：GPT-4o 风格，随输入电平缩放，说话（AI 回复）时亮起。 */
function VoiceOrb({ level, speaking }: { level: number; speaking: boolean }) {
  const lvl = Math.max(0, Math.min(1, level));
  const scale = 1 + lvl * 0.16;
  return (
    <div className="relative flex size-64 items-center justify-center" aria-hidden>
      {/* 双层呼吸光环 */}
      <span className="orb-halo absolute inset-3 rounded-full border-2 border-info-strong/50" />
      <span
        className="orb-halo absolute inset-3 rounded-full border-2 border-sky-300/40"
        style={{ animationDelay: "1.3s" }}
      />
      {/* 外部光晕 */}
      <div
        className="absolute inset-0 rounded-full bg-info-strong/25 blur-2xl transition-transform duration-150"
        style={{ transform: `scale(${scale * 1.15})` }}
      />
      {/* 主体球 */}
      <div
        className={cn("relative size-44 rounded-full", speaking && "orb-speaking")}
        style={{
          background:
            "radial-gradient(circle at 35% 28%, #bae6fd 0%, #38bdf8 42%, #2563eb 78%, #1d4ed8 100%)",
          boxShadow:
            "0 0 70px rgba(56,189,248,.55), 0 0 140px rgba(56,189,248,.22), inset -18px -24px 48px rgba(29,78,216,.6)",
          transform: `scale(${scale})`,
          transition: "transform 110ms ease-out",
        }}
      >
        {/* 顶部受光高光 */}
        <div className="absolute top-[16%] left-1/2 size-16 -translate-x-1/2 rounded-full bg-white/30 blur-lg" />
      </div>
    </div>
  );
}

/** 云端 Realtime 通话场景：语音球居中，下方实时字幕（GPT-4o 风格）。 */
function RealtimeScene({
  phase,
  liveText,
  micLevel,
}: {
  phase: CallPhase;
  liveText: string;
  micLevel: number;
}) {
  const t = useT();
  const listening = phase === "listening";
  return (
    <div className="flex h-full flex-col items-center justify-center gap-6 px-6">
      <VoiceOrb level={micLevel} speaking={phase === "speaking"} />
      <div className="text-center">
        <p className="text-sm font-medium">
          {listening ? t("voicecall.talkToStart") : t(`voicecall.status.${phase}`)}
        </p>
        {liveText ? (
          <p className="mx-auto mt-2 max-w-md text-sm leading-6 break-words text-muted-foreground">
            {liveText}
          </p>
        ) : (
          <p className="mt-1 text-xs text-muted-foreground">{t("voicecall.interruptHint")}</p>
        )}
      </div>
    </div>
  );
}

function PreflightRow({
  ok,
  label,
  detail,
  onClick,
}: {
  ok: boolean;
  label: string;
  detail: string;
  /** 未就绪时点击跳去配置。 */
  onClick?: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={!onClick}
      className={cn(
        "flex w-full items-start gap-2 rounded-md text-left transition-colors",
        onClick && ok ? "cursor-default" : "",
        onClick && !ok ? "hover:bg-muted" : "",
      )}
    >
      <span
        className={cn(
          "mt-1.5 size-1.5 shrink-0 rounded-full",
          ok ? "bg-success-emphasis" : "bg-amber-500",
        )}
      />
      <div className="min-w-0">
        <span className="font-medium">{label}</span>
        <span className="ml-1.5 break-words text-muted-foreground">{detail}</span>
        {!ok && onClick && (
          <span className="mt-0.5 block text-[11px] font-medium text-primary">去配置 →</span>
        )}
      </div>
    </button>
  );
}

/**
 * 云端模式配置引导：步骤化引导 + 保存并测试连接（未配置时全量展开，已就绪后收成一行）。
 * 导出供回归测试直接渲染（厂商列表非空是曾经的崩溃条件，见 voice-call-screen.test.tsx）。
 */
export function CloudSetupGuide({ configured }: { configured: boolean }) {
  const t = useT();
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ["voicecall-provider-config"],
    queryFn: () => rpcClient.voicecallGetProviderConfig(undefined),
  });
  const cfg = data?.config;
  // 旧版手填的 Key 仅作只读兜底：新配置一律从云厂商取。
  const providersQuery = useQuery({
    queryKey: ["cloud-providers"],
    queryFn: () => rpcClient.cloudProviderList(undefined),
  });
  const providerList = providersQuery.data?.providers ?? [];
  // 实时通话的密钥来自云厂商（与其它功能页一致），页面不再要求手填 Key。
  // 必须声明在 selectedProvider 之前：下面 .find 的回调在本行执行前就会读到它。
  const [providerId, setProviderId] = useState("");
  const selectedProvider = providerList.find((p) => p.id === providerId) ?? null;
  /** 主进程解析出来的 Key（厂商的 Key，或没选厂商时旧版手填的那个）。 */
  const resolvedKey = cfg?.apiKey ?? "";
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [voice, setVoice] = useState("");
  const [showForm, setShowForm] = useState(false);
  useEffect(() => {
    if (!cfg) return;
    setProviderId(cfg.providerId);
    setBaseUrl(cfg.baseUrl);
    setModel(cfg.model);
    setVoice(cfg.voice);
    // 注意：不要在这里按 cfg 变更改 showForm —— 重查（如测试后 invalidate）时会
    // 把用户正在编辑的表单意外收起。是否展开只由用户操作决定。
  }, [cfg]);
  const saveMutation = useMutation({
    mutationFn: (c: {
      providerId?: string;
      apiKey?: string;
      baseUrl?: string;
      model?: string;
      voice?: string;
    }) => rpcClient.voicecallSaveProviderConfig({ provider: "cloud", ...c }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["voicecall-provider-config"] });
      queryClient.invalidateQueries({ queryKey: ["voicecall-preflight"] });
    },
  });
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{
    ok: boolean;
    error?: string;
    latencyMs?: number;
  } | null>(null);

  const saveAndTest = async () => {
    setTestResult(null);
    try {
      await saveMutation.mutateAsync({ providerId, baseUrl, model, voice });
    } catch (e) {
      setTestResult({ ok: false, error: e instanceof Error ? e.message : String(e) });
      return;
    }
    setTesting(true);
    try {
      // 连接测试：主进程按 providerId 解析 Key（webview 不持有明文 key）。
      const res = await rpcClient.voicecallTestRealtime({
        baseUrl,
        model,
        voice,
      });
      setTestResult(res);
      if (res.ok) setShowForm(false);
    } finally {
      setTesting(false);
    }
  };

  const saving = saveMutation.isPending;
  const busy = saving || testing;
  const editing = !configured || showForm;

  return (
    <div className="w-full space-y-2.5 rounded-xl border bg-card p-3 text-xs">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <CloudIcon className="size-4 text-primary" />
          <span className="text-sm font-medium">{t("voicecall.cloudConfig")}</span>
        </div>
        <div className="flex items-center gap-2">
          {configured && !editing && (
            <span className="flex items-center gap-1 text-[11px] text-success-intense">
              <CheckIcon className="size-3.5" />
              {t("voicecall.cloudReady")}
            </span>
          )}
          {configured && (
            <Button
              size="sm"
              variant="outline"
              className="h-7 shrink-0 text-xs"
              onClick={() => setShowForm((v) => !v)}
            >
              {editing ? t("common.cancel") : t("voicecall.cloudEdit")}
            </Button>
          )}
        </div>
      </div>

      {editing ? (
        <>
          <ol className="list-decimal space-y-1 pl-4 text-[11px] leading-5 text-muted-foreground">
            <li>{t("voicecall.guideStep1")}</li>
            <li>{t("voicecall.guideStep2")}</li>
            <li>{t("voicecall.guideStep3")}</li>
          </ol>
          <div className="space-y-1">
            <Label className="text-[11px] text-muted-foreground">
              {t("voicecall.cloudProvider")}
            </Label>
            {/* 只列已启动的厂商：密钥从它取（启动时校验过），页面不再手填 API Key */}
            <Select
              value={providerId || undefined}
              onValueChange={(v) => {
                setProviderId(v);
                const p = providerList.find((x) => x.id === v);
                // 顺手把该厂商的实时对话模型填上（有的话），省一步选择。
                const realtime = p?.models.find((m) => m.id === DEFAULT_REALTIME_MODEL);
                if (realtime) setModel(realtime.id);
              }}
            >
              <SelectTrigger size="sm" className="h-8 text-xs">
                <SelectValue placeholder={t("cloud.pick.vendor")} />
              </SelectTrigger>
              <SelectContent position="popper" align="start" sideOffset={4}>
                {/* 实时接口是 DashScope 专有的：百炼厂商排前面，其它厂商排在后面
                    （自建中转同样可用，只是需要用户自己确认是百炼的 Key）。 */}
                {providerList
                  .filter((p) => p.enabled)
                  .sort(
                    (a, b) =>
                      Number(!/dashscope|aliyuncs/i.test(a.baseUrl)) -
                      Number(!/dashscope|aliyuncs/i.test(b.baseUrl)),
                  )
                  .map((p) => (
                    <SelectItem key={p.id} value={p.id}>
                      <span className="truncate">{p.name}</span>
                    </SelectItem>
                  ))}
              </SelectContent>
            </Select>
            <p className="text-[10px] text-muted-foreground">{t("cloud.where")}</p>
            {!selectedProvider && resolvedKey ? (
              <p className="text-[10px] text-amber-600">{t("voicecall.cloudKeyLegacy")}</p>
            ) : null}
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <Label className="text-[11px] text-muted-foreground">
                {t("voicecall.cloudModel")}
              </Label>
              <Select value={model} onValueChange={setModel}>
                <SelectTrigger size="sm" className="h-8 text-xs">
                  <SelectValue placeholder={t("voicecall.cloudModel")} />
                </SelectTrigger>
                <SelectContent position="popper" align="start" sideOffset={4}>
                  {[
                    ...new Set([
                      ...(selectedProvider?.models.map((m) => m.id) ?? []),
                      ...REALTIME_MODELS,
                    ]),
                  ].map((m) => (
                    <SelectItem key={m} value={m}>
                      <span className="truncate">{m}</span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label className="text-[11px] text-muted-foreground">
                {t("voicecall.cloudVoice")}
              </Label>
              <Input
                value={voice}
                onChange={(e) => setVoice(e.target.value)}
                className="h-8 text-xs"
                placeholder="longanqian"
              />
            </div>
          </div>
          <div className="space-y-1">
            <Label className="text-[11px] text-muted-foreground">
              {t("voicecall.cloudBaseUrl")}
            </Label>
            <Input
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              className="h-8 text-xs"
              placeholder="wss://dashscope.aliyuncs.com/api-ws/v1/realtime"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Button
              size="sm"
              className="h-8 gap-1.5 text-xs"
              disabled={busy}
              onClick={() => void saveAndTest()}
            >
              {busy ? (
                <Loader2Icon className="size-3.5 animate-spin" />
              ) : (
                <ZapIcon className="size-3.5" />
              )}
              {testing ? t("voicecall.cloudTesting") : t("voicecall.cloudSaveAndTest")}
            </Button>
            {testResult && (
              <span
                className={cn(
                  "min-w-0 flex-1 text-[11px] leading-5 break-words",
                  testResult.ok ? "text-success-intense" : "text-destructive",
                )}
              >
                {testResult.ok
                  ? `${t("voicecall.cloudTestOk")}（${testResult.latencyMs ?? "?"}ms）`
                  : `${t("voicecall.cloudTestFail")}：${testResult.error ?? ""}`}
              </span>
            )}
          </div>
        </>
      ) : (
        <p className="text-[11px] leading-5 text-muted-foreground">
          {cfg && cfg.model
            ? `${cfg.model}（${t("voicecall.cloudVoice")} ${cfg.voice}）`
            : t("voicecall.cloudReady")}
        </p>
      )}
    </div>
  );
}

type ConfigureTarget = "model" | "asr" | "tts";

/** ASR / TTS 引导卡共用的「去语音页」入口（唯一的高级配置逃生口）。 */
function useGoVoiceSettings() {
  return () => {
    useChatStore.getState().setActiveConversation(null);
    useChatStore.getState().setActiveMessages([]);
    useAppStore.getState().setActiveApp("voice");
    useRouter.getState().setRoute({ path: "index" });
  };
}

/**
 * 本地模式语音识别安装引导（未就绪时由拨号面板展开）：
 * - 第 1 步 whisper.cpp 引擎（一键安装，约 20MB）；
 * - 第 2 步识别模型列表（预设 6 个，大白话描述 + 体积 + 下载进度，推荐款排最前）。
 * 模型下载完成且引擎就绪时自动写 ASR_MODEL（resolveModelPath 按预设文件名解析），
 * 就绪检测随即变绿；不装引擎直接下模型也允许，等引擎装好再自动启用。
 * 导出供回归测试直接渲染（与 CloudSetupGuide 同款做法）。
 */
export function AsrSetupGuide() {
  const t = useT();
  const queryClient = useQueryClient();

  const { data: modelsData } = useQuery({
    queryKey: ["asr-models"],
    queryFn: () => rpcClient.listAsrModels(),
  });
  const { data: asrStatus } = useQuery({
    queryKey: ["asr-status"],
    queryFn: () => rpcClient.getAsrStatus(),
    refetchInterval: 2500,
  });
  // 推荐的 turbo 排最前（与语音页的模型列表排序一致）；useMemo 稳定引用，
  // 让下方自动启用的 effect 只在列表真正变化时执行。
  const models = useMemo(
    () =>
      [...(modelsData?.models ?? [])].sort(
        (a, b) =>
          Number(b.fileName === DEFAULT_ASR_MODEL_FILE) -
          Number(a.fileName === DEFAULT_ASR_MODEL_FILE),
      ),
    [modelsData],
  );
  const engineInstalled = asrStatus?.engineInstalled ?? false;

  const [engineError, setEngineError] = useState<string | undefined>();
  const installEngine = useMutation({
    mutationFn: () => rpcClient.downloadWhisperEngine(),
    onSuccess: (r) => {
      setEngineError(r.ok ? undefined : r.error);
      queryClient.invalidateQueries({ queryKey: ["asr-status"] });
    },
    onError: (e) => setEngineError(e instanceof Error ? e.message : String(e)),
  });

  const downloadModel = useMutation({
    mutationFn: (m: AsrModelItem) =>
      rpcClient.startModelDownload({
        repo: m.repo,
        fileName: m.fileName,
        category: "asr",
        source: m.source,
      }),
    onSuccess: () => {
      // asr-models 带 installedPath，刷新后 effect 会接管自动启用。
      queryClient.invalidateQueries({ queryKey: ["asr-models"] });
    },
  });

  // 引擎 + 模型都就绪 → 自动设为当前识别模型（此卡片只在完全未就绪时渲染，
  // 所以 installedPath 出现即「刚下载完成」；ref 防止重复写设置）。
  const activated = useRef(new Set<string>());
  useEffect(() => {
    if (!engineInstalled) return;
    for (const m of models) {
      if (activated.current.has(m.id) || !m.installedPath) continue;
      activated.current.add(m.id);
      void rpcClient
        .updateSettings({ settings: { ASR_MODEL: m.fileName } })
        .then(() => queryClient.invalidateQueries({ queryKey: ["voicecall-preflight"] }));
    }
  }, [engineInstalled, models, queryClient]);

  const tasks = useModelDownloadStore((s) => s.tasks);
  const goVoiceSettings = useGoVoiceSettings();

  const rows: SetupModelRow[] = models.map((m) => {
    const task = tasks.find((x) => x.repo === m.repo && x.fileName === m.fileName);
    const downloading = !!task && (task.status === "downloading" || task.status === "queued");
    return {
      id: m.id,
      label: m.label,
      plainDesc: t(`voicecall.asrModel.plain.${m.id}`),
      sizeLabel: formatMb(m.sizeBytes),
      installed: !!m.installedPath,
      recommended: m.fileName === DEFAULT_ASR_MODEL_FILE,
      downloading,
      percent: task?.percent ?? null,
      failed: task?.status === "failed",
      onDownload: () => downloadModel.mutate(m),
    };
  });

  return (
    <div className="w-full space-y-2.5 rounded-xl border bg-card p-3 text-xs">
      <div className="flex items-center gap-2">
        <MicIcon className="size-4 text-primary" />
        <span className="text-sm font-medium">{t("voicecall.asrSetupTitle")}</span>
      </div>
      <p className="text-[11px] leading-5 whitespace-pre-line text-muted-foreground">
        {t("voicecall.asrSetupIntro")}
      </p>

      <EngineSetupSteps
        variant="asr"
        engine={{
          installed: engineInstalled,
          installing: installEngine.isPending,
          error: engineError,
          onInstall: () => installEngine.mutate(),
        }}
        models={rows}
      />

      {/* 远程替代入口 */}
      <button
        type="button"
        className="w-full text-left text-[11px] leading-5 hover:underline"
        onClick={goVoiceSettings}
      >
        <span className="block text-muted-foreground">{t("voicecall.asrSetupRemoteHint")}</span>
        <span className="text-primary">{t("voicecall.asrSetupGoVoice")}</span>
      </button>
    </div>
  );
}

/** 通话逐句合成实际可用的模型，精选展示（通话可用的前提：无需参考音频）。 */
const TTS_CALL_MODEL_IDS = ["qwen3-tts-1.7b-customvoice", "moss-tts-nano-100m"] as const;

/**
 * 本地模式 TTS 升级引导（当前用 Edge/远程时由拨号面板展开——TTS 永远可用，
 * 所以这不是「未就绪」卡，而是「可以更好」卡）：
 * - 三种合成方式通俗对比（本地 / 远程 / Edge，当前那种带徽章）；
 * - 引擎 + 精选模型就地安装（与 ASR 卡共用 EngineSetupSteps；audio.cpp 引擎两卡同源）；
 * - 模型就绪自动 startTtsLocal → preflight 变 local，本卡自动消失。
 * 导出供回归测试直接渲染。
 */
export function TtsUpgradeGuide({ mode }: { mode: "local" | "provider" | "edge" }) {
  const t = useT();
  const queryClient = useQueryClient();

  const { data: ttsModelsData } = useQuery({
    queryKey: ["tts-local-models"],
    queryFn: () => rpcClient.listTtsLocalModels(),
  });
  const { data: ttsStatus } = useQuery({
    queryKey: ["tts-local-status"],
    queryFn: () => rpcClient.getTtsLocalStatus(),
    refetchInterval: 2500,
  });
  const engineInstalled = ttsStatus?.engineInstalled ?? false;

  const [engineError, setEngineError] = useState<string | undefined>();
  const installEngine = useMutation({
    mutationFn: () => rpcClient.downloadTtsLocalEngine(undefined),
    onSuccess: (r) => {
      setEngineError(r.ok ? undefined : r.error);
      queryClient.invalidateQueries({ queryKey: ["tts-local-status"] });
    },
    onError: (e) => setEngineError(e instanceof Error ? e.message : String(e)),
  });

  const downloadModel = useMutation({
    mutationFn: (m: { repoPath: string }) =>
      rpcClient.startModelDownload({
        repo: AUDIOCPP_REPO,
        fileName: m.repoPath,
        category: "tts",
        source: "huggingface",
      }),
    onSuccess: () => {
      // 列表带 downloaded 标记，刷新后 effect 会接管自动启用。
      queryClient.invalidateQueries({ queryKey: ["tts-local-models"] });
    },
  });

  // 引擎 + 模型都就绪 → 自动启动本地合成（写 TTS_LOCAL_ENGINE/TTS_LOCAL_MODEL，
  // preflight 随即变 local，本卡消失）。ref 防止重复调用。
  const activated = useRef(new Set<string>());
  useEffect(() => {
    if (!engineInstalled) return;
    for (const m of ttsModelsData?.models ?? []) {
      if (activated.current.has(m.id) || !m.downloaded) continue;
      activated.current.add(m.id);
      void rpcClient
        .startTtsLocal({ modelId: m.id })
        .then(() => queryClient.invalidateQueries({ queryKey: ["voicecall-preflight"] }));
    }
  }, [engineInstalled, ttsModelsData, queryClient]);

  const tasks = useModelDownloadStore((s) => s.tasks);
  const goVoiceSettings = useGoVoiceSettings();

  // 只展示通话可用的精选（推荐在前），完整目录去语音页。
  const picked = TTS_CALL_MODEL_IDS.map((id) =>
    (ttsModelsData?.models ?? []).find((m) => m.id === id),
  ).filter((m): m is NonNullable<typeof m> => !!m);
  const rows: SetupModelRow[] = picked.map((m) => {
    const task = tasks.find((x) => x.repo === AUDIOCPP_REPO && x.fileName === m.repoPath);
    const downloading = !!task && (task.status === "downloading" || task.status === "queued");
    return {
      id: m.id,
      label: m.name,
      plainDesc: t(`voicecall.ttsModel.plain.${m.id}`),
      sizeLabel: formatMb(Math.round(m.approxSizeGb * 1e9)),
      installed: !!m.downloaded,
      recommended: m.id === "qwen3-tts-1.7b-customvoice",
      downloading,
      percent: task?.percent ?? null,
      failed: task?.status === "failed",
      onDownload: () => downloadModel.mutate({ repoPath: m.repoPath }),
    };
  });

  const modes = ["local", "provider", "edge"] as const;

  return (
    <div className="w-full space-y-2.5 rounded-xl border bg-card p-3 text-xs">
      <div className="flex items-center gap-2">
        <AudioLinesIcon className="size-4 text-primary" />
        <span className="text-sm font-medium">{t("voicecall.ttsUpgradeTitle")}</span>
      </div>

      {/* 三种合成方式通俗对比：当前那种带徽章 */}
      <div className="flex flex-col gap-1">
        {modes.map((m) => (
          <div
            key={m}
            className={cn(
              "flex items-center gap-2 rounded-lg border p-2",
              m === mode ? "border-primary/40 bg-primary/5" : "bg-background/50",
            )}
          >
            {m === "local" ? (
              <CpuIcon className="size-3.5 shrink-0 text-muted-foreground" />
            ) : (
              <CloudIcon className="size-3.5 shrink-0 text-muted-foreground" />
            )}
            <div className="min-w-0 flex-1">
              <span className="font-medium">{t(`voicecall.ttsMode.${m}.name`)}</span>
              <span className="ml-1.5 text-[11px] text-muted-foreground">
                {t(`voicecall.ttsMode.${m}.plain`)}
              </span>
            </div>
            {m === mode && (
              <Badge variant="secondary" className="shrink-0 text-[10px]">
                {t("voicecall.ttsModeCurrent")}
              </Badge>
            )}
          </div>
        ))}
      </div>

      <p className="text-[11px] leading-5 whitespace-pre-line text-muted-foreground">
        {t("voicecall.ttsUpgradeIntro")}
      </p>

      <EngineSetupSteps
        variant="tts"
        engine={{
          installed: engineInstalled,
          installing: installEngine.isPending,
          error: engineError,
          onInstall: () => installEngine.mutate(),
        }}
        models={rows}
      />

      {/* 更多模型 / 音色入口 */}
      <button
        type="button"
        className="w-full text-left text-[11px] leading-5 hover:underline"
        onClick={goVoiceSettings}
      >
        <span className="block text-primary">{t("voicecall.ttsSetupGoVoice")}</span>
      </button>
    </div>
  );
}

function CallMessageBubble({
  message,
  isStreamingMessage,
  masked,
}: {
  message: ChatMessage;
  isStreamingMessage: boolean;
  /** 思考/合成阶段先不把文字摆出来，开口说话时才显示。 */
  masked?: boolean;
}) {
  const t = useT();
  if (message.role === "user") {
    return (
      // data-role="user"：消息定位轨道（message-rail）的收集锚点；call-bubble-user 供高亮动画命中
      <div className="flex justify-end" data-role="user">
        <div className="call-bubble-user max-w-[75%] rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-sm whitespace-pre-wrap text-primary-foreground">
          {message.content}
        </div>
      </div>
    );
  }
  return (
    <div className="flex gap-3">
      <div className="flex size-7 shrink-0 items-center justify-center rounded-full bg-muted">
        <BotIcon className="size-4 text-muted-foreground" />
      </div>
      <div className="max-w-[85%] min-w-0 flex-1">
        <div className="rounded-2xl rounded-tl-md border bg-card px-4 py-2.5">
          {masked ? null : message.content ? (
            <Markdown content={message.content} />
          ) : isStreamingMessage ? (
            <div className="flex items-center gap-2 py-1 text-sm text-muted-foreground">
              <Loader2Icon className="size-3.5 animate-spin" />
              {t("chat.generating")}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

/** 可复制的错误提示：红色圆角框 + 警告图标 + 文本可选中 + 复制按钮。 */
function CopyableError({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-start gap-1.5 rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">
      <AlertTriangleIcon className="mt-0.5 size-3.5 shrink-0" />
      <span className="min-w-0 flex-1 break-words select-all">{text}</span>
      <button
        type="button"
        className="shrink-0 rounded p-0.5 transition-colors hover:bg-destructive/15"
        title={copied ? "已复制" : "复制错误信息"}
        onClick={() => {
          navigator.clipboard
            ?.writeText(text)
            .then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            })
            .catch(() => {});
        }}
      >
        {copied ? <CheckIcon className="size-3.5" /> : <CopyIcon className="size-3.5" />}
      </button>
    </div>
  );
}

export function VoiceCallWindow() {
  const t = useT();
  const queryClient = useQueryClient();
  const { start, hangup } = useVoiceCallEngine();

  const phase = useVoiceCallStore((s) => s.phase);
  const callConversationId = useVoiceCallStore((s) => s.callConversationId);
  const callProvider = useVoiceCallStore((s) => s.provider);
  const liveText = useVoiceCallStore((s) => s.liveText);
  const liveActive = useVoiceCallStore((s) => s.liveActive);
  const micLevel = useVoiceCallStore((s) => s.micLevel);
  const error = useVoiceCallStore((s) => s.error);

  const activeConversationId = useChatStore((s) => s.activeConversationId);
  const activeMessages = useChatStore((s) => s.activeMessages);
  const streaming = useChatStore((s) => s.streaming);

  const { scrollRef, isAtBottom, unreadCount, scrollToBottom, scrollToOffset, onNewContent } =
    useSmartFollow();
  const [elapsed, setElapsed] = useState(0);

  // 通话模式：设置里未存（""）→ 首次进入，展示二选一卡片。
  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const providerSetting = (settingsQuery.data?.settings?.VOICE_CALL_PROVIDER ?? "") as
    | "local"
    | "cloud"
    | "";
  const provider = providerSetting === "cloud" ? "cloud" : "local";
  const providerMutation = useMutation({
    mutationFn: (v: "local" | "cloud") =>
      rpcClient.updateSettings({ settings: { VOICE_CALL_PROVIDER: v } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["settings"] }),
  });

  const inCall = callConversationId != null && phase !== "idle" && phase !== "error";
  const conversationId = callConversationId ?? activeConversationId;

  // 通话时长
  useEffect(() => {
    if (!inCall) {
      setElapsed(0);
      return;
    }
    const startedAt = Date.now();
    const timer = window.setInterval(
      () => setElapsed(Math.round((Date.now() - startedAt) / 1000)),
      1000,
    );
    return () => clearInterval(timer);
  }, [inCall]);

  // 会话消息（当前通话 / 历史通话记录）
  const convQuery = useQuery({
    queryKey: ["conversation", conversationId],
    queryFn: () => rpcClient.getConversation({ id: conversationId! }),
    enabled: conversationId != null,
  });

  useEffect(() => {
    useChatStore.getState().setStreaming(false);
    if (convQuery.data) {
      useChatStore.getState().setActiveMessages(convQuery.data.messages);
    }
  }, [conversationId, convQuery.data]);

  // 智能跟随：新消息到来时决定是否滚动
  const lastMsgContent = activeMessages[activeMessages.length - 1]?.content;
  useEffect(() => {
    onNewContent();
  }, [activeMessages.length, lastMsgContent, onNewContent]);

  const preflightQuery = useQuery({
    queryKey: ["voicecall-preflight"],
    queryFn: () => rpcClient.voicecallPreflight(),
  });

  // 未在通话且没有可展示的内容（新通话 / 全新会话）→ 拨号面板
  const showDial = !inCall && (activeConversationId == null || activeMessages.length === 0);

  const lastMessageId = activeMessages[activeMessages.length - 1]?.id;

  // 就绪检测缺项时「去配置」：模型 → 设置页「模型云服务」（与各功能页「配置云厂商」
  // 同一个落点）；ASR/TTS → 不跳页，就地滚动到下方的安装/升级引导卡并短暂高亮
  // （引导卡本页就有，跳走反而丢上下文——用户反馈原话「为什么是跳转语言界面」）。
  const [guideHighlight, setGuideHighlight] = useState<"asr" | "tts" | null>(null);
  const asrGuideRef = useRef<HTMLDivElement>(null);
  const ttsGuideRef = useRef<HTMLDivElement>(null);
  const handleConfigure = (target: ConfigureTarget) => {
    const { setRoute } = useRouter.getState();
    if (target === "model") {
      setRoute({ path: "settings", tab: "network" });
      return;
    }
    const ref = target === "asr" ? asrGuideRef : ttsGuideRef;
    ref.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    setGuideHighlight(target);
    window.setTimeout(() => setGuideHighlight((cur) => (cur === target ? null : cur)), 1800);
  };

  // 云端被选中但还没保存可用的 API Key：禁用拨号键，先引导完成配置。
  const preflight = preflightQuery.data;
  const cloudUnready = provider === "cloud" && preflight?.provider.cloudConfigured !== true;

  return (
    <div className="flex h-full min-h-0">
      {/* 左侧：通话配置面板（与生图页同款布局） */}
      <aside className="relative w-[var(--app-aside-w-user,340px)] shrink-0 overflow-y-auto border-r p-4">
        <AppAsideResizer />
        <div className="flex flex-col gap-5">
          {/* 通话模式切换 */}
          <div>
            <Label className="mb-1.5 block text-xs">{t("voicecall.providerTitle")}</Label>
            <div className="flex overflow-hidden rounded-lg border">
              {(["local", "cloud"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => providerMutation.mutate(m)}
                  className={cn(
                    "flex flex-1 items-center justify-center gap-1.5 px-2 py-1.5 text-xs transition-colors",
                    provider === m
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:bg-muted hover:text-foreground",
                  )}
                >
                  {m === "local" ? (
                    <CpuIcon className="size-3.5" />
                  ) : (
                    <CloudIcon className="size-3.5" />
                  )}
                  {m === "local" ? t("voicecall.providerLocal") : t("voicecall.providerCloud")}
                </button>
              ))}
            </div>
            <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
              {providerSetting === ""
                ? t("voicecall.providerFirstHint")
                : provider === "local"
                  ? t("voicecall.providerLocalDesc")
                  : t("voicecall.providerCloudDesc")}
            </p>
          </div>

          {/* 云端模式配置引导 */}
          {provider === "cloud" && (
            <CloudSetupGuide configured={preflight?.provider.cloudConfigured === true} />
          )}

          {/* 就绪检测 */}
          {preflight && (
            <div className="flex flex-col gap-2 rounded-lg border bg-card p-3 text-xs">
              <PreflightRow
                ok={provider === "cloud" ? preflight.provider.cloudConfigured : true}
                label={t("voicecall.pfProvider")}
                detail={preflight.provider.detail}
              />
              {/* 云端 Realtime 是端到端语音到语音，不依赖本地聊天模型 / ASR / TTS，只显示云端配置状态。 */}
              {provider !== "cloud" && (
                <>
                  <PreflightRow
                    ok={preflight.model.available}
                    label={t("voicecall.pfModel")}
                    detail={preflight.model.detail}
                    onClick={() => handleConfigure("model")}
                  />
                  <PreflightRow
                    ok={preflight.asr.available}
                    label={t("voicecall.pfAsr")}
                    detail={preflight.asr.detail}
                    onClick={() => handleConfigure("asr")}
                  />
                  <PreflightRow
                    ok={preflight.tts.available}
                    label={t("voicecall.pfTts")}
                    detail={preflight.tts.detail}
                    onClick={() => handleConfigure("tts")}
                  />
                </>
              )}
            </div>
          )}

          {/* 本地模式 ASR 未就绪：引擎 + 模型的一键安装引导（就地装好，不必跳页）。
              ref 供就绪检测「去配置」滚动定位；高亮 1.8s 提示落点。 */}
          {provider !== "cloud" && preflight && !preflight.asr.available && (
            <div
              ref={asrGuideRef}
              className={cn(
                "rounded-xl transition-shadow",
                guideHighlight === "asr" &&
                  "ring-2 ring-primary ring-offset-2 ring-offset-background",
              )}
            >
              <AsrSetupGuide />
            </div>
          )}

          {/* 本地模式 TTS 未走本地（Edge/远程也能用）：通俗对比 + 就地升级引导。
              ASR 卡与 TTS 卡共用同一 EngineSetupSteps；audio.cpp 引擎两卡同源，装一次两边绿。 */}
          {provider !== "cloud" && preflight?.tts.mode && preflight.tts.mode !== "local" && (
            <div
              ref={ttsGuideRef}
              className={cn(
                "rounded-xl transition-shadow",
                guideHighlight === "tts" &&
                  "ring-2 ring-primary ring-offset-2 ring-offset-background",
              )}
            >
              <TtsUpgradeGuide mode={preflight.tts.mode} />
            </div>
          )}

          {phase === "error" && error && <CopyableError text={error} />}

          {/* 开始通话 */}
          <Button
            size="lg"
            className="w-full"
            disabled={phase === "starting" || cloudUnready}
            onClick={() => void start(activeConversationId, provider)}
          >
            {phase === "starting" ? (
              <Loader2Icon data-icon="inline-start" className="animate-spin" />
            ) : (
              <PhoneIcon data-icon="inline-start" />
            )}
            {t("voicecall.start")}
          </Button>
          {cloudUnready && (
            <p className="text-center text-[10px] text-amber-600/80 dark:text-amber-400/80">
              {t("voicecall.cloudNeedSetup")}
            </p>
          )}
        </div>
      </aside>

      {/* 右侧：通话区 */}
      <main className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* 顶栏：通话状态 */}
        {inCall && (
          <header className="electrobun-webkit-app-region-drag flex shrink-0 items-center gap-2.5 border-b px-4 py-2.5">
            <CallStatusChip phase={phase} elapsed={elapsed} />
            <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] text-muted-foreground">
              {callProvider === "cloud"
                ? t("voicecall.providerCloud")
                : t("voicecall.providerLocal")}
            </span>
          </header>
        )}

        {/* 通话内容 / 空状态。relative 包裹层：消息定位轨道挂在框内左缘，
            不能放进滚动容器（absolute 子元素会随内容滚走）。 */}
        <div className="relative min-h-0 flex-1">
          <div className="h-full overflow-y-auto" ref={scrollRef}>
          {/* 云端拨号中：先亮起语音球等待接通（GPT-4o 风格） */}
          {phase === "starting" && callProvider === "cloud" ? (
            <RealtimeScene phase={phase} liveText={liveText} micLevel={micLevel} />
          ) : showDial ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
              <div className="flex size-20 items-center justify-center rounded-2xl bg-primary/15">
                <PhoneIcon className="size-9 text-primary" />
              </div>
              <p className="text-lg font-medium">{t("voicecall.title")}</p>
              <p className="max-w-xs text-sm whitespace-pre-line text-muted-foreground">
                {t("voicecall.hint")}
              </p>
              <p className="text-xs text-muted-foreground">{t("voicecall.tapToCall")}</p>
            </div>
          ) : inCall && callProvider === "cloud" ? (
            <RealtimeScene phase={phase} liveText={liveText} micLevel={micLevel} />
          ) : convQuery.isLoading ? (
            <div className="flex h-full items-center justify-center">
              <Loader2Icon className="size-5 animate-spin text-muted-foreground" />
            </div>
          ) : (
            <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-6 py-6">
              {activeMessages.map((m) => {
                const isLastStreaming = streaming && m.id === lastMessageId;
                return (
                  <CallMessageBubble
                    key={m.id}
                    message={m}
                    isStreamingMessage={isLastStreaming}
                    masked={isLastStreaming && phase === "thinking"}
                  />
                );
              })}
              {inCall && activeMessages.length === 0 && (
                <div className="flex flex-col items-center gap-2 py-16 text-sm text-muted-foreground">
                  <SparklesIcon className="size-5" />
                  <span>{t("voicecall.talkToStart")}</span>
                  <span className="text-xs">{t("voicecall.interruptHint")}</span>
                </div>
              )}
            </div>
          )}
          </div>
          <MessageRail scrollRef={scrollRef} scrollToOffset={scrollToOffset} />
        </div>

        {/* 回到底部按钮 */}
        {!isAtBottom && (
          <button
            onClick={scrollToBottom}
            className="absolute bottom-24 left-1/2 z-10 flex -translate-x-1/2 items-center gap-1.5 rounded-full bg-background/80 px-3 py-1.5 text-xs shadow-lg backdrop-blur transition-opacity hover:bg-background"
          >
            <ChevronDownIcon className="size-3.5" />
            {t("agent.scrollBottom")}
            {unreadCount > 0 && (
              <span className="ml-0.5 rounded-full bg-primary px-1.5 py-0.5 text-[10px] leading-none text-primary-foreground">
                {unreadCount}
              </span>
            )}
          </button>
        )}

        {/* 实时字幕：正在说的话，随 ASR 增量更新（云端模式由 RealtimeScene 展示） */}
        {inCall && callProvider !== "cloud" && liveActive && (
          <div className="shrink-0 border-t bg-muted/30 px-6 py-2.5">
            <div className="mx-auto flex max-w-3xl items-start gap-2 text-sm">
              <span className="mt-0.5 shrink-0 rounded-full bg-primary/10 px-2 py-0.5 text-[11px] text-primary">
                {t("voicecall.live")}
              </span>
              <span className="min-w-0 flex-1 text-muted-foreground">
                {liveText || "…"}
                <span className="animate-pulse">▍</span>
              </span>
            </div>
          </div>
        )}

        {/* 底部控制条：挂断 / 继续通话 */}
        <footer className="shrink-0 border-t bg-gradient-to-t from-muted/40 to-transparent p-4">
          <div className="mx-auto flex max-w-3xl items-center justify-center gap-4">
            {inCall ? (
              <>
                <div className="flex w-40 items-center justify-end gap-3">
                  <span className="text-xs text-muted-foreground">
                    {t(`voicecall.status.${phase}`)}
                  </span>
                  <MicLevelBar level={micLevel} />
                </div>
                <Button
                  size="icon"
                  variant="destructive"
                  onClick={() => void hangup()}
                  className="flex size-14 items-center justify-center rounded-full"
                  tooltip={t("voicecall.hangup")}
                >
                  <PhoneOffIcon className="size-5" />
                </Button>
                <div className="w-40" />
              </>
            ) : (
              activeConversationId != null &&
              activeMessages.length > 0 && (
                <Button
                  size="lg"
                  className="gap-2 rounded-full px-6"
                  onClick={() => void start(activeConversationId, provider)}
                >
                  <PhoneIcon className="size-4" />
                  {t("voicecall.resume")}
                </Button>
              )
            )}
          </div>
        </footer>
      </main>
    </div>
  );
}
