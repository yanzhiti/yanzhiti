import { useEffect, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AudioLinesIcon,
  EyeIcon,
  FolderIcon,
  ImageIcon,
  LanguagesIcon,
  MicIcon,
  MessageSquareIcon,
  PhoneCallIcon,
  ScanTextIcon,
  SparklesIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { CloudModelSelect } from "@components/cloud-model-select";
import { ENGINE_SHORT_NAMES } from "@/shared/engines";
import type { CloudModelType } from "@/shared/cloud-providers";
import { modelNameFromRef } from "@/shared/modelscope";
import { DEFAULT_REALTIME_MODEL, REALTIME_MODELS } from "@/shared/realtime-voice";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@ui/select";
import { Spinner } from "@ui/spinner";
import { useT } from "@stores/ui-lang";

/**
 * 「默认模型」面板：按使用场景分组的卡片网格。每张卡片统一为
 * 「本地 / 云端」模式切换 + 对应选择器：
 * - 语言 / 翻译：本地列出已安装模型（选中后自动拉起推理服务），云端走
 *   「厂商 → 模型」，语言模型仍由 selectChatModel 负责激活厂商；
 * - 语音通话：本地走语音页管线，云端用 Realtime 专用模型清单；
 * - TTS / ASR / 生图 / OCR / 视觉 / 自进化：本地清空云端键、回落到各自
 *   功能页配置的本地引擎，云端走 CloudModelSelect。
 * 所有改动即时保存；地址与密钥始终只在「模型云服务」维护。
 */

type LocalOption = {
  value: string;
  modelRef?: string;
  label: string;
  detail?: string;
  isActive?: boolean;
  engine?: keyof typeof ENGINE_SHORT_NAMES;
  isDir?: boolean;
  state?: string;
};

type LocalChoice = { value: string; modelRef: string; needsStart: boolean };

type ChatOption = LocalOption & { type: "local" | "api"; isActive: boolean };

/** Windows（盘符）与 POSIX 路径都算本地加载目标；HF repo id 不算。 */
export function isLocalPath(value: string): boolean {
  return /^([A-Za-z]:[\\/]|\/)/.test(value);
}

function ModeTabs<T extends string>({
  value,
  options,
  onChange,
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
}) {
  return (
    <div className="flex w-fit gap-0.5 rounded-lg bg-muted/70 p-0.5" role="tablist">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          role="tab"
          aria-selected={value === option.value}
          data-mode={option.value}
          onClick={() => onChange(option.value)}
          className={
            value === option.value
              ? "rounded-md bg-background px-2.5 py-1 text-[11px] font-medium text-foreground shadow-sm"
              : "rounded-md px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-background/60"
          }
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

/** 场景卡片外壳：标题 / 模式切换 / 模式对应的控件。 */
function ScenarioCard<T extends string>({
  id,
  title,
  desc,
  icon,
  modes,
  mode,
  onModeChange,
  children,
  footer,
}: {
  id: string;
  title: string;
  desc: string;
  icon: ReactNode;
  modes: { value: T; label: string }[];
  mode: T;
  onModeChange: (mode: T) => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <div data-card={id} className="flex flex-col gap-2.5 rounded-xl border bg-card p-4 shadow-sm">
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 text-muted-foreground">{icon}</span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium">{title}</p>
          <p className="mt-0.5 text-[11px] leading-snug text-muted-foreground">{desc}</p>
        </div>
      </div>
      <ModeTabs value={mode} options={modes} onChange={onModeChange} />
      {children}
      {footer && <p className="text-[10px] leading-snug text-muted-foreground">{footer}</p>}
    </div>
  );
}

/** 无模式切换的简单卡片（音频同传这类独立配置块）。 */
function ConfigCard({
  title,
  desc,
  icon,
  children,
}: {
  title: string;
  desc: string;
  icon: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-2.5 rounded-xl border bg-card p-4 shadow-sm">
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 text-muted-foreground">{icon}</span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium">{title}</p>
          <p className="mt-0.5 text-[11px] leading-snug text-muted-foreground">{desc}</p>
        </div>
      </div>
      {children}
    </div>
  );
}

/** 本地模型下拉（语言 / 翻译共用）：可搜索，标注未启动与引擎。 */
function LocalModelSelect({
  options,
  value,
  fallbackLabel,
  showFollow,
  onChange,
}: {
  options: LocalOption[];
  value: string;
  fallbackLabel: string;
  showFollow?: boolean;
  onChange: (choice: LocalChoice | null) => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const needle = query.trim().toLowerCase();
  const matches = (o: LocalOption) =>
    !needle || o.label.toLowerCase().includes(needle) || (o.detail ?? "").toLowerCase().includes(needle);
  const filtered = options.filter(matches);
  const currentOption = options.find((o) => o.value === value);
  const selectValue =
    value === "__follow__" || value === "__model__" ? value : (currentOption?.value ?? "__model__");
  const label = currentOption?.label ?? fallbackLabel;

  return (
    <Select
      value={selectValue}
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) setQuery("");
      }}
      onValueChange={(next) => {
        setOpen(false);
        if (next === "__follow__") {
          onChange(null);
          return;
        }
        const option = options.find((o) => o.value === next);
        if (!option) return;
        onChange({
          value: option.value,
          modelRef: option.modelRef ?? option.value,
          needsStart: option.state === "stopped",
        });
      }}
    >
      <SelectTrigger size="sm" className="h-9 min-w-0 flex-1 text-xs">
        <SelectValue placeholder={t("defaults.notSet")} />
      </SelectTrigger>
      <SelectContent
        position="popper"
        sideOffset={6}
        className="w-[30rem] max-w-[min(30rem,90vw)]"
      >
        <div
          className="sticky top-0 z-10 bg-popover p-1.5 pb-1"
          onKeyDown={(e) => e.stopPropagation()}
        >
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                setOpen(false);
              }
            }}
            placeholder={t("chat.modelSearch")}
            autoFocus
            className="h-7 text-xs"
          />
        </div>
        {showFollow && (
          <SelectGroup>
            <SelectItem value="__follow__">
              <span className="truncate">{t("defaults.translateFollow")}</span>
              {value === "__follow__" && (
                <span className="truncate text-[10px] text-muted-foreground/70">
                  {t("defaults.current")}
                </span>
              )}
            </SelectItem>
          </SelectGroup>
        )}
        {value !== "__follow__" && !currentOption && (
          <SelectGroup>
            <SelectItem value="__model__">
              <span className="truncate">{label}</span>
              <span className="truncate text-[10px] text-muted-foreground/70">
                {t("defaults.current")}
              </span>
            </SelectItem>
          </SelectGroup>
        )}
        {filtered.length > 0 && (
          <SelectGroup>
            <SelectLabel>{t("chat.modelLocal")}</SelectLabel>
            {filtered.map((o) => (
              <SelectItem key={o.value} value={o.value}>
                <span className="flex min-w-0 flex-1 items-center gap-1.5">
                  {o.isDir && <FolderIcon className="size-3 shrink-0 text-muted-foreground/60" />}
                  <span className="truncate">{o.label}</span>
                </span>
                <span className="flex shrink-0 items-center gap-1.5">
                  {o.state === "stopped" && (
                    <span className="rounded-full bg-muted px-1.5 text-[9px] leading-4 text-muted-foreground">
                      {t("models.notStarted")}
                    </span>
                  )}
                  {o.engine && (
                    <span className="rounded-sm bg-muted px-1 text-[9px] leading-4 text-muted-foreground">
                      {ENGINE_SHORT_NAMES[o.engine]}
                    </span>
                  )}
                  {o.detail && (
                    <span className="max-w-44 truncate text-[10px] text-muted-foreground/70">
                      {o.detail}
                    </span>
                  )}
                </span>
              </SelectItem>
            ))}
          </SelectGroup>
        )}
        {options.length === 0 && (
          <div className="px-2 py-3 text-center text-xs text-muted-foreground">
            {t("chat.modelEmpty")}
          </div>
        )}
        {options.length > 0 && filtered.length === 0 && (
          <div className="px-2 py-3 text-center text-xs text-muted-foreground">
            {t("chat.modelNoMatch")}
          </div>
        )}
      </SelectContent>
    </Select>
  );
}

function useChatModelOptions(): ChatOption[] {
  const modelsQuery = useQuery({
    queryKey: ["chat-models"],
    queryFn: () => rpcClient.listChatModels(undefined),
  });
  const rawOptions = modelsQuery.data?.models;
  // 后端异常时 models 可能不是数组：类型错了也不能让整页崩。
  return (Array.isArray(rawOptions) ? rawOptions : []) as ChatOption[];
}

/** 语言模型：本地 / 云端两套选择，云端选择会激活对应厂商。 */
function ChatModelCard() {
  const t = useT();
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<"local" | "cloud">("local");
  const [pending, setPending] = useState(false);
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const options = useChatModelOptions();

  const s = data?.settings;
  const derived: "local" | "cloud" = s?.SERVER_MODE === "remote" ? "cloud" : "local";
  useEffect(() => setMode(derived), [derived]);

  const chatModel = s?.CHAT_MODEL ?? "";
  const apiModel = s?.VLLM_MODEL_NAME ?? "";
  const activePath = s?.LOCAL_MODEL_PATH ?? "";
  const currentLocal = options.find((o) => o.type === "local" && o.isActive);
  const localValue = currentLocal?.value ?? (activePath || chatModel);
  const cloudProviderId = s?.CLOUD_PROVIDER ?? "";
  // 云端模式下 CHAT_MODEL 可能还留着上一个本地模型名 / 路径，不能拿它当云端模型。
  const activeApi = options.find((o) => o.type === "api" && o.isActive);
  const cloudModel = apiModel || activeApi?.value || "";

  const invalidate = () => {
    for (const key of ["settings", "chat-models", "installed-models", "server-status", "cloud-providers"]) {
      void queryClient.invalidateQueries({ queryKey: [key] });
    }
  };

  const localMutation = useMutation({
    mutationFn: (choice: LocalChoice) =>
      rpcClient.selectChatModel({ type: "local", value: choice.value }),
    onSettled: () => setPending(false),
    onSuccess: async (res, choice) => {
      invalidate();
      // 兑现文案「选择本地模型会自动启动推理服务」：needsStart 表示选了未启动的
      // 本地模型（selectChatModel 只记设置不拉进程）。启动在后台进行。
      if (res.ok && res.needsStart && isLocalPath(choice.value)) {
        await rpcClient.startServedModel({ path: choice.value });
        void queryClient.invalidateQueries({ queryKey: ["served-models"] });
        invalidate();
      }
    },
  });

  const cloudMutation = useMutation({
    mutationFn: (choice: { providerId: string; model: string }) =>
      rpcClient.selectChatModel({ type: "api", value: choice.model, providerId: choice.providerId }),
    onSettled: () => setPending(false),
    onSuccess: invalidate,
  });

  const modes = [
    { value: "local" as const, label: t("defaults.modeLocal") },
    { value: "cloud" as const, label: t("defaults.modeCloud") },
  ];

  return (
    <ScenarioCard
      id="chat"
      title={t("defaults.chat")}
      desc={t("defaults.chatDesc")}
      icon={<MessageSquareIcon className="size-4" />}
      modes={modes}
      mode={mode}
      onModeChange={setMode}
      footer={t("cloud.where")}
    >
      {mode === "local" ? (
        <LocalModelSelect
          options={options.filter((o) => o.type === "local")}
          value={localValue}
          fallbackLabel={modelNameFromRef(localValue)}
          onChange={(choice) => {
            if (!choice || choice.value === localValue) return;
            setPending(true);
            localMutation.mutate(choice);
          }}
        />
      ) : (
        <div className="flex flex-col gap-2">
          <CloudModelSelect
            kind="chat"
            providerId={cloudProviderId}
            model={cloudModel}
            size="sm"
            onChange={(choice) => {
              if (!choice.providerId || !choice.model) return;
              setPending(true);
              cloudMutation.mutate(choice);
            }}
          />
          <p className="text-[10px] leading-snug text-muted-foreground">
            {t("defaults.chatCloudHint")}
          </p>
        </div>
      )}
      {pending && (
        <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
          <Spinner className="size-3" /> {t("defaults.switching")}
        </p>
      )}
      {(localMutation.isError || cloudMutation.isError) && (
        <p className="text-[11px] text-destructive">
          {String(localMutation.error ?? cloudMutation.error)}
        </p>
      )}
    </ScenarioCard>
  );
}

/** 翻译模型：本地专用实例 / 云端专用模型 / 跟随语言模型。 */
function TranslateModelCard() {
  const t = useT();
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<"local" | "cloud" | "follow">("follow");
  const [pending, setPending] = useState(false);
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const options = useChatModelOptions();

  const s = data?.settings;
  const translateRef = s?.TRANSLATE_MODEL_REF ?? "";
  const providerId = s?.TRANSLATE_PROVIDER_ID ?? "";
  const cloudModel = s?.TRANSLATE_MODEL ?? "";
  const derived: "local" | "cloud" | "follow" = translateRef
    ? "local"
    : providerId && cloudModel
      ? "cloud"
      : "follow";
  useEffect(() => setMode(derived), [derived]);

  const localOptions = options.filter((o) => o.type === "local");
  const currentOption = localOptions.find((o) => o.modelRef === translateRef);
  const localValue = currentOption?.value ?? (translateRef || "__follow__");

  const saveSettings = useMutation({
    mutationFn: (patch: Record<string, string>) =>
      rpcClient.updateSettings({ settings: { ...patch, TRANSLATION_ENGINE: "model" } }),
    onSuccess: () => {
      for (const key of ["settings", "cloud-providers"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
    },
  });

  const localMutation = useMutation({
    mutationFn: async (choice: LocalChoice) => {
      await rpcClient.updateSettings({
        settings: {
          TRANSLATE_MODEL_REF: choice.modelRef,
          TRANSLATE_PROVIDER_ID: "",
          TRANSLATE_MODEL: "",
          TRANSLATION_ENGINE: "model",
        },
      });
      // 兑现文案「自动启动推理服务」：没启动的模型后台拉起（不抢对话的活动实例）。
      if (choice.needsStart && choice.modelRef) {
        await rpcClient.startServedModel({ path: choice.modelRef });
      }
    },
    onSettled: () => setPending(false),
    onSuccess: () => {
      for (const key of ["settings", "chat-models", "served-models", "server-status"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
    },
  });

  const modes = [
    { value: "follow" as const, label: t("defaults.modeFollow") },
    { value: "local" as const, label: t("defaults.modeLocal") },
    { value: "cloud" as const, label: t("defaults.modeCloud") },
  ];

  return (
    <ScenarioCard
      id="translate"
      title={t("defaults.translate")}
      desc={t("defaults.translateDesc")}
      icon={<LanguagesIcon className="size-4" />}
      modes={modes}
      mode={mode}
      onModeChange={(next) => {
        if (next === mode) return;
        setMode(next);
        // 本地 / 云端都是"还没选模型"的过渡态：此时不能改设置键，否则派生模式
        // 会立刻把刚点的标签弹回去。互斥键在具体模型选定时才清（见两个 mutation）。
        if (next === "follow") {
          saveSettings.mutate({
            TRANSLATE_MODEL_REF: "",
            TRANSLATE_PROVIDER_ID: "",
            TRANSLATE_MODEL: "",
          });
        }
      }}
    >
      {mode === "local" ? (
        <LocalModelSelect
          options={localOptions}
          value={localValue}
          fallbackLabel={modelNameFromRef(translateRef)}
          showFollow
          onChange={(choice) => {
            if (!choice) {
              setMode("follow");
              saveSettings.mutate({
                TRANSLATE_MODEL_REF: "",
                TRANSLATE_PROVIDER_ID: "",
                TRANSLATE_MODEL: "",
              });
              return;
            }
            if (choice.modelRef === translateRef) return;
            setPending(true);
            localMutation.mutate(choice);
          }}
        />
      ) : mode === "cloud" ? (
        <div className="flex flex-col gap-2">
          <CloudModelSelect
            kind="chat"
            providerId={providerId}
            model={cloudModel}
            size="sm"
            onChange={(choice) => {
              if (!choice.providerId || !choice.model) return;
              saveSettings.mutate({
                TRANSLATE_MODEL_REF: "",
                TRANSLATE_PROVIDER_ID: choice.providerId,
                TRANSLATE_MODEL: choice.model,
              });
            }}
          />
          <p className="text-[10px] leading-snug text-muted-foreground">
            {t("defaults.translateCloudHint")}
          </p>
        </div>
      ) : (
        <p className="text-[11px] leading-snug text-muted-foreground">
          {t("defaults.translateFollow")}
        </p>
      )}
      {pending && (
        <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
          <Spinner className="size-3" /> {t("defaults.switching")}
        </p>
      )}
      {(saveSettings.isError || localMutation.isError) && (
        <p className="text-[11px] text-destructive">
          {String(localMutation.error ?? saveSettings.error)}
        </p>
      )}
    </ScenarioCard>
  );
}

/** 语音通话：本地语音管线 / 云端 Realtime 模型（DashScope 等）。 */
function VoiceCallCard() {
  const t = useT();
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const { data: providersData } = useQuery({
    queryKey: ["cloud-providers"],
    queryFn: () => rpcClient.cloudProviderList(undefined),
  });
  const s = data?.settings;
  const mode: "local" | "cloud" = s?.VOICE_CALL_PROVIDER === "cloud" ? "cloud" : "local";
  const providerId = s?.VOICE_CALL_REALTIME_PROVIDER_ID ?? "";
  const model = s?.VOICE_CALL_REALTIME_MODEL ?? "";
  const providers = (providersData?.providers ?? []).filter((p) => p.enabled);
  const selectedProvider = providers.find((p) => p.id === providerId);
  const modelOptions = [
    ...new Set([
      ...REALTIME_MODELS,
      ...(selectedProvider?.models.map((m) => m.id) ?? []),
      ...(model ? [model] : []),
    ]),
  ];

  const save = useMutation({
    mutationFn: (patch: Record<string, string>) =>
      rpcClient.updateSettings({ settings: patch }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["settings"] }),
  });

  const modes = [
    { value: "local" as const, label: t("defaults.modeLocal") },
    { value: "cloud" as const, label: t("defaults.modeCloud") },
  ];

  return (
    <ScenarioCard
      id="voiceCall"
      title={t("defaults.voiceCall")}
      desc={t("defaults.voiceCallDesc")}
      icon={<PhoneCallIcon className="size-4" />}
      modes={modes}
      mode={mode}
      onModeChange={(next) => {
        if (next === mode) return;
        save.mutate({
          VOICE_CALL_PROVIDER: next,
          ...(next === "cloud" && !model
            ? { VOICE_CALL_REALTIME_MODEL: DEFAULT_REALTIME_MODEL }
            : {}),
        });
      }}
      footer={t("cloud.where")}
    >
      {mode === "local" ? (
        <p className="min-h-8 text-[11px] leading-snug text-muted-foreground">
          {t("defaults.callLocalHint")}
        </p>
      ) : (
        <div className="flex flex-col gap-2">
          <Select
            value={providerId || undefined}
            onValueChange={(next) => save.mutate({ VOICE_CALL_REALTIME_PROVIDER_ID: next })}
          >
            <SelectTrigger size="sm" className="h-8 w-full text-xs">
              <SelectValue placeholder={t("cloud.pick.vendor")} />
            </SelectTrigger>
            <SelectContent position="popper" sideOffset={6} className="w-[22rem] max-w-[min(22rem,90vw)]">
              {providers.length === 0 && (
                <div className="px-2 py-3 text-center text-xs text-muted-foreground">
                  {t("cloud.pick.noModels")}
                </div>
              )}
              {providers.map((p) => (
                <SelectItem key={p.id} value={p.id}>
                  <span className="truncate">{p.name}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={model || DEFAULT_REALTIME_MODEL}
            onValueChange={(next) =>
              save.mutate({
                VOICE_CALL_PROVIDER: "cloud",
                VOICE_CALL_REALTIME_MODEL: next,
              })
            }
          >
            <SelectTrigger size="sm" className="h-8 w-full text-xs">
              <SelectValue placeholder={t("cloud.pick.model")} />
            </SelectTrigger>
            <SelectContent position="popper" sideOffset={6} className="w-[24rem] max-w-[min(24rem,90vw)]">
              {modelOptions.map((m) => (
                <SelectItem key={m} value={m}>
                  <span className="font-mono text-xs">{m}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="text-[10px] leading-snug text-muted-foreground">{t("defaults.callCloudHint")}</p>
        </div>
      )}
      {save.isError && <p className="text-[11px] text-destructive">{String(save.error)}</p>}
    </ScenarioCard>
  );
}

/**
 * 模态场景通用卡片：本地 = 清掉云端键回落到功能页的本地引擎；
 * 云端 = 厂商 → 模型两级选择。视觉子模块额外有「自动」模式。
 */
function CloudScenarioCard({
  id,
  title,
  desc,
  icon,
  kind,
  providerKey,
  modelKey,
  localHint,
  autoHint,
  localModelInput,
  backend,
}: {
  id: string;
  title: string;
  desc: string;
  icon: ReactNode;
  kind: CloudModelType;
  providerKey: string;
  modelKey: string;
  localHint: string;
  autoHint?: string;
  localModelInput?: boolean;
  /** 后端切换键（目前只有生图：IMG_BACKEND 决定本地 / API 引擎）。 */
  backend?: {
    key: string;
    cloudValue: string;
    localValue: string;
    inferLocal?: (settings: Record<string, string> | undefined) => string | undefined;
  };
}) {
  const t = useT();
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const s = data?.settings;
  const savedProviderId = (s?.[providerKey as keyof typeof s] as string | undefined) ?? "";
  const savedModel = (s?.[modelKey as keyof typeof s] as string | undefined) ?? "";
  const cloudActive = !!savedProviderId && !!savedModel;

  type Mode = "local" | "cloud" | "auto";
  const derived: Mode = cloudActive ? "cloud" : autoHint ? (savedModel ? "local" : "auto") : "local";
  const [mode, setMode] = useState<Mode>(derived);
  useEffect(() => setMode(derived), [derived]);
  const [localModel, setLocalModel] = useState(savedModel);
  useEffect(() => setLocalModel(savedModel), [savedModel]);

  // 生图这类有独立引擎开关的场景：记住切云端之前的本地后端，切回来时还原。
  const currentBackend = backend
    ? ((s?.[backend.key as keyof typeof s] as string | undefined) ?? "")
    : "";
  const lastLocalBackend = useRef("");
  useEffect(() => {
    if (backend && currentBackend && currentBackend !== backend.cloudValue) {
      lastLocalBackend.current = currentBackend;
    }
  }, [backend?.key, backend?.cloudValue, currentBackend]);

  const save = useMutation({
    mutationFn: (patch: Record<string, string>) => rpcClient.updateSettings({ settings: patch }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      void queryClient.invalidateQueries({ queryKey: ["cloud-providers"] });
    },
  });

  const modes: { value: Mode; label: string }[] = autoHint
    ? [
        { value: "auto", label: t("defaults.modeAuto") },
        { value: "local", label: t("defaults.modeLocal") },
        { value: "cloud", label: t("defaults.modeCloud") },
      ]
    : [
        { value: "local", label: t("defaults.modeLocal") },
        { value: "cloud", label: t("defaults.modeCloud") },
      ];

  return (
    <ScenarioCard
      id={id}
      title={title}
      desc={desc}
      icon={icon}
      modes={modes}
      mode={mode}
      onModeChange={(next) => {
        if (next === mode) return;
        setMode(next);
        const patch: Record<string, string> = {};
        if (next === "cloud") {
          if (backend) patch[backend.key] = backend.cloudValue;
        } else {
          // 本地 / 自动都不该残留云端指向；视觉的本地模式保留模型名给独立视觉服务用。
          patch[providerKey] = "";
          patch[modelKey] =
            next === "local" && localModelInput ? savedModel || "vision" : "";
          if (backend) {
            patch[backend.key] =
              lastLocalBackend.current || backend.inferLocal?.(s) || backend.localValue;
          }
        }
        save.mutate(patch);
      }}
      footer={mode === "cloud" ? t("cloud.where") : undefined}
    >
      {mode === "cloud" ? (
        <CloudModelSelect
          kind={kind}
          providerId={savedProviderId}
          model={cloudActive ? savedModel : ""}
          size="sm"
          onChange={(choice) =>
            save.mutate({ [providerKey]: choice.providerId, [modelKey]: choice.model })
          }
        />
      ) : mode === "auto" ? (
        <p className="min-h-8 text-[11px] leading-snug text-muted-foreground">{autoHint}</p>
      ) : localModelInput ? (
        <Input
          value={localModel}
          onChange={(e) => setLocalModel(e.target.value)}
          onBlur={() => {
            if (localModel !== savedModel) save.mutate({ [modelKey]: localModel });
          }}
          placeholder={t("defaults.localModelName")}
          className="h-8 font-mono text-xs"
        />
      ) : (
        <p className="min-h-8 text-[11px] leading-snug text-muted-foreground">{localHint}</p>
      )}
      {save.isError && <p className="text-[11px] text-destructive">{String(save.error)}</p>}
    </ScenarioCard>
  );
}

function SectionTitle({ children }: { children: ReactNode }) {
  return (
    <h3 className="mt-1 text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
      {children}
    </h3>
  );
}

export function DefaultModelsPanel() {
  const t = useT();
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const s = data?.settings;

  // 音频同传：独立 worker 配置，不属于「默认模型」的本地 / 云端二分。
  const [audioDirect, setAudioDirect] = useState(false);
  const [audioGguf, setAudioGguf] = useState("");
  const [audioDir, setAudioDir] = useState("");
  const [audioStarting, setAudioStarting] = useState(false);
  const [audioRunning, setAudioRunning] = useState(false);
  useEffect(() => {
    setAudioDirect(s?.SIMUL_AUDIO_DIRECT === "true");
    setAudioGguf(s?.SIMUL_AUDIO_GGUF ?? "");
    setAudioDir(s?.SIMUL_AUDIO_DIR ?? "");
  }, [s?.SIMUL_AUDIO_DIRECT, s?.SIMUL_AUDIO_GGUF, s?.SIMUL_AUDIO_DIR]);

  const { data: installedModels } = useQuery({
    queryKey: ["installed-models"],
    queryFn: () => rpcClient.listInstalledModels(undefined),
  });
  const ggufOptions = (
    Array.isArray(installedModels?.models) ? installedModels!.models : []
  ).filter((m) => m.kind === "gguf");

  const saveAudioConfig = () => {
    void rpcClient
      .updateSettings({
        settings: {
          SIMUL_AUDIO_DIRECT: audioDirect ? "true" : "false",
          SIMUL_AUDIO_GGUF: audioGguf,
          SIMUL_AUDIO_DIR: audioDir,
        },
      })
      .then(() => queryClient.invalidateQueries({ queryKey: ["settings"] }));
  };
  const toggleAudioWorker = async () => {
    if (audioRunning) {
      void rpcClient
        .simulAudioStop()
        .then(() => setAudioRunning(false))
        .catch(() => {});
      return;
    }
    setAudioStarting(true);
    try {
      const res = await rpcClient.simulAudioStart();
      if (res.ok) setAudioRunning(true);
    } catch {
      /* ignore */
    } finally {
      setAudioStarting(false);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h2 className="text-lg font-semibold tracking-tight">{t("defaults.title")}</h2>
        <p className="mt-1 text-xs text-muted-foreground">{t("defaults.desc")}</p>
      </div>

      <div className="flex flex-col gap-3">
        <SectionTitle>{t("defaults.sectionText")}</SectionTitle>
        <div className="grid gap-3 lg:grid-cols-2">
          <ChatModelCard />
          <TranslateModelCard />
        </div>

        <SectionTitle>{t("defaults.sectionVoice")}</SectionTitle>
        <div className="grid gap-3 lg:grid-cols-2">
          <VoiceCallCard />
          <CloudScenarioCard
            id="tts"
            title={t("defaults.tts")}
            desc={t("defaults.ttsDesc")}
            icon={<AudioLinesIcon className="size-4" />}
            kind="tts"
            providerKey="TTS_PROVIDER_ID"
            modelKey="TTS_PROVIDER_MODEL"
            localHint={t("defaults.ttsLocalHint")}
          />
          <CloudScenarioCard
            id="asr"
            title={t("defaults.asr")}
            desc={t("defaults.asrDesc")}
            icon={<MicIcon className="size-4" />}
            kind="asr"
            providerKey="ASR_PROVIDER_ID"
            modelKey="ASR_PROVIDER_MODEL"
            localHint={t("defaults.asrLocalHint")}
          />
        </div>

        <SectionTitle>{t("defaults.sectionVision")}</SectionTitle>
        <div className="grid gap-3 lg:grid-cols-2">
          <CloudScenarioCard
            id="image"
            title={t("defaults.image")}
            desc={t("defaults.imageDesc")}
            icon={<ImageIcon className="size-4" />}
            kind="image"
            providerKey="IMG_PROVIDER_ID"
            modelKey="IMG_MODEL"
            localHint={t("defaults.imageLocalHint")}
            backend={{
              key: "IMG_BACKEND",
              cloudValue: "api",
              localValue: "diffusers",
              inferLocal: (settings) =>
                settings?.IMG_COMFY_BASE
                  ? "comfyui"
                  : settings?.IMG_DIFFUSERS_MODEL_PATH
                    ? "diffusers"
                    : undefined,
            }}
          />
          <CloudScenarioCard
            id="ocr"
            title={t("defaults.ocr")}
            desc={t("defaults.ocrDesc")}
            icon={<ScanTextIcon className="size-4" />}
            kind="chat"
            providerKey="OCR_PROVIDER_ID"
            modelKey="OCR_PROVIDER_MODEL"
            localHint={t("defaults.ocrLocalHint")}
          />
          <CloudScenarioCard
            id="vision"
            title={t("defaults.vision")}
            desc={t("defaults.visionDesc")}
            icon={<EyeIcon className="size-4" />}
            kind="chat"
            providerKey="VISION_PROVIDER_ID"
            modelKey="VISION_MODEL"
            localHint={t("defaults.visionLocalHint")}
            autoHint={t("defaults.visionAutoHint")}
            localModelInput
          />
        </div>

        <SectionTitle>{t("defaults.sectionAgent")}</SectionTitle>
        <div className="grid gap-3 lg:grid-cols-2">
          <CloudScenarioCard
            id="evolve"
            title={t("defaults.evolve")}
            desc={t("defaults.evolveDesc")}
            icon={<SparklesIcon className="size-4" />}
            kind="chat"
            providerKey="AGENT_EVOLVE_PROVIDER_ID"
            modelKey="AGENT_EVOLVE_PROVIDER_MODEL"
            localHint={t("defaults.evolveLocalHint")}
          />
        </div>

        <SectionTitle>{t("defaults.sectionAudio")}</SectionTitle>
        <div className="grid gap-3 lg:grid-cols-2">
          <ConfigCard
            title={t("defaults.simulAudio")}
            desc={t("defaults.simulAudioDesc")}
            icon={<MicIcon className="size-4" />}
          >
            <div className="flex flex-col gap-1.5">
              <button
                type="button"
                onClick={() => {
                  const next = !audioDirect;
                  setAudioDirect(next);
                  void rpcClient
                    .updateSettings({
                      settings: {
                        SIMUL_AUDIO_DIRECT: next ? "true" : "false",
                        SIMUL_AUDIO_GGUF: audioGguf,
                        SIMUL_AUDIO_DIR: audioDir,
                      },
                    })
                    .then(() => queryClient.invalidateQueries({ queryKey: ["settings"] }))
                    .catch(() => {});
                }}
                className={`flex items-center justify-between rounded-lg border p-1.5 text-left text-xs transition-colors ${audioDirect ? "border-primary bg-primary/5" : "hover:bg-muted"}`}
              >
                <span>{t("defaults.simulAudioEnable")}</span>
                <span className={audioDirect ? "text-primary" : "text-muted-foreground"}>
                  {audioDirect ? "ON" : "OFF"}
                </span>
              </button>
              <Input
                placeholder="C:/.../yanzhiti-SimulMT1.0（含 .gguf / audio-tower / config.json 的目录）"
                value={audioDir}
                onChange={(e) => setAudioDir(e.target.value)}
                onBlur={saveAudioConfig}
                className="h-8 font-mono text-[10px]"
              />
              <Select
                value={audioGguf}
                onValueChange={(v) => {
                  setAudioGguf(v);
                  void rpcClient
                    .updateSettings({
                      settings: {
                        SIMUL_AUDIO_DIRECT: audioDirect ? "true" : "false",
                        SIMUL_AUDIO_GGUF: v,
                        SIMUL_AUDIO_DIR: audioDir,
                      },
                    })
                    .then(() => queryClient.invalidateQueries({ queryKey: ["settings"] }))
                    .catch(() => {});
                }}
              >
                <SelectTrigger className="h-8 font-mono text-[10px]">
                  <SelectValue placeholder="GGUF 模型（留空则从目录查找）" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectLabel>{t("defaults.modeLocal")} GGUF</SelectLabel>
                    {ggufOptions.length === 0 && (
                      <div className="p-2 text-[10px] text-muted-foreground">
                        未找到已下载的 GGUF 模型
                      </div>
                    )}
                    {ggufOptions.map((m) => (
                      <SelectItem key={m.runtimeTarget} value={m.runtimeTarget}>
                        <span className="flex items-center gap-1.5">
                          <FolderIcon className="size-3 shrink-0" />
                          <span className="truncate">{m.fileName || m.repo}</span>
                          <span className="shrink-0 text-muted-foreground">
                            {(m.size / 1024 / 1024 / 1024).toFixed(1)}G
                          </span>
                        </span>
                      </SelectItem>
                    ))}
                  </SelectGroup>
                </SelectContent>
              </Select>
              <Button
                size="sm"
                variant={audioRunning ? "destructive" : "default"}
                className="w-full"
                disabled={audioStarting || !audioDir}
                onClick={toggleAudioWorker}
              >
                {audioStarting
                  ? "..."
                  : audioRunning
                    ? t("defaults.simulAudioStop")
                    : t("defaults.simulAudioStart")}
              </Button>
              {audioRunning && (
                <p className="text-[10px] text-primary">{t("defaults.simulAudioRunning")}</p>
              )}
            </div>
          </ConfigCard>
        </div>
      </div>

      <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
        <LanguagesIcon className="size-3.5 shrink-0" />
        {t("defaults.hint")}
      </p>
    </div>
  );
}
