import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckIcon,
  ChevronDownIcon,
  CloudIcon,
  CopyIcon,
  EyeIcon,
  EyeOffIcon,
  InfoIcon,
  PlusIcon,
  SearchIcon,
  SparklesIcon,
  StarIcon,
  TerminalIcon,
  Trash2Icon,
  XCircleIcon,
  ZapIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@ui/dialog";
import { Spinner } from "@ui/spinner";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import {
  CLOUD_PRESETS,
  modelTypesOf,
  providerColor,
  type CloudModelEntry,
  type CloudModelType,
  type CloudProviderInfo,
  type CloudVideoApi,
} from "@/shared/cloud-providers";
import { Popover, PopoverContent, PopoverTrigger } from "@ui/popover";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import {
  classifyModelName,
  MODEL_CATEGORIES,
  MODEL_CATEGORY_OPTIONS,
  type ModelCategory,
} from "@/shared/modelscope";
import {
  ModelCategoryBadge,
  ModelCategoryIcon,
  MODEL_CATEGORY_SHORT_KEYS,
} from "@components/model-category-badge";
import {
  CategoryChip,
  ModelCategoryChips,
  type CategoryChipValue,
} from "@components/model-category-chips";
import { PROVIDER_LOGOS, MONO_LOGO_PATHS } from "./provider-logos";

// ------------------------------------------------------------------
// 模型表格列宽：用途 / 分组 / 状态三列内容很短，自动布局却让它们平分剩余
// 宽度，模型名反被截断。改成 table-fixed + colgroup —— 模型列不设宽、吃掉
// 全部剩余宽度（自适应），其余三列给贴合内容的默认宽、可拖拽调宽。
// 宽度持久化进设置库 —— 不要用 localStorage（WebView2 环境会清空，见
// components/sidebar-resizer.tsx 的说明）。
// ------------------------------------------------------------------
type ModelTableColKey = "type" | "group" | "status";
/** 三个窄列的默认宽度（px）：按内容（短徽章 / 「—」占位 / 「默认」胶囊）贴合取值。 */
const MODEL_TABLE_COL_DEFAULT: Record<ModelTableColKey, number> = {
  type: 64,
  group: 72,
  status: 76,
};
const MODEL_TABLE_COL_MIN = 40;
const MODEL_TABLE_COL_MAX = 480;
const MODEL_TABLE_COL_SETTING = "UI_CLOUD_MODEL_TABLE_COL_W";

const clampModelColW = (w: number) =>
  Math.min(Math.max(Math.round(w), MODEL_TABLE_COL_MIN), MODEL_TABLE_COL_MAX);

/**
 * 「模型云服务」面板：严格三栏布局（左设置导航由 SettingsScreen 提供）——
 * 中栏服务商源列表（搜索 + 启动开关 + 模型数 + 添加），右栏选中服务商的
 * 连接配置（API 密钥 / API 地址）与模型管理表格。
 * 所有操作即时落库（cloud_providers 表），激活行同步写回 VLLM_* 槽位。
 *
 * 关于「启动」：可以同时启动多个服务商。启动时会拿 /v1/models 校验密钥 ——
 * 校验不过就不启动并把原因显示出来。功能页（生图 / 语音 / OCR / 视频）只列
 * 已启动服务商的模型，页面里不再有地址与密钥输入框。
 * 每个模型带「用途清单」（生图 / TTS / ASR / 视频 / 对话…，**可多选**），决定它
 * 出现在哪些功能页 —— 多面手模型（如既能生图又能对话的 Omni 模型）勾多个用途，
 * 各功能页选择器里都会出现；全不勾则按模型 id 自动识别。
 */

/**
 * 服务商品牌 Logo：位图 Logo（官网/GitHub 头像）→ 品牌色底单色图形
 * （Simple Icons）→ 品牌色字母徽章（自定义）三级回退。
 */
function ProviderLogo({
  provider,
  size = "md",
}: {
  provider: Pick<CloudProviderInfo, "id" | "name">;
  size?: "md" | "lg";
}) {
  const isCustom = provider.id.startsWith("custom-");
  const color = providerColor(provider.id, provider.name, isCustom);
  const img = PROVIDER_LOGOS[provider.id];
  const mono = MONO_LOGO_PATHS[provider.id];
  const box = size === "lg" ? "size-11 rounded-xl" : "size-8 rounded-lg";

  if (mono) {
    return (
      <span
        className={cn("flex shrink-0 items-center justify-center text-white", box)}
        style={{ backgroundColor: color }}
      >
        <svg viewBox="0 0 24 24" className="size-[62%] fill-current" aria-hidden>
          <path d={mono} />
        </svg>
      </span>
    );
  }
  if (img) {
    return (
      <span
        className={cn("flex shrink-0 items-center justify-center overflow-hidden bg-muted/60", box)}
      >
        <img src={img} alt="" draggable={false} className="size-full object-contain" />
      </span>
    );
  }
  return (
    <span
      className={cn(
        "flex shrink-0 items-center justify-center font-semibold text-white",
        size === "lg" ? "size-11 rounded-xl text-base" : "size-8 rounded-lg text-xs",
      )}
      style={{ backgroundColor: color }}
    >
      {provider.name.charAt(0).toUpperCase()}
    </span>
  );
}

/** 行内开关（启用该服务商）。无 radix 依赖的轻量实现。 */
function Toggle({
  checked,
  disabled,
  onChange,
  title,
}: {
  checked: boolean;
  disabled?: boolean;
  onChange: () => void;
  title?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      title={title}
      disabled={disabled}
      onClick={(e) => {
        e.stopPropagation();
        onChange();
      }}
      className={cn(
        "relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-50",
        checked ? "bg-success-emphasis" : "bg-muted-foreground/30",
      )}
    >
      <span
        className={cn(
          "absolute top-0.5 size-4 rounded-full bg-white shadow transition-all",
          checked ? "left-[18px]" : "left-0.5",
        )}
      />
    </button>
  );
}

/**
 * 云端上下文窗口设置。
 *
 * 网关/自定义模型 ID 的真实窗口常与应用假设不同（应用默认 256k，但网关可能只给
 * 48k）。窗口设大了 → 压缩永远太晚 → 服务端以「超出上下文」拒绝整轮。这里让用户在
 * 云端模式下显式填写真实窗口；超窗自愈时应用也会自动从报错解析并写回这个值，
 * 用户可在此看到/改回。留空 = 用默认 262144。
 */
function CloudContextWindowSection({
  settings,
  remoteMode,
}: {
  settings: Record<string, string> | undefined;
  remoteMode: boolean;
}) {
  const t = useT();
  const queryClient = useQueryClient();
  const stored = settings?.REMOTE_CTX_SIZE ?? "";
  const [draft, setDraft] = useState(stored);
  useEffect(() => setDraft(stored), [stored]);

  const saveMutation = useMutation({
    mutationFn: (value: string) =>
      rpcClient.updateSettings({ settings: { REMOTE_CTX_SIZE: value } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["settings"] }),
  });

  const commit = () => {
    const value = draft.trim();
    const n = Number(value);
    // 空 = 恢复默认；合法 1024~10,000,000 才保存；非法值不写，回退到已存值。
    if (value === "" || (Number.isFinite(n) && n >= 1024 && n <= 10_000_000)) {
      if (value !== stored) saveMutation.mutate(value);
    } else {
      setDraft(stored);
    }
  };

  return (
    <div className="rounded-xl border bg-card p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Label htmlFor="cloud-ctx-size" className="flex items-center gap-1.5 text-xs font-medium">
          {t("cloud.contextWindow")}
        </Label>
        <Input
          id="cloud-ctx-size"
          type="number"
          min={1024}
          max={10000000}
          step={1024}
          placeholder={t("cloud.contextWindowPlaceholder")}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              commit();
            }
          }}
          className="h-8 w-32 text-xs"
        />
        <span className="text-[11px] text-muted-foreground">
          {t("cloud.contextWindowHint")}
        </span>
        {!remoteMode && (
          <span className="text-[11px] text-amber-600 dark:text-amber-400">
            {t("cloud.contextWindowNotActive")}
          </span>
        )}
      </div>
    </div>
  );
}

export function CloudProviderPanel() {
  const t = useT();
  const queryClient = useQueryClient();

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [vendorSearch, setVendorSearch] = useState("");
  const [showAddProvider, setShowAddProvider] = useState(false);

  const providersQuery = useQuery({
    queryKey: ["cloud-providers"],
    queryFn: () => rpcClient.cloudProviderList(undefined),
  });
  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });

  // providers 引用稳定化：`?? []` 每次渲染产生新数组，会让依赖 [providers] 的
  // effect / memo 每帧失效。用 useMemo 把空数组也缓存，引用稳定。
  const providers = useMemo(() => providersQuery.data?.providers ?? [], [providersQuery.data]);
  const activeId = providersQuery.data?.activeId ?? null;
  const remoteMode = (settingsQuery.data?.settings.SERVER_MODE ?? "local") === "remote";
  const cloudActive = !!activeId && remoteMode;
  const currentModel = (settingsQuery.data?.settings.VLLM_MODEL_NAME ?? "").trim();

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["cloud-providers"] });
    queryClient.invalidateQueries({ queryKey: ["settings"] });
    queryClient.invalidateQueries({ queryKey: ["connection-status"] });
    queryClient.invalidateQueries({ queryKey: ["chat-models"] });
  };

  // 默认选中激活行（或第一行）
  useEffect(() => {
    if (providers.length === 0) {
      setSelectedId(null);
      return;
    }
    if (!selectedId || !providers.some((p) => p.id === selectedId)) {
      setSelectedId(activeId ?? providers[0]!.id);
    }
  }, [providers, activeId, selectedId]);

  const selected = providers.find((p) => p.id === selectedId) ?? null;
  const isSelectedActive = !!selected && selected.id === activeId && remoteMode;

  // ------------------------------------------------------------------
  // 中栏：服务商列表
  // ------------------------------------------------------------------
  const vendorNeedle = vendorSearch.trim().toLowerCase();
  const filteredProviders = vendorNeedle
    ? providers.filter((p) => `${p.name} ${p.vendor}`.toLowerCase().includes(vendorNeedle))
    : providers;

  /**
   * 启动 / 停用服务商。启动时主进程会用 /v1/models 校验密钥，失败原因回填到
   * `enableError` 显示在开关下面 —— 「启动」这个动作要保证之后各功能页能直接用。
   */
  const [enableError, setEnableError] = useState<{ id: string; message: string } | null>(null);
  const enableMutation = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      rpcClient.cloudProviderSetEnabled({ id, enabled }),
    onSuccess: (result, vars) => {
      if (!result.ok) {
        setEnableError({ id: vars.id, message: result.error ?? t("cloud.enableFailed") });
      } else {
        setEnableError(null);
      }
      invalidate();
    },
    onError: (e, vars) => setEnableError({ id: vars.id, message: String(e) }),
  });

  // ------------------------------------------------------------------
  // 右栏：连接配置（草稿态，失焦保存）
  // ------------------------------------------------------------------
  const [draftBase, setDraftBase] = useState("");
  const [draftKey, setDraftKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  /** 展开前的草稿：收起眼睛时还原（用户可能输入到一半）。null = 没展开过。 */
  const [preRevealDraft, setPreRevealDraft] = useState<string | null>(null);
  /** 刚添加完服务商：等它出现在列表里后，自动滚到并聚焦密钥框引导补配置。 */
  const [focusConnection, setFocusConnection] = useState(false);
  const keyInputRef = useRef<HTMLInputElement>(null);

  // 「获取模型列表」的失败 / 无接口状态：在下面 selected 切换的 useEffect 里就要重置，
  // 所以声明在 useEffect 之前（否则就是 use-before-declaration）。
  const [fetchFailed, setFetchFailed] = useState(false);
  /** 拉不到清单是因为这家没有 /models 接口（火山方舟 Plan 等）：提示手动填，而不是报错。 */
  const [noModelList, setNoModelList] = useState(false);

  /** 密钥保存后的自动探测：算出服务商清单里本地还没有的新模型 id。
   *  模型清单从 query 缓存里取（不闭包渲染作用域的派生值），切换服务商或缓存
   *  尚未刷新时都能拿到最新数据；探测的目标服务商已不在列表里则静默丢弃。 */
  const [newModels, setNewModels] = useState<{ providerId: string; ids: string[] } | null>(null);
  const probeAfterKeySave = useMutation({
    mutationFn: (id: string) => rpcClient.cloudProviderProbe({ id }),
    onSuccess: (res, id) => {
      if (!res.ok) return;
      const cached = queryClient.getQueryData<{
        providers: CloudProviderInfo[];
        activeId: string | null;
      }>(["cloud-providers"]);
      const provider = cached?.providers.find((p) => p.id === id);
      if (!provider) return;
      const have = new Set(provider.models.map((m) => m.id));
      setNewModels({ providerId: id, ids: (res.models ?? []).filter((x) => !have.has(x)) });
    },
  });

  /** 一键发现本机 Ollama（127.0.0.1:11434）：缺失时安静提示，不阻断设置页。 */
  const [discoverNotice, setDiscoverNotice] = useState("");
  const discoverOllama = useMutation({
    mutationFn: () => rpcClient.cloudProviderDiscoverOllama(undefined),
    onSuccess: (res) => {
      setDiscoverNotice(
        res.found && res.activated
          ? t("cloud.discoverOllamaFound", { count: String(res.models.length) })
          : t("cloud.discoverOllamaAbsent"),
      );
      invalidate();
    },
    onError: () => setDiscoverNotice(t("cloud.discoverOllamaAbsent")),
  });

  useEffect(() => {
    setDraftBase(selected?.baseUrl ?? "");
    // 不预填明文 Key：webview 拿不到明文 key（安全增强），用掩码做 placeholder。
    setDraftKey("");
    setShowKey(false);
    setPreRevealDraft(null);
    setFetchFailed(false);
    setNoModelList(false);
    setNewModels(null);
    // 刚添加完的服务商：等它进列表（refetch 后 selected 才有值）就引导去填密钥。
    if (focusConnection && selected) {
      setFocusConnection(false);
      const el = keyInputRef.current;
      el?.scrollIntoView?.({ block: "center", behavior: "smooth" });
      el?.focus();
    }
  }, [selected, focusConnection]);

  const saveMutation = useMutation({
    mutationFn: (patch: { baseUrl?: string; apiKey?: string }) => {
      if (!selected) return Promise.resolve({ ok: false });
      return rpcClient.cloudProviderUpdate({ id: selected.id, ...patch });
    },
    onSuccess: (result, vars) => {
      invalidate();
      // 密钥刚保存 → 用已存密钥自动探测一次：发现新模型就提示一键导入，
      // 替代「获取模型列表 → 弹窗逐个加」这条手动链路。探测失败保持安静
      // （密钥对不对，启用开关那边会给出结论）。
      if (vars.apiKey && selected) probeAfterKeySave.mutate(selected.id);
    },
    onError: (e: unknown) => setEnableError({ id: selected?.id ?? "", message: String(e) }),
  });

  const videoApiMutation = useMutation({
    mutationFn: (videoApi: CloudVideoApi) => {
      if (!selected) return Promise.resolve({ ok: false });
      return rpcClient.cloudProviderUpdate({ id: selected.id, videoApi });
    },
    onSuccess: invalidate,
    onError: (e: unknown) => setEnableError({ id: selected?.id ?? "", message: String(e) }),
  });

  const commitBase = () => {
    if (!selected) return;
    if (draftBase.trim() !== selected.baseUrl) {
      saveMutation.mutate({ baseUrl: draftBase });
      // 地址 / 密钥改过了，上一次「拉不到清单」的结论不再成立。
      setFetchFailed(false);
      setNoModelList(false);
    }
  };
  const commitKey = () => {
    if (!selected) return;
    // 用户输入了新 Key 才提交（draftKey 非空）；空 = 不改，保留库里的 Key。
    if (draftKey.trim() !== "") {
      saveMutation.mutate({ apiKey: draftKey });
      setFetchFailed(false);
    }
  };

  /** 按需拉明文 Key：webview 平时不持有明文，点眼睛 / 复制时按 id 向主进程取一次。 */
  const fetchPlainKey = async (): Promise<string> => {
    if (!selected?.id) return "";
    try {
      return (await rpcClient.cloudProviderGetKey({ id: selected.id })).key;
    } catch {
      return "";
    }
  };

  /** 点眼睛：展开时拉明文 Key 填入输入框，收起时还原成掩码 placeholder。 */
  const toggleShowKey = async () => {
    if (showKey) {
      setShowKey(false);
      setDraftKey(preRevealDraft ?? "");
      setPreRevealDraft(null);
      return;
    }
    const key = await fetchPlainKey();
    setPreRevealDraft(draftKey);
    setDraftKey(key);
    setShowKey(true);
  };

  const copyKey = async () => {
    const key = draftKey.trim() ? draftKey : await fetchPlainKey();
    navigator.clipboard?.writeText(key).catch(() => {});
  };

  const checkMutation = useMutation({
    mutationFn: async () => {
      // 用户输入了新 Key → 用 draft 测试；没输入 → 用已保存的 Key（主进程按 id 解析）。
      if (draftKey.trim()) {
        return rpcClient.checkConnection({
          baseUrl: draftBase.trim(),
          apiKey: draftKey.trim(),
        });
      }
      if (selected?.id) {
        const probe = await rpcClient.cloudProviderProbe({ id: selected.id });
        return { connected: probe.ok, models: probe.models, error: probe.error };
      }
      return { connected: false, error: "无已保存的密钥" };
    },
  });

  // ------------------------------------------------------------------
  // 模型管理：获取 / 添加 / 删除 / 设为默认
  // ------------------------------------------------------------------
  const [modelSearch, setModelSearch] = useState("");
  const [modelTab, setModelTab] = useState<ModelCategory | "all">("all");

  // 模型表格列宽（用途 / 分组 / 状态三列可拖拽调宽）：挂载时从设置库恢复上次
  // 调好的值，拖动中实时更新，松手写回。存取失败都只是退回默认宽度，不打断界面。
  const [colW, setColW] = useState<Record<ModelTableColKey, number>>(MODEL_TABLE_COL_DEFAULT);
  useEffect(() => {
    let cancelled = false;
    void rpcClient
      .getSettings(undefined)
      .then((res) => {
        if (cancelled) return;
        try {
          const saved = JSON.parse(res?.settings?.[MODEL_TABLE_COL_SETTING] ?? "") as Partial<
            Record<ModelTableColKey, number>
          >;
          setColW((prev) => ({
            type: clampModelColW(saved.type ?? prev.type),
            group: clampModelColW(saved.group ?? prev.group),
            status: clampModelColW(saved.status ?? prev.status),
          }));
        } catch {
          // 没存过或存坏了：保持默认宽度。
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  // 拖拽调列宽：move / up 监听挂 window（WebView2 下 setPointerCapture 会抛
  // NotFoundError，见 sidebar-resizer.tsx 的踩坑记录）。拖拽期间禁文本选中。
  const colDrag = useRef<{ key: ModelTableColKey; originX: number; originW: number } | null>(null);
  const onColResizeMove = useCallback((e: PointerEvent) => {
    const d = colDrag.current;
    if (!d) return;
    setColW((prev) => ({ ...prev, [d.key]: clampModelColW(d.originW + e.clientX - d.originX) }));
  }, []);
  const onColResizeUp = useCallback(
    (e: PointerEvent) => {
      const d = colDrag.current;
      if (!d) return;
      colDrag.current = null;
      document.body.style.userSelect = "";
      window.removeEventListener("pointermove", onColResizeMove);
      // 只在拖拽期间改了 d.key 这一列，其余列取按下时的值即可。
      const w = clampModelColW(d.originW + e.clientX - d.originX);
      void rpcClient
        .updateSettings({
          settings: { [MODEL_TABLE_COL_SETTING]: JSON.stringify({ ...colW, [d.key]: w }) },
        })
        .catch(() => {});
    },
    [colW, onColResizeMove],
  );
  const startColResize = useCallback(
    (key: ModelTableColKey) => (e: React.PointerEvent<HTMLSpanElement>) => {
      e.preventDefault();
      colDrag.current = { key, originX: e.clientX, originW: colW[key] };
      document.body.style.userSelect = "none";
      window.addEventListener("pointermove", onColResizeMove);
      window.addEventListener("pointerup", onColResizeUp, { once: true });
      window.addEventListener("pointercancel", onColResizeUp, { once: true });
    },
    [colW, onColResizeMove, onColResizeUp],
  );
  // 卸载兜底：拖到一半切走面板时不留悬挂监听和 userSelect 锁。
  useEffect(
    () => () => {
      window.removeEventListener("pointermove", onColResizeMove);
      document.body.style.userSelect = "";
    },
    [onColResizeMove],
  );
  // models 引用稳定化：`?? []` 每次渲染产生新数组，会让依赖 [models] 的
  // useMemo 每帧失效重算。用 useMemo 把空数组也缓存，引用稳定。
  const models = useMemo(() => selected?.models ?? [], [selected]);
  // 每个模型的用途清单：用户显式标的优先，否则按 id 自动识别（云端返回的清单里
  // 对话 / 嵌入 / 重排 / 语音 / 生图混在一起，按用途打标 + 筛选，用户才能一眼
  // 看出哪个模型该用在哪个场景）。用途可多选 —— 多面手模型（既能生图又能对话）
  // 会在多个分类 tab 下都出现，功能页选择器同理。
  const modelsWithCategory = useMemo(
    () => models.map((m) => ({ entry: m, categories: modelTypesOf(m) })),
    [models],
  );

  /** 改单个模型的用途清单（可多选；清空 = 恢复按 id 自动识别），写回 models 数组。 */
  const setModelTypesMutation = useMutation({
    mutationFn: async ({ id, types }: { id: string; types?: CloudModelType[] }) => {
      if (!selected) return;
      const next = models.map((m) => {
        if (m.id !== id) return m;
        if (!types || types.length === 0) {
          const { type: _legacyType, types: _types, ...rest } = m;
          return rest;
        }
        const { type: _legacyType, ...rest } = m;
        return { ...rest, types };
      });
      // 乐观更新：先把结果写进缓存再发 RPC。否则等后端返回 + 重新拉取的间隙里
      // categories 还是旧值，连点第二个用途会按旧清单算，把第一个勾选覆盖掉。
      queryClient.setQueryData<{ providers: CloudProviderInfo[]; activeId: string | null }>(
        ["cloud-providers"],
        (old) =>
          old
            ? {
                ...old,
                providers: old.providers.map((p) =>
                  p.id === selected.id ? { ...p, models: next } : p,
                ),
              }
            : old,
      );
      await rpcClient.cloudProviderUpdate({ id: selected.id, models: next });
    },
    onSuccess: invalidate,
    onError: (e: unknown) => setEnableError({ id: selected?.id ?? "", message: String(e) }),
  });
  const modelNeedle = modelSearch.trim().toLowerCase();
  const filteredModels = useMemo(() => {
    const byTab =
      modelTab === "all"
        ? modelsWithCategory
        : modelsWithCategory.filter((m) => m.categories.includes(modelTab));
    if (!modelNeedle) return byTab;
    return byTab.filter((m) =>
      `${m.entry.id} ${m.entry.name ?? ""} ${m.entry.group ?? ""}`
        .toLowerCase()
        .includes(modelNeedle),
    );
  }, [modelsWithCategory, modelTab, modelNeedle]);
  const categoryCount = (value: ModelCategory | "all") =>
    value === "all"
      ? modelsWithCategory.length
      : modelsWithCategory.filter((m) => m.categories.includes(value)).length;
  /** 只显示该服务商实际有的分类，避免一排 0 的 tab。 */
  const modelTabs = MODEL_CATEGORIES.filter(
    (c) => c.value === "all" || categoryCount(c.value) > 0,
  ).map((c) => c.value);

  // 「获取模型列表」只负责把服务商清单拉回来，弹框里让用户逐个挑：
  // 一个 /v1/models 动辄上百条，全量写进配置等于把模型列表塞爆。
  //
  // 拉不到（密钥不对 / 网络不通）时**不弹框**：空清单里挂一句上游报错原文，既解决不了
  // 问题，又把「密钥过期」这种配置状态渲染成了页面错误。失败只在模型卡片里留一行结论
  // （与旁边「检查」同一套文案），原始原因由主进程记进应用日志（cloud-provider.models.failed）。
  const [pickerOpen, setPickerOpen] = useState(false);

  const fetchModelsMutation = useMutation({
    mutationFn: async () => {
      if (!selected) return { ok: false, models: [] as string[], error: undefined };
      return rpcClient.listRemoteModels({
        baseUrl: draftBase.trim(),
        // draftKey 为空 = 用已保存的 Key（主进程按 providerId 取），不能塞 "EMPTY"：
        // 切换过服务商再回来时输入框是空的，用 EMPTY 会把有效 Key 误判成无效。
        apiKey: draftKey.trim() || undefined,
        providerId: selected.id,
      });
    },
    onSuccess: (res) => {
      setFetchFailed(!res?.ok);
      setNoModelList(res?.ok === false && res?.missingListEndpoint === true);
      if (res?.ok) setPickerOpen(true);
    },
    onError: () => {
      setFetchFailed(true);
      setNoModelList(false);
    },
  });
  const remoteIds = fetchModelsMutation.data?.models ?? [];

  const [showAddModel, setShowAddModel] = useState(false);
  const [dlgId, setDlgId] = useState("");
  const [dlgName, setDlgName] = useState("");
  const [dlgGroup, setDlgGroup] = useState("");
  const [dlgRemark, setDlgRemark] = useState("");
  const [dlgTypes, setDlgTypes] = useState<CloudModelType[]>([]);
  const [dlgMore, setDlgMore] = useState(false);

  const addModelMutation = useMutation({
    mutationFn: async () => {
      if (!selected) return { ok: false };
      const id = dlgId.trim();
      if (!id || models.some((m) => m.id === id)) return { ok: false };
      await rpcClient.cloudProviderUpdate({
        id: selected.id,
        models: [
          ...models,
          {
            id,
            name: dlgName.trim() || undefined,
            group: dlgGroup.trim() || undefined,
            remark: dlgRemark.trim() || undefined,
            types: dlgTypes.length > 0 ? dlgTypes : undefined,
          },
        ],
      });
    },
    onSuccess: () => {
      setDlgId("");
      setDlgName("");
      setDlgGroup("");
      setDlgRemark("");
      setDlgTypes([]);
      setDlgMore(false);
      setShowAddModel(false);
      invalidate();
    },
  });

  const removeModelMutation = useMutation({
    mutationFn: async (modelIds: string[]) => {
      if (!selected) return;
      const drop = new Set(modelIds);
      await rpcClient.cloudProviderUpdate({
        id: selected.id,
        models: models.filter((m) => !drop.has(m.id)),
      });
    },
    onSuccess: invalidate,
  });

  /**
   * 批量添加（密钥探测后的「一键导入」/ 挑选弹框里的单个 / 整个分组 / 全部）：
   * 只补还没有的 id，不覆盖已有条目。导入时就把用途写进条目（按模型 id 自动识别），
   * 功能页选择器直接可用，不再全靠现场猜 —— 用户仍可在表格里改标 / 恢复自动识别。
   */
  const addModelsMutation = useMutation({
    mutationFn: async (modelIds: string[]) => {
      if (!selected) return;
      const have = new Set(models.map((m) => m.id));
      const added = modelIds
        .filter((id) => !have.has(id))
        .map((id) => ({ id, types: [classifyModelName(id)] }));
      if (added.length === 0) return;
      await rpcClient.cloudProviderUpdate({
        id: selected.id,
        models: [...models, ...added],
      });
    },
    onSuccess: () => {
      setNewModels(null);
      invalidate();
    },
  });

  // 设为默认模型：selectChatModel("api", id) 同步 VLLM_MODEL_NAME + CHAT_MODEL + remote
  const setDefaultMutation = useMutation({
    mutationFn: (modelId: string) => rpcClient.selectChatModel({ type: "api", value: modelId }),
    onSuccess: invalidate,
  });

  // ------------------------------------------------------------------
  // 删除服务商（二次确认）
  // ------------------------------------------------------------------
  const [confirmDelete, setConfirmDelete] = useState(false);
  const deleteMutation = useMutation({
    mutationFn: (id: string) => rpcClient.cloudProviderDelete({ id }),
    onSuccess: () => {
      setConfirmDelete(false);
      setSelectedId(null);
      invalidate();
    },
  });

  return (
    <div className="flex flex-col gap-5">
      {/* 页头 */}
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold tracking-tight">
            <CloudIcon className="size-5" />
            {t("cloud.title")}
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">{t("cloud.desc")}</p>
        </div>
        {cloudActive && (
          <span className="flex shrink-0 items-center gap-1.5 rounded-full bg-success-emphasis/10 px-2.5 py-1 text-xs font-medium text-success-intense dark:text-success-strong">
            <CheckIcon className="size-3.5" /> {t("cloud.using")}
          </span>
        )}
      </div>

      {/* Anthropic / Claude Code 端点独立展示 */}
      <ClaudeEndpointSection providers={providers} settings={settingsQuery.data?.settings} />

      {/* 云端上下文窗口（网关真实窗口常小于应用默认，超窗自愈也会回写这里） */}
      <CloudContextWindowSection
        settings={settingsQuery.data?.settings}
        remoteMode={remoteMode}
      />

      {/* 两栏：服务商列表 / 详情 */}
      <div className="flex items-stretch gap-6">
        {/* 中栏：服务商列表（搜索 + 开关 + 模型数 + 添加） */}
        <div className="flex w-72 shrink-0 flex-col gap-2.5">
          <div className="relative">
            <Label htmlFor="cloud-provider-search" className="sr-only">
              {t("common.search")}
            </Label>
            <Input
              id="cloud-provider-search"
              placeholder={t("cloud.search")}
              value={vendorSearch}
              onChange={(e) => setVendorSearch(e.target.value)}
              className="h-8 rounded-lg pl-8 text-xs"
            />
            <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 opacity-50" />
          </div>
          <div className="flex max-h-[560px] flex-col gap-0.5 overflow-y-auto rounded-xl bg-muted/40 p-1.5">
            {filteredProviders.map((p) => {
              const isSelected = p.id === selectedId;
              return (
                <div
                  key={p.id}
                  role="button"
                  tabIndex={0}
                  onClick={() => setSelectedId(p.id)}
                  onKeyDown={(e) => e.key === "Enter" && setSelectedId(p.id)}
                  className={cn(
                    "flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors",
                    isSelected ? "bg-primary/10 text-primary" : "text-foreground hover:bg-muted",
                  )}
                >
                  <ProviderLogo provider={p} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] font-medium">{p.name}</span>
                    {p.vendor && (
                      <span className="block truncate text-[11px] opacity-60">{p.vendor}</span>
                    )}
                  </span>
                  <span className="shrink-0 font-mono text-[10px] text-muted-foreground tabular-nums">
                    {p.models?.length ?? 0}
                  </span>
                  <Toggle
                    checked={p.enabled}
                    disabled={enableMutation.isPending}
                    title={t("cloud.enableTitle")}
                    onChange={() => {
                      setSelectedId(p.id);
                      enableMutation.mutate({ id: p.id, enabled: !p.enabled });
                    }}
                  />
                </div>
              );
            })}
            {filteredProviders.length === 0 && (
              <p className="py-6 text-center text-xs text-muted-foreground">
                {t("cloud.noProviders")}
              </p>
            )}
          </div>
          <Button
            variant="outline"
            size="sm"
            className="w-full border-dashed"
            onClick={() => setShowAddProvider(true)}
          >
            <PlusIcon data-icon="inline-start" className="size-3.5" />
            {t("cloud.add")}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="w-full"
            disabled={discoverOllama.isPending}
            onClick={() => discoverOllama.mutate()}
          >
            {t("cloud.discoverOllama")}
          </Button>
          {discoverNotice ? (
            <p className="text-[11px] leading-relaxed text-muted-foreground">{discoverNotice}</p>
          ) : null}
          <p className="text-[11px] leading-relaxed text-muted-foreground">
            {t("cloud.enableAllHint")}
          </p>
        </div>

        {/* 右栏：选中服务商详情 */}
        <div className="flex min-w-0 flex-1 flex-col gap-5">
          {!selected ? (
            <div className="flex flex-1 items-center justify-center rounded-xl border border-dashed">
              <div className="text-center">
                <CloudIcon className="mx-auto mb-2 size-8 text-muted-foreground/40" />
                <p className="text-sm font-medium">{t("cloud.noProvider")}</p>
                <p className="mt-1 text-xs text-muted-foreground">{t("cloud.noProviderDesc")}</p>
              </div>
            </div>
          ) : (
            <>
              {/* 详情头部：徽章 + 名称 + 厂商/备注 + 删除 */}
              <div className="flex items-center gap-3.5">
                <ProviderLogo provider={selected} size="lg" />
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-2 truncate text-base font-semibold">
                    {selected.name}
                    {selected.enabled ? (
                      <span className="flex shrink-0 items-center gap-1 rounded-full bg-success-emphasis/10 px-2 py-0.5 text-[10px] font-medium text-success-intense dark:text-success-strong">
                        <CheckIcon className="size-3" /> {t("cloud.enableOk")}
                      </span>
                    ) : null}
                    {isSelectedActive && remoteMode ? (
                      <span className="shrink-0 rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary">
                        {t("cloud.using")}
                      </span>
                    ) : null}
                  </p>
                  {selected.vendor && (
                    <p className="truncate text-xs text-muted-foreground" title={selected.vendor}>
                      {selected.vendor}
                    </p>
                  )}
                </div>
                <Toggle
                  checked={selected.enabled}
                  disabled={enableMutation.isPending}
                  title={t("cloud.enableTitle")}
                  onChange={() =>
                    enableMutation.mutate({ id: selected.id, enabled: !selected.enabled })
                  }
                />
                <Button
                  variant="ghost"
                  size="icon-sm"
                  className="shrink-0 text-muted-foreground hover:text-destructive"
                  tooltip={t("cloud.delete")}
                  onClick={() => setConfirmDelete(true)}
                >
                  <Trash2Icon className="size-4" />
                </Button>
              </div>

              {/* 启动失败的密钥校验原因：直接显示在详情里，不让用户去猜 */}
              {enableMutation.isPending && enableMutation.variables?.id === selected.id && (
                <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <Spinner className="size-3" /> {t("cloud.enabling")}
                </p>
              )}
              {enableError?.id === selected.id && !enableMutation.isPending && (
                <p className="flex items-center gap-1.5 rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">
                  <XCircleIcon className="size-3.5 shrink-0" />
                  <span className="min-w-0">
                    {t("cloud.enableFailed")}：{enableError.message}
                  </span>
                </p>
              )}

              {/* 连接配置卡片：API 密钥 / API 地址 */}
              <div className="divide-y rounded-xl border bg-card shadow-sm">
                <div className="px-4 py-3.5">
                  <div className="flex items-end gap-3">
                    <div className="min-w-0 flex-1">
                      <Label className="mb-1 block text-xs">{t("cloud.apiKey")}</Label>
                      <div className="relative">
                        <Input
                          ref={keyInputRef}
                          type={showKey ? "text" : "password"}
                          placeholder={selected?.maskedApiKey || t("cloud.apiKeyPh")}
                          value={draftKey}
                          onChange={(e) => setDraftKey(e.target.value)}
                          onBlur={commitKey}
                          className="h-8 pr-14 font-mono text-xs"
                        />
                        <div className="absolute top-1/2 right-2 flex -translate-y-1/2 items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => void toggleShowKey()}
                            className="text-muted-foreground transition-colors hover:text-foreground"
                          >
                            {showKey ? (
                              <EyeOffIcon className="size-3.5" />
                            ) : (
                              <EyeIcon className="size-3.5" />
                            )}
                          </button>
                          <button
                            type="button"
                            onClick={() => void copyKey()}
                            className="text-muted-foreground transition-colors hover:text-foreground"
                          >
                            <CopyIcon className="size-3.5" />
                          </button>
                        </div>
                      </div>
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-8 shrink-0"
                      onClick={() => checkMutation.mutate()}
                      disabled={checkMutation.isPending || !draftBase.trim()}
                    >
                      {checkMutation.isPending ? <Spinner data-icon="inline-start" /> : null}
                      {t("cloud.check")}
                    </Button>
                  </div>
                  {(checkMutation.isSuccess || checkMutation.isError) && (
                    <p
                      className={cn(
                        "mt-2 flex items-center gap-1.5 text-xs",
                        checkMutation.data?.connected
                          ? "text-success-intense dark:text-success-strong"
                          : "text-destructive",
                      )}
                    >
                      {checkMutation.data?.connected ? (
                        <>
                          <CheckIcon className="size-3.5" /> {t("cloud.checkOk")}
                        </>
                      ) : (
                        <>
                          <XCircleIcon className="size-3.5" /> {t("cloud.checkFail")}
                        </>
                      )}
                    </p>
                  )}
                </div>

                <div className="px-4 py-3.5">
                  <Label className="mb-1 block text-xs">{t("cloud.apiBase")}</Label>
                  <Input
                    placeholder={t("cloud.apiBasePh")}
                    value={draftBase}
                    onChange={(e) => setDraftBase(e.target.value)}
                    onBlur={commitBase}
                    className="h-8 font-mono text-xs"
                  />
                  {isSelectedActive && (
                    <p className="mt-1.5 text-[11px] text-muted-foreground">
                      {t("cloud.activeHint")}
                    </p>
                  )}
                </div>

                {/* 生视频接口：视频 API 各家不通用，选协议后该厂商才能用来生视频 */}
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-3.5">
                  <div className="min-w-0 flex-1 basis-52">
                    <Label className="mb-1 block text-xs">{t("cloud.videoApi")}</Label>
                    <Select
                      value={selected.videoApi || "none"}
                      onValueChange={(v) =>
                        videoApiMutation.mutate(v === "none" ? "" : (v as CloudVideoApi))
                      }
                    >
                      <SelectTrigger size="sm" className="h-8 w-full max-w-52 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent position="popper" align="start" sideOffset={6}>
                        <SelectItem value="none">{t("cloud.videoApiNone")}</SelectItem>
                        <SelectItem value="minimax">MiniMax（/v2/video_generation）</SelectItem>
                        <SelectItem value="seedance">Seedance（火山方舟 Ark）</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <p className="min-w-0 flex-1 basis-72 text-[11px] text-muted-foreground">
                    {t("cloud.videoApiHint")}
                  </p>
                </div>
              </div>

              {/* 模型管理卡片：工具栏 + 表格 */}
              <div className="rounded-xl border bg-card shadow-sm">
                <div className="flex items-center gap-2 border-b px-4 py-2.5">
                  <p className="text-[13px] font-medium">{t("cloud.models")}</p>
                  <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
                    {models.length}
                  </span>
                  <div className="ml-auto flex items-center gap-2">
                    <div className="relative">
                      <Input
                        placeholder={t("cloud.modelSearch")}
                        value={modelSearch}
                        onChange={(e) => setModelSearch(e.target.value)}
                        className="h-7 w-36 rounded-lg pl-7 text-xs"
                      />
                      <SearchIcon className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 opacity-50" />
                    </div>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-7 text-xs"
                      onClick={() => fetchModelsMutation.mutate()}
                      disabled={fetchModelsMutation.isPending || !draftBase.trim()}
                    >
                      {fetchModelsMutation.isPending ? (
                        <Spinner data-icon="inline-start" />
                      ) : (
                        <ZapIcon data-icon="inline-start" />
                      )}
                      {t("cloud.fetchModels")}
                    </Button>
                    <Button
                      variant="outline"
                      size="icon-sm"
                      onClick={() => setShowAddModel(true)}
                      tooltip={t("cloud.addModel")}
                    >
                      <PlusIcon className="size-3.5" />
                    </Button>
                  </div>
                </div>

                <div className="flex flex-col gap-2 p-3">
                  {/* 密钥刚保存时自动探测到的新模型：一键导入（自动标用途），
                      替代「获取模型列表 → 弹窗逐个加」的手动链路。只挂在探测目标
                      服务商的详情上，切走就不显示。 */}
                  {newModels &&
                    newModels.providerId === selected.id &&
                    newModels.ids.length > 0 && (
                      <div className="flex items-center gap-2 rounded-lg bg-primary/5 px-3 py-2">
                        <SparklesIcon className="size-3.5 shrink-0 text-primary" />
                        <p className="min-w-0 flex-1 text-[11px]">
                          {t("cloud.newModelsFound", { n: String(newModels.ids.length) })}
                        </p>
                        <Button
                          variant="outline"
                          size="sm"
                          className="h-7 shrink-0 text-xs"
                          disabled={addModelsMutation.isPending}
                          onClick={() => addModelsMutation.mutate(newModels.ids)}
                        >
                          {addModelsMutation.isPending ? (
                            <Spinner data-icon="inline-start" />
                          ) : (
                            <PlusIcon data-icon="inline-start" className="size-3.5" />
                          )}
                          {t("cloud.importNewModels")}
                        </Button>
                      </div>
                    )}
                  {/* 拉不到清单只留这一行：与「检查」同一套结论，中性色，不写上游报错原文
                      （401 / 超时的原文在 logs/app.log 的 cloud-provider.models.failed 里）。
                      「没有 /models 接口」不算失败 —— 密钥可能没问题（启用会走 chat 探针），
                      提示用「新增模型」手动填模型名（火山方舟 Plan 这类产品线）。 */}
                  {fetchFailed &&
                    !fetchModelsMutation.isPending &&
                    (noModelList ? (
                      <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground">
                        <InfoIcon className="mt-0.5 size-3.5 shrink-0" />
                        <span>{t("cloud.noModelList")}</span>
                      </p>
                    ) : (
                      <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                        <XCircleIcon className="size-3.5 shrink-0" />
                        {t("cloud.checkFail")}
                      </p>
                    ))}
                  {models.length > 0 && (
                    /* 分类筛选：模型带分类进场（云端清单里对话 / 嵌入 / 重排 / 语音…混在一起），
                       切 tab 只看一类，右侧标出该类模型数。 */
                    <ModelCategoryChips
                      values={modelTabs}
                      value={modelTab}
                      countOf={categoryCount}
                      onChange={setModelTab}
                    />
                  )}

                  {models.length === 0 ? (
                    <p className="rounded-md border border-dashed px-3 py-4 text-center text-[11px] text-muted-foreground">
                      {t("cloud.noModels")}
                    </p>
                  ) : (
                    <table className="w-full table-fixed text-xs">
                      <colgroup>
                        {/* 模型列不设宽：吃掉其余列固定后的全部剩余宽度，模型名尽量完整展示。 */}
                        <col />
                        <col style={{ width: colW.type }} />
                        <col style={{ width: colW.group }} />
                        <col style={{ width: colW.status }} />
                        <col style={{ width: 68 }} />
                      </colgroup>
                      <thead>
                        <tr className="border-b text-left text-muted-foreground">
                          <th className="px-2 py-1.5 font-medium">{t("cloud.colModel")}</th>
                          <th
                            className="relative px-2 py-1.5 font-medium"
                            title={t("cloud.modelTypeHint")}
                          >
                            {t("cloud.colType")}
                            <span
                              title="拖动调整列宽"
                              onPointerDown={startColResize("type")}
                              className="absolute inset-y-0 right-0 z-10 w-2 cursor-col-resize touch-none rounded transition-colors select-none hover:bg-foreground/15"
                            />
                          </th>
                          <th className="relative px-2 py-1.5 font-medium">
                            {t("cloud.colGroup")}
                            <span
                              title="拖动调整列宽"
                              onPointerDown={startColResize("group")}
                              className="absolute inset-y-0 right-0 z-10 w-2 cursor-col-resize touch-none rounded transition-colors select-none hover:bg-foreground/15"
                            />
                          </th>
                          <th className="relative px-2 py-1.5 font-medium">
                            {t("cloud.colStatus")}
                            <span
                              title="拖动调整列宽"
                              onPointerDown={startColResize("status")}
                              className="absolute inset-y-0 right-0 z-10 w-2 cursor-col-resize touch-none rounded transition-colors select-none hover:bg-foreground/15"
                            />
                          </th>
                          <th className="px-2 py-1.5 text-right font-medium">
                            {t("cloud.colActions")}
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredModels.map(
                          ({
                            entry,
                            categories,
                          }: {
                            entry: CloudModelEntry;
                            categories: CloudModelType[];
                          }) => {
                            const isDefault = cloudActive && entry.id === currentModel;
                            const isAutoType = !entry.types?.length && !entry.type;
                            return (
                              <tr key={entry.id} className="border-b border-muted/50 last:border-0">
                                <td
                                  className="max-w-0 px-2 py-1.5"
                                  title={entry.remark || entry.id}
                                >
                                  <span className="block truncate">
                                    {entry.name || entry.id}
                                    {entry.name && entry.name !== entry.id && (
                                      <span className="ml-1.5 font-mono text-[10px] text-muted-foreground/60">
                                        {entry.id}
                                      </span>
                                    )}
                                  </span>
                                </td>
                                {/* 用途可多选：一个多面手模型（如既能生图又能对话）可以同时
                                  挂多个用途，在多个功能页选择器里都出现。点开弹出层勾选；
                                  全不勾 = 恢复按模型名自动识别。改完选择器立即跟着变。 */}
                                <td className="px-2 py-1.5">
                                  <Popover>
                                    <PopoverTrigger asChild>
                                      <button
                                        type="button"
                                        disabled={setModelTypesMutation.isPending}
                                        title={`${categories
                                          .map((c) => t(`models.cat.${c}`))
                                          .join(
                                            " / ",
                                          )}${isAutoType ? ` · ${t("cloud.modelTypeAuto")}` : ""} · ${t("cloud.modelTypeHint")}`}
                                        className="flex items-center gap-1 rounded-md border border-transparent px-1 py-0.5 hover:border-input"
                                      >
                                        {/* 窄列里放主用途的两字短名（与筛选条一致），多用途折叠成 +N */}
                                        <ModelCategoryBadge
                                          category={categories[0]!}
                                          label={t(MODEL_CATEGORY_SHORT_KEYS[categories[0]!])}
                                        />
                                        {categories.length > 1 && (
                                          <span className="text-[10px] font-medium text-muted-foreground tabular-nums">
                                            +{categories.length - 1}
                                          </span>
                                        )}
                                      </button>
                                    </PopoverTrigger>
                                    <PopoverContent align="start" className="w-64 p-2.5">
                                      <div className="flex flex-col gap-2">
                                        <p className="text-[11px] leading-snug text-muted-foreground">
                                          {t("cloud.modelTypesHint")}
                                        </p>
                                        <div className="flex flex-wrap gap-1">
                                          {MODEL_CATEGORY_OPTIONS.map((c) => (
                                            <CategoryChip
                                              key={c.value}
                                              value={c.value}
                                              active={categories.includes(c.value)}
                                              onClick={() => {
                                                const next = categories.includes(c.value)
                                                  ? categories.filter((x) => x !== c.value)
                                                  : [...categories, c.value];
                                                setModelTypesMutation.mutate({
                                                  id: entry.id,
                                                  types: next,
                                                });
                                              }}
                                            />
                                          ))}
                                        </div>
                                        <button
                                          type="button"
                                          onClick={() =>
                                            setModelTypesMutation.mutate({
                                              id: entry.id,
                                              types: [],
                                            })
                                          }
                                          className="flex w-fit items-center gap-1 text-[11px] text-muted-foreground transition-colors hover:text-foreground"
                                        >
                                          <ModelCategoryIcon category={categories[0]!} />
                                          {t("cloud.modelTypeAuto")}
                                        </button>
                                      </div>
                                    </PopoverContent>
                                  </Popover>
                                </td>
                                <td className="px-2 py-1.5">
                                  {entry.group ? (
                                    <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary">
                                      {entry.group}
                                    </span>
                                  ) : (
                                    <span className="text-muted-foreground/50">—</span>
                                  )}
                                </td>
                                <td className="px-2 py-1.5">
                                  {isDefault ? (
                                    <span className="flex w-fit items-center gap-1 rounded-full bg-success-emphasis/10 px-2 py-0.5 text-[10px] font-medium text-success-intense dark:text-success-strong">
                                      <StarIcon className="size-3" /> {t("cloud.default")}
                                    </span>
                                  ) : (
                                    <span className="text-muted-foreground/50">—</span>
                                  )}
                                </td>
                                <td className="px-2 py-1.5">
                                  <div className="flex items-center justify-end gap-0.5">
                                    {!isDefault && (
                                      <Button
                                        variant="ghost"
                                        size="icon-sm"
                                        className="h-6 w-6 text-muted-foreground"
                                        tooltip={t("cloud.setDefault")}
                                        disabled={setDefaultMutation.isPending}
                                        onClick={() => setDefaultMutation.mutate(entry.id)}
                                      >
                                        <StarIcon className="size-3.5" />
                                      </Button>
                                    )}
                                    <Button
                                      variant="ghost"
                                      size="icon-sm"
                                      className="h-6 w-6 text-muted-foreground hover:text-destructive"
                                      tooltip={t("cloud.removeModel")}
                                      disabled={removeModelMutation.isPending}
                                      onClick={() => removeModelMutation.mutate([entry.id])}
                                    >
                                      <Trash2Icon className="size-3.5" />
                                    </Button>
                                  </div>
                                </td>
                              </tr>
                            );
                          },
                        )}
                        {filteredModels.length === 0 && (
                          <tr>
                            <td colSpan={5} className="px-2 py-4 text-center text-muted-foreground">
                              {t("cloud.noModelMatch")}
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      {/* 添加模型弹框 */}
      <Dialog open={showAddModel} onOpenChange={setShowAddModel}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t("cloud.addModel")}</DialogTitle>
          </DialogHeader>

          <div className="flex flex-col gap-3">
            {(
              [
                ["dlg-model-id", t("cloud.modelId"), "例如 gpt-5.5", dlgId, setDlgId, true],
                ["dlg-model-name", t("cloud.modelName"), "例如 GPT-5.5", dlgName, setDlgName],
                ["dlg-model-group", t("cloud.modelGroup"), "例如 ChatGPT", dlgGroup, setDlgGroup],
                [
                  "dlg-model-remark",
                  t("cloud.modelRemark"),
                  t("cloud.modelRemarkPh"),
                  dlgRemark,
                  setDlgRemark,
                ],
              ] as const
            ).map(([id, label, ph, value, setValue, required], idx) => (
              <div
                key={id}
                className={cn("flex items-center gap-3", idx === 3 && !dlgMore && "hidden")}
              >
                <Label htmlFor={id} className="w-20 shrink-0 text-xs">
                  {label}
                  {required && <span className="text-destructive"> *</span>}
                </Label>
                <Input
                  id={id}
                  placeholder={ph}
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && dlgId.trim()) addModelMutation.mutate();
                  }}
                  className="h-8 min-w-0 flex-1 text-xs"
                />
              </div>
            ))}
            {/* 用途（可多选）：决定这个模型出现在哪些功能页（都不勾则按模型名自动识别）。
                多面手模型（如既能生图又能对话）勾多个用途，各功能页选择器里都会出现。 */}
            <div className="flex flex-col gap-1.5">
              <Label className="text-xs">{t("cloud.modelType")}</Label>
              <div className="flex flex-wrap gap-1">
                {MODEL_CATEGORY_OPTIONS.map((c) => (
                  <CategoryChip
                    key={c.value}
                    value={c.value}
                    active={dlgTypes.includes(c.value)}
                    onClick={() =>
                      setDlgTypes((prev) =>
                        prev.includes(c.value)
                          ? prev.filter((x) => x !== c.value)
                          : [...prev, c.value],
                      )
                    }
                  />
                ))}
              </div>
              <p className="text-[10px] leading-snug text-muted-foreground">
                {dlgTypes.length > 0
                  ? dlgTypes.map((c) => t(`models.cat.${c}`)).join(" / ")
                  : t("cloud.modelTypeAuto")}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setDlgMore((v) => !v)}
              className="flex w-fit items-center gap-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
            >
              {t("cloud.moreSettings")}
              <ChevronDownIcon
                className={cn("size-3.5 transition-transform", dlgMore && "rotate-180")}
              />
            </button>
          </div>

          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setShowAddModel(false)}>
              {t("common.cancel")}
            </Button>
            <Button
              size="sm"
              onClick={() => addModelMutation.mutate()}
              disabled={!dlgId.trim() || addModelMutation.isPending}
            >
              {addModelMutation.isPending ? <Spinner data-icon="inline-start" /> : null}
              {t("cloud.addModel")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 删除服务商确认 */}
      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle>{t("cloud.deleteTitle")}</DialogTitle>
            <DialogDescription>
              {t("cloud.deleteDesc")}
              {selected?.id === activeId ? ` ${t("cloud.deleteActiveHint")}` : ""}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setConfirmDelete(false)}>
              {t("common.cancel")}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={deleteMutation.isPending}
              onClick={() => selected && deleteMutation.mutate(selected.id)}
            >
              {deleteMutation.isPending ? <Spinner data-icon="inline-start" /> : null}
              {t("common.delete")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 获取模型列表 → 逐个挑模型（只在拉到了清单时打开） */}
      <RemoteModelsDialog
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        providerName={selected?.name ?? ""}
        loading={fetchModelsMutation.isPending}
        remoteIds={remoteIds}
        models={models}
        busy={addModelsMutation.isPending || removeModelMutation.isPending}
        onAdd={(ids) => addModelsMutation.mutate(ids)}
        onRemove={(ids) => removeModelMutation.mutate(ids)}
      />

      {/* 添加服务商弹窗 */}
      <AddProviderDialog
        open={showAddProvider}
        onOpenChange={setShowAddProvider}
        existingIds={new Set(providers.map((p) => p.id))}
        onAdded={(id) => {
          setSelectedId(id);
          setFocusConnection(true);
          invalidate();
        }}
      />
    </div>
  );
}

/** 弹框里的一行：远程模型 id + 分类 + 是不是已经加过。 */
type RemoteModelRow = { id: string; category: ModelCategory; added: boolean; stale: boolean };

/**
 * 「获取模型列表」结果弹框：服务商的 /v1/models 会把对话 / 嵌入 / 重排 / 语音 / 生图
 * 一起返回，动辄几十上百条。这里按 id 前缀分组列出来，用户逐个「+」添加；
 * 顺带把本地配了、服务商已经不再返回的模型标成「失效」，可一键清理。
 *
 * 拉取失败不会走到这里（弹框只在拿到清单时打开）：空清单 + 一句上游报错，用户看不出
 * 该改什么，只会以为页面坏了。失败结论留在模型卡片上。
 */
function RemoteModelsDialog({
  open,
  onOpenChange,
  providerName,
  loading,
  remoteIds,
  models,
  busy,
  onAdd,
  onRemove,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  providerName: string;
  loading: boolean;
  remoteIds: string[];
  models: CloudModelEntry[];
  busy: boolean;
  onAdd: (ids: string[]) => void;
  onRemove: (ids: string[]) => void;
}) {
  const t = useT();
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState<ModelCategory | "all" | "stale">("all");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (open) {
      setSearch("");
      setTab("all");
      setCollapsed(new Set());
    }
  }, [open]);

  const haveSet = useMemo(() => new Set(models.map((m) => m.id)), [models]);
  const candidates = useMemo(
    () => remoteIds.map((id) => ({ id, category: classifyModelName(id), added: haveSet.has(id) })),
    [remoteIds, haveSet],
  );
  /** 本地配了、服务商这次没返回的模型（多半已下线）—— 清干净前先让用户看见。 */
  const stale = useMemo(
    () => (remoteIds.length > 0 ? models.filter((m) => !remoteIds.includes(m.id)) : []),
    [models, remoteIds],
  );
  const missing = candidates.filter((c) => !c.added).map((c) => c.id);

  const needle = search.trim().toLowerCase();
  const rows: RemoteModelRow[] = useMemo(() => {
    if (tab === "stale") {
      return stale.map((m) => ({
        id: m.id,
        category: classifyModelName(m.id),
        added: true,
        stale: true,
      }));
    }
    const base = tab === "all" ? candidates : candidates.filter((c) => c.category === tab);
    return base.map((c) => ({ ...c, stale: false }));
  }, [tab, candidates, stale]);
  const visible = needle ? rows.filter((r) => r.id.toLowerCase().includes(needle)) : rows;

  // 按 id 前缀（厂商 / 组织名）分组：一个服务商动辄上百个模型，分组才好找。
  const groups = useMemo(() => {
    const map = new Map<string, RemoteModelRow[]>();
    for (const r of visible) {
      const slash = r.id.indexOf("/");
      const key = slash > 0 ? r.id.slice(0, slash) : "";
      const bucket = map.get(key);
      if (bucket) bucket.push(r);
      else map.set(key, [r]);
    }
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [visible]);

  const tabCount = (value: ModelCategory | "all" | "stale") =>
    value === "stale"
      ? stale.length
      : value === "all"
        ? candidates.length
        : candidates.filter((c) => c.category === value).length;
  // 分类是固定的：云端有没有这一类、请求通不通，都照常展示（计数可能是 0），
  // 免得每次拉取回来 tab 条都在变，用户也分不清是自己没拉到还是这一类本来就没有。
  const tabValues: CategoryChipValue[] = [...MODEL_CATEGORIES.map((c) => c.value), "stale"];

  const toggleGroup = (key: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* 只在 ≥640px 放宽：小于断点时仍用 DialogContent 的默认宽度。
          宽度取 3xl 而不是 2xl：固定十颗分类条一行要 ~681px，2xl（内容宽 624px）会被
          折成两行，3xl 的内容宽 720px 才放得下；清单里的模型 id 也跟着宽裕些。 */}
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {t("cloud.pickTitle")}
            <span className="font-mono text-[10px] font-normal text-muted-foreground tabular-nums">
              {providerName}
            </span>
          </DialogTitle>
          <DialogDescription>{t("cloud.pickDesc")}</DialogDescription>
        </DialogHeader>

        {/* 弹框永远是同一套页面：工具栏 + 固定分类条 + 清单。
            拉取失败或没数据只是清单变空，不把整页换成报错。 */}
        <>
          {/* 工具栏：搜索 + 批量 */}
          <div className="flex items-center gap-2">
            <div className="relative min-w-0 flex-1">
              <Input
                placeholder={t("cloud.modelSearch")}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="h-8 rounded-lg pl-8 text-xs"
              />
              <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 opacity-50" />
            </div>
            {tab !== "stale" && (
              <Button
                variant="outline"
                size="sm"
                className="h-8 shrink-0 text-xs"
                disabled={busy || missing.length === 0}
                onClick={() => onAdd(missing)}
              >
                <PlusIcon data-icon="inline-start" className="size-3.5" />
                {t("cloud.addAll")}
              </Button>
            )}
            {stale.length > 0 && (
              <Button
                variant="outline"
                size="sm"
                className="h-8 shrink-0 text-xs text-muted-foreground hover:text-destructive"
                disabled={busy}
                onClick={() => onRemove(stale.map((m) => m.id))}
              >
                <Trash2Icon data-icon="inline-start" className="size-3.5" />
                {t("cloud.cleanStale")}
              </Button>
            )}
          </div>

          {/* 分类筛选：切 tab 只看一类，右边跟数量。固定十个分类，一行排不下就换行 */}
          <ModelCategoryChips values={tabValues} value={tab} countOf={tabCount} onChange={setTab} />

          {tab === "stale" && (
            <p className="text-[11px] text-muted-foreground">{t("cloud.staleHint")}</p>
          )}

          {/* 分组清单 */}
          <div className="max-h-[52vh] overflow-y-auto rounded-xl border">
            {groups.map(([group, items]) => {
              const groupMissing = items.filter((r) => !r.stale && !r.added).map((r) => r.id);
              const isCollapsed = collapsed.has(group);
              return (
                <div key={group || "__other"} className="border-b last:border-0">
                  <div className="sticky top-0 z-10 flex items-center gap-1.5 bg-muted/60 px-2 py-1 backdrop-blur">
                    <button
                      type="button"
                      onClick={() => toggleGroup(group)}
                      className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                    >
                      <ChevronDownIcon
                        className={cn(
                          "size-3.5 shrink-0 text-muted-foreground transition-transform",
                          isCollapsed && "-rotate-90",
                        )}
                      />
                      <span className="truncate text-[11px] font-medium">
                        {group || t("cloud.groupOther")}
                      </span>
                      <span className="shrink-0 font-mono text-[10px] text-muted-foreground tabular-nums">
                        {items.length}
                      </span>
                    </button>
                    {groupMissing.length > 1 && (
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        className="h-5 w-5 text-muted-foreground"
                        tooltip={t("cloud.addGroup")}
                        disabled={busy}
                        onClick={() => onAdd(groupMissing)}
                      >
                        <PlusIcon className="size-3" />
                      </Button>
                    )}
                  </div>
                  {!isCollapsed &&
                    items.map((row) => {
                      const slash = row.id.indexOf("/");
                      const label = slash > 0 ? row.id.slice(slash + 1) : row.id;
                      return (
                        <div
                          key={row.id}
                          data-remote-model={row.id}
                          className="flex items-center gap-2 px-2 py-1.5 pl-7 hover:bg-muted/40"
                        >
                          <ModelCategoryIcon
                            category={row.category}
                            label={t(`models.cat.${row.category}`)}
                          />
                          <span
                            className="min-w-0 flex-1 truncate font-mono text-[11px]"
                            title={row.id}
                          >
                            {label}
                          </span>
                          {row.stale ? (
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              className="h-6 w-6 shrink-0 text-muted-foreground hover:text-destructive"
                              tooltip={t("cloud.removeModel")}
                              disabled={busy}
                              onClick={() => onRemove([row.id])}
                            >
                              <Trash2Icon className="size-3.5" />
                            </Button>
                          ) : row.added ? (
                            <span className="flex shrink-0 items-center gap-1 text-[10px] text-muted-foreground">
                              <CheckIcon className="size-3" />
                              {t("cloud.pickAdded")}
                            </span>
                          ) : (
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              className="h-6 w-6 shrink-0 text-muted-foreground"
                              tooltip={t("cloud.addModel")}
                              disabled={busy}
                              onClick={() => onAdd([row.id])}
                            >
                              <PlusIcon className="size-3.5" />
                            </Button>
                          )}
                        </div>
                      );
                    })}
                </div>
              );
            })}
            {/* 清单为空分两种：正在拉、这一类本来就没有（拉不到清单根本不会打开弹框） */}
            {loading && (
              <div className="flex items-center justify-center gap-2 px-3 py-8 text-xs text-muted-foreground">
                <Spinner className="size-4" />
                {t("cloud.pickLoading")}
              </div>
            )}
            {!loading && visible.length === 0 && (
              <div className="flex flex-col items-center gap-2 px-3 py-8">
                <p className="text-center text-xs text-muted-foreground">
                  {needle
                    ? t("cloud.noModelMatch")
                    : tab === "stale"
                      ? t("cloud.staleEmpty")
                      : t("cloud.pickEmpty")}
                </p>
              </div>
            )}
          </div>
        </>

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            {t("common.done")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * 添加服务商弹窗：选预设厂商或填自定义名称，选完即创建。
 *
 * 创建只落一条服务商记录（未启用）：预设带官方 API 地址，自定义只存名称 ——
 * API 地址和密钥统一在右侧详情面板补填（失焦保存，密钥存好还会自动探测新模型），
 * 添加动作本身不再在弹窗里收集地址 / 密钥 / 拉模型清单。
 */

function AddProviderDialog({
  open,
  onOpenChange,
  existingIds,
  onAdded,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  existingIds: Set<string>;
  onAdded: (id: string) => void;
}) {
  const t = useT();
  const [search, setSearch] = useState("");
  const [customStep, setCustomStep] = useState(false);
  const [customName, setCustomName] = useState("");
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (open) {
      setSearch("");
      setCustomStep(false);
      setCustomName("");
      setError("");
      setCreating(false);
    }
  }, [open]);

  /** 创建服务商：预设按 presetId 落库（带官方地址），自定义只存名称，地址留到右侧面板填。 */
  const create = async (input: { presetId?: string; name?: string }) => {
    if (creating) return;
    setCreating(true);
    setError("");
    try {
      const created = await rpcClient.cloudProviderCreate(input);
      if (!created.ok || !created.id) {
        setError(created.error ?? t("cloud.enableFailed"));
        return;
      }
      onAdded(created.id);
      onOpenChange(false);
    } catch (e) {
      setError(String(e));
    }
    setCreating(false);
  };

  const needle = search.trim().toLowerCase();
  const presets = needle
    ? CLOUD_PRESETS.filter((p) => `${p.name} ${p.vendor}`.toLowerCase().includes(needle))
    : CLOUD_PRESETS;

  const submitCustom = () => {
    const name = customName.trim();
    if (!name) return;
    void create({ name });
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center justify-between gap-3">
            {customStep ? t("cloud.custom") : t("cloud.add")}
          </DialogTitle>
          {!customStep && <DialogDescription>{t("cloud.addDesc")}</DialogDescription>}
        </DialogHeader>

        {customStep ? (
          <div className="flex flex-col gap-3">
            <div className="flex items-center gap-3">
              <Label htmlFor="np-label" className="w-20 shrink-0 text-xs">
                {t("cloud.name")} <span className="text-destructive">*</span>
              </Label>
              <Input
                id="np-label"
                placeholder={t("cloud.namePh")}
                value={customName}
                onChange={(e) => setCustomName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && customName.trim()) submitCustom();
                }}
                autoFocus
                className="h-8 min-w-0 flex-1 text-xs"
              />
            </div>
            <p className="text-xs text-muted-foreground">{t("cloud.addAfterHint")}</p>
            {error && <p className="text-xs text-destructive">{error}</p>}
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            <div className="relative">
              <Input
                placeholder={t("cloud.search")}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="h-8 rounded-lg pl-8 text-xs"
              />
              <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 opacity-50" />
            </div>
            <div className="grid max-h-[440px] grid-cols-2 gap-2 overflow-y-auto">
              {presets.map((p) => {
                const added = existingIds.has(p.id);
                return (
                  <button
                    key={p.id}
                    type="button"
                    disabled={added || creating}
                    title={[p.name, p.vendor, p.note].filter(Boolean).join(" · ")}
                    onClick={() => void create({ presetId: p.id })}
                    className={cn(
                      "flex items-center gap-2.5 rounded-xl border px-3 py-2.5 text-left transition-colors",
                      added
                        ? "cursor-not-allowed opacity-50"
                        : "hover:border-primary/40 hover:bg-muted/60",
                    )}
                  >
                    <ProviderLogo provider={{ id: p.id, name: p.name }} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-xs font-medium">{p.name}</span>
                      <span className="block truncate text-[10px] text-muted-foreground">
                        {added ? t("cloud.added") : p.vendor}
                      </span>
                    </span>
                  </button>
                );
              })}
              {/* 自定义入口：填名称，地址 / 密钥创建后到右侧面板补 */}
              <button
                type="button"
                onClick={() => setCustomStep(true)}
                className="flex items-center gap-2.5 rounded-xl border border-dashed px-3 py-2.5 text-left transition-colors hover:border-primary/40 hover:bg-muted/60"
              >
                <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-muted">
                  <PlusIcon className="size-4 text-muted-foreground" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-medium">{t("cloud.custom")}</span>
                  <span className="block truncate text-[10px] text-muted-foreground">
                    {t("cloud.customHint")}
                  </span>
                </span>
              </button>
              {presets.length === 0 && (
                <p className="col-span-2 py-6 text-center text-xs text-muted-foreground">
                  {t("cloud.noProviders")}
                </p>
              )}
            </div>
            {error && <p className="text-xs text-destructive">{error}</p>}
          </div>
        )}

        <DialogFooter>
          {customStep && (
            <Button variant="ghost" size="sm" onClick={() => setCustomStep(false)}>
              {t("common.back")}
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            {t("common.cancel")}
          </Button>
          {customStep && (
            <Button size="sm" onClick={submitCustom} disabled={!customName.trim() || creating}>
              {creating ? <Spinner data-icon="inline-start" /> : null}
              {t("cloud.create")}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
/**
 * Anthropic / Claude Code 端点独立展示区 —— 在网络页顶部集中展示：
 * ① Anthropic API 服务商状态（是否已配置/启用）
 * ② Claude Code 三档模型（Opus / Sonnet / Haiku）
 * ③ 端点关系（Claude Code → 本地网关 → Anthropic API 上游）
 *
 * 此前 Anthropic API 在本页服务商列表里（普通一行），Claude Code 在集成页（开发者专属），
 * 用户要理解端点关系得在两个 tab 间跳。这里把它们合并展示，普通用户也可见。
 */
function ClaudeEndpointSection({
  providers,
  settings,
}: {
  providers: CloudProviderInfo[];
  settings: Record<string, string> | undefined;
}) {
  const t = useT();
  const queryClient = useQueryClient();
  const anthropic = providers.find((p) => p.id === "anthropic");
  const hasKey = !!anthropic?.hasApiKey;
  const enabled = !!anthropic?.enabled;

  const opusModel = settings?.LAUNCHER_CLAUDE_OPUS ?? "";
  const sonnetModel = settings?.LAUNCHER_CLAUDE_SONNET ?? "";
  const haikuModel = settings?.LAUNCHER_CLAUDE_HAIKU ?? "";

  const saveMutation = useMutation({
    mutationFn: (patch: Record<string, string>) => rpcClient.updateSettings({ settings: patch }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
  });

  const tiers = [
    { key: "LAUNCHER_CLAUDE_OPUS", label: "Opus", value: opusModel },
    { key: "LAUNCHER_CLAUDE_SONNET", label: "Sonnet", value: sonnetModel },
    { key: "LAUNCHER_CLAUDE_HAIKU", label: "Haiku", value: haikuModel },
  ];

  return (
    <div className="rounded-xl border bg-card p-4">
      <div className="flex items-center gap-2">
        <TerminalIcon className="size-4 text-[#d97757]" />
        <h3 className="text-sm font-semibold">{t("cloud.claude.title")}</h3>
        {enabled && hasKey ? (
          <span className="flex items-center gap-1 rounded-full bg-success-emphasis/10 px-2 py-0.5 text-[10px] font-medium text-success-intense dark:text-success-strong">
            <CheckIcon className="size-3" /> {t("cloud.claude.ready")}
          </span>
        ) : (
          <span className="rounded-full bg-amber-500/10 px-2 py-0.5 text-[10px] font-medium text-amber-600 dark:text-amber-400">
            {t("cloud.claude.notReady")}
          </span>
        )}
      </div>

      <div className="mt-3 grid grid-cols-2 gap-4">
        {/* 左：Anthropic API 状态 */}
        <div className="flex flex-col gap-1.5">
          <p className="text-xs font-medium text-muted-foreground">{t("cloud.claude.apiStatus")}</p>
          <div className="flex items-center gap-2 text-xs">
            <span
              className={cn(
                "size-2 rounded-full",
                hasKey ? "bg-success-emphasis" : "bg-muted-foreground/30",
              )}
            />
            <span>{hasKey ? t("cloud.claude.keyConfigured") : t("cloud.claude.keyMissing")}</span>
          </div>
          {anthropic && (
            <p className="font-mono text-[10px] text-muted-foreground/70">{anthropic.baseUrl}</p>
          )}
          {!anthropic && (
            <p className="text-[10px] text-muted-foreground/70">{t("cloud.claude.notAdded")}</p>
          )}
        </div>

        {/* 右：Claude Code 模型档位 */}
        <div className="flex flex-col gap-1.5">
          <p className="text-xs font-medium text-muted-foreground">
            {t("cloud.claude.launcherTiers")}
          </p>
          <div className="flex flex-col gap-1">
            {tiers.map((tier) => (
              <div key={tier.key} className="flex items-center gap-2">
                <Label className="w-14 shrink-0 text-[10px] text-muted-foreground">
                  {tier.label}
                </Label>
                <Input
                  value={tier.value}
                  placeholder={tier.label === "Sonnet" ? "claude-sonnet-4" : ""}
                  onChange={(e) => {
                    saveMutation.mutate({ [tier.key]: e.target.value });
                  }}
                  className="h-6 flex-1 font-mono text-[10px]"
                />
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* 端点关系说明 */}
      <div className="mt-3 flex items-start gap-2 rounded-lg bg-muted/40 p-2">
        <InfoIcon className="mt-0.5 size-3.5 shrink-0 text-muted-foreground/60" />
        <p className="text-[10px] leading-relaxed text-muted-foreground/80">
          {t("cloud.claude.endpointHint")}
        </p>
      </div>
    </div>
  );
}
