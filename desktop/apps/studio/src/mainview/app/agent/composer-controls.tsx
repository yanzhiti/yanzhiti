import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpenIcon,
  BrainIcon,
  CheckIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  CircleIcon,
  ClipboardListIcon,
  CpuIcon,
  EyeIcon,
  GraduationCapIcon,
  MessageCircleIcon,
  RouteIcon,
  SparklesIcon,
  TargetIcon,
  ZapIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { useAgentStore } from "@stores/agent";
import { useChatStore } from "@stores/chat";
import { useT } from "@stores/ui-lang";
import { PiTip } from "./pi-tip";
import type { AgentMode } from "../../../bun/agent";
import type { ApprovalMode } from "../../../bun/permissions";
import type { ChatModelOption } from "../../../bun/chat-model";

/** 推理等级：与主进程 `AGENT_THINKING_LEVELS` 一一对应，顺序也一致。 */
export const THINKING_LEVELS = ["off", "minimal", "low", "medium", "high", "xhigh", "max"] as const;
export type ThinkingLevel = (typeof THINKING_LEVELS)[number];

const MODE_ORDER: AgentMode[] = ["chat", "agent", "plan", "goal"];
const MODE_ICON: Record<AgentMode, typeof SparklesIcon> = {
  chat: MessageCircleIcon,
  agent: ZapIcon,
  plan: ClipboardListIcon,
  goal: TargetIcon,
};

/** 授权模式在界面上的顺序：从严到宽再回到只读，常用的三档排前面。 */
const APPROVAL_ORDER: ApprovalMode[] = ["manual", "smart", "auto", "strict"];

const APPROVAL_ICON: Record<ApprovalMode, typeof CircleIcon> = {
  manual: CircleIcon,
  smart: CheckIcon,
  auto: ZapIcon,
  strict: CircleIcon,
};

/** useDismiss 的默认豁免集合：空且引用稳定，避免每次渲染重建导致监听器反复绑定。 */
const NO_EXTRA_INSIDE: readonly RefObject<HTMLElement | null>[] = [];

/**
 * 点开菜单后：点外面 / 按 Esc 关掉。
 * 菜单是绝对定位在触发按钮旁边的普通节点（不走 portal），所以挂在面板根上监听即可。
 *
 * extraInsideRefs：触发器与浮层分离时（例如可用工具面板在卡片区、扳手按钮在工具条），
 * 点触发器会被本 hook 误判成"点外部"——先 close 再被按钮 onClick 反过来 toggle，
 * 结果是按钮点不动。把触发器 ref 传进来，点它内部就不算外部，按钮自己负责开/关。
 * 缺省为空数组，既有调用点行为不变。
 */
export function useDismiss(
  open: boolean,
  close: () => void,
  extraInsideRefs: readonly RefObject<HTMLElement | null>[] = NO_EXTRA_INSIDE,
) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      const node = event.target as Node | null;
      if (!node) return;
      if (ref.current?.contains(node)) return;
      // 触发器等豁免节点：点它们不算"点外部"，由它们自己的 onClick 处理开/关
      for (const inside of extraInsideRefs) {
        if (inside.current?.contains(node)) return;
      }
      close();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    window.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, close, extraInsideRefs]);
  return ref;
}

/** 当前推理等级（设置项，主进程侧已校验）。 */
export function useThinkingLevel() {
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const raw = (data?.settings?.AGENT_THINKING_LEVEL ?? "off") as ThinkingLevel;
  const level = THINKING_LEVELS.includes(raw) ? raw : "off";

  const mutation = useMutation({
    mutationFn: (next: ThinkingLevel) => rpcClient.setAgentThinkingLevel({ level: next }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["settings"] }),
  });

  return { level, setLevel: (next: ThinkingLevel) => mutation.mutate(next) };
}

/** 当前授权模式。 */
export function useApprovalMode() {
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ["agent-permissions"],
    queryFn: () => rpcClient.getAgentPermissions(undefined),
  });
  const mode = data?.mode ?? "smart";
  const mutation = useMutation({
    mutationFn: (next: ApprovalMode) => rpcClient.setAgentApprovalMode({ mode: next }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-permissions"] }),
  });
  return { mode, setMode: (next: ApprovalMode) => mutation.mutate(next) };
}

/** 专业指导模式开关（设置项，全局持久化）。 */
export function useProGuide() {
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const on = (data?.settings?.AGENT_PRO_GUIDE ?? "0") === "1";
  const mutation = useMutation({
    mutationFn: (next: boolean) =>
      rpcClient.updateSettings({ settings: { AGENT_PRO_GUIDE: next ? "1" : "0" } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["settings"] }),
  });
  return { on, set: (next: boolean) => mutation.mutate(next) };
}

/**
 * 模式选择下拉框：点开列出所有模式（Chat / Agent / Plan / Goal），选中即切。
 * 与授权模式下拉框同一套交互（useDismiss + pi-menu），视觉上也保持一致。
 */
export function ModeChip({ mode, disabled }: { mode: AgentMode; disabled?: boolean }) {
  const t = useT();
  const queryClient = useQueryClient();
  const running = useAgentStore((s) => s.running);
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const ref = useDismiss(open, close);
  const Icon = MODE_ICON[mode];

  const mutation = useMutation({
    mutationFn: async (next: AgentMode) => {
      await rpcClient.updateSettings({ settings: { AGENT_MODE: next } });
      return next;
    },
    onSuccess: (next) => {
      useAgentStore.getState().setMode(next);
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["agent-tools", next] });
    },
  });

  const label = t(`agent.mode.${mode}`);

  return (
    <div ref={ref} className="pi-tip-host" style={{ position: "relative" }}>
      <PiTip label={t("agent.mode.title")}>
        <button
          type="button"
          className={`pi-icon-btn composer-mode-chip${open ? " active" : ""}`}
          data-planning={mode === "plan" && (running ? "true" : undefined)}
          disabled={disabled || mutation.isPending}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-label={t("agent.mode.title")}
          onClick={() => setOpen((v) => !v)}
        >
          <span className="composer-mode-face" key={mode}>
            <Icon size={14} aria-hidden />
            <span className="composer-mode-label">{label}</span>
          </span>
          <ChevronDownIcon size={12} aria-hidden />
        </button>
      </PiTip>

      {open && (
        <div
          className="pi-menu"
          role="menu"
          style={{
            left: 0,
            bottom: "calc(100% + 6px * var(--ui-scale))",
            width: "min(calc(260px * var(--ui-scale)), calc(100vw - 24px))",
          }}
        >
          {MODE_ORDER.map((candidate) => {
            const CandidateIcon = MODE_ICON[candidate];
            return (
              <button
                key={candidate}
                type="button"
                role="menuitemradio"
                aria-checked={mode === candidate}
                className={`pi-menu-item${mode === candidate ? " active" : ""}`}
                disabled={mutation.isPending}
                onClick={() => {
                  close();
                  mutation.mutate(candidate);
                }}
              >
                <CandidateIcon
                  size={14}
                  aria-hidden
                  style={{ flex: "none", color: "var(--ds-text-secondary)" }}
                />
                <span style={{ minWidth: 0, flex: 1 }}>
                  <span style={{ display: "block" }}>{t(`agent.mode.${candidate}`)}</span>
                  <span
                    style={{
                      display: "block",
                      fontSize: "calc(11px * var(--ui-scale))",
                      color: "var(--ds-text-muted)",
                    }}
                  >
                    {t(`agent.mode.${candidate}.hint`)}
                  </span>
                </span>
                {mode === candidate ? <CheckIcon size={13} className="pi-menu-check" /> : null}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** 授权模式胶囊：每次编辑 / 允许编辑 / 全自动 / 只读。 */
export function PermissionChip({ mode, disabled }: { mode: ApprovalMode; disabled?: boolean }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const ref = useDismiss(open, close);
  const { setMode } = useApprovalMode();

  const label = t(`agent.permission.mode.${mode}`);

  return (
    <div ref={ref} className="pi-tip-host" style={{ position: "relative" }}>
      <PiTip label={t("agent.permission.title")}>
        <button
          type="button"
          className={`pi-icon-btn${open ? " active" : ""}`}
          disabled={disabled}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-label={t("agent.permission.title")}
          onClick={() => setOpen((v) => !v)}
        >
          <span>{label}</span>
          <ChevronDownIcon size={12} aria-hidden />
        </button>
      </PiTip>

      {open && (
        <div
          className="pi-menu"
          style={{
            left: 0,
            bottom: "calc(100% + 6px * var(--ui-scale))",
            width: "min(calc(260px * var(--ui-scale)), calc(100vw - 24px))",
          }}
          role="menu"
        >
          {APPROVAL_ORDER.map((candidate) => {
            const Icon = APPROVAL_ICON[candidate];
            return (
              <button
                key={candidate}
                type="button"
                role="menuitemradio"
                aria-checked={mode === candidate}
                className={`pi-menu-item${mode === candidate ? " active" : ""}`}
                onClick={() => {
                  close();
                  setMode(candidate);
                }}
              >
                <Icon
                  size={14}
                  aria-hidden
                  style={{ flex: "none", color: "var(--ds-text-secondary)" }}
                />
                <span style={{ minWidth: 0, flex: 1 }}>
                  <span style={{ display: "block" }}>
                    {t(`agent.permission.mode.${candidate}`)}
                  </span>
                  <span
                    style={{
                      display: "block",
                      fontSize: "calc(11px * var(--ui-scale))",
                      color: "var(--ds-text-muted)",
                    }}
                  >
                    {t(`agent.permission.mode.${candidate}.hint`)}
                  </span>
                </span>
                {mode === candidate ? <CheckIcon size={13} className="pi-menu-check" /> : null}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/**
 * 知识库挂载胶囊：多选「这次对话要用哪些知识库」，写进设置 `AGENT_KB_IDS`。
 *
 * 主进程每轮把挂载的库名注入系统提示（`mountedKbPromptSection`），模型用
 * `knowledge_search` 的 kb 参数限定检索范围；一个都不挂 = 不注入，检索不受限
 * （可搜全部库）。挂在输入框工具条上，与授权 / 模式胶囊同一排 —— 挂库是
 * 「这轮对话用什么资料」的决定，属于发送前的现场选项，不该藏进设置页。
 */
export function KnowledgeChip({ disabled }: { disabled?: boolean }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const ref = useDismiss(open, close);

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const kbQuery = useQuery({
    queryKey: ["kb-list"],
    queryFn: () => rpcClient.kbList(undefined),
    enabled: open,
  });
  const kbs = useMemo(() => kbQuery.data?.kbs ?? [], [kbQuery.data]);

  const mounted = useMemo(() => {
    try {
      const parsed = JSON.parse(settingsData?.settings?.AGENT_KB_IDS ?? "[]");
      if (!Array.isArray(parsed)) return [] as number[];
      return parsed.filter((n): n is number => typeof n === "number");
    } catch {
      return [] as number[];
    }
  }, [settingsData]);

  const mutation = useMutation({
    mutationFn: (ids: number[]) =>
      rpcClient.updateSettings({ settings: { AGENT_KB_IDS: JSON.stringify(ids) } }),
    // 挂载结果进系统提示：改完必须让下一轮拿到新提示。
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["settings"] }),
  });

  const toggle = (id: number) => {
    const next = mounted.includes(id) ? mounted.filter((x) => x !== id) : [...mounted, id];
    mutation.mutate(next);
  };

  return (
    <div ref={ref} className="pi-tip-host" style={{ position: "relative" }}>
      <PiTip label={mounted.length > 0 ? t("agent.kb.hint") : t("agent.kb.offHint")}>
        <button
          type="button"
          className={`pi-icon-btn${open || mounted.length > 0 ? " active" : ""}`}
          disabled={disabled}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-label={t("agent.kb.title")}
          onClick={() => setOpen((v) => !v)}
        >
          <BookOpenIcon size={14} aria-hidden />
          {mounted.length > 0 ? <span>{mounted.length}</span> : null}
        </button>
      </PiTip>

      {open && (
        <div
          className="pi-menu"
          role="menu"
          style={{
            left: 0,
            bottom: "calc(100% + 6px * var(--ui-scale))",
            width: "min(calc(280px * var(--ui-scale)), calc(100vw - 24px))",
          }}
        >
          <div className="pi-menu-heading">{t("agent.kb.title")}</div>
          <div className="pi-menu-scroll" style={{ maxHeight: "calc(220px * var(--ui-scale))" }}>
            {kbs.map((kb) => {
              const checked = mounted.includes(kb.id);
              return (
                <button
                  key={kb.id}
                  type="button"
                  role="menuitemcheckbox"
                  aria-checked={checked}
                  className={`pi-menu-item${checked ? " active" : ""}`}
                  disabled={mutation.isPending}
                  onClick={() => toggle(kb.id)}
                >
                  <BookOpenIcon
                    size={14}
                    aria-hidden
                    style={{ flex: "none", color: "var(--ds-text-secondary)" }}
                  />
                  <span
                    style={{
                      minWidth: 0,
                      flex: 1,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {kb.name}
                  </span>
                  <span
                    style={{
                      flex: "none",
                      fontSize: "calc(11px * var(--ui-scale))",
                      color: "var(--ds-text-muted)",
                    }}
                  >
                    {t("agent.kb.docCount", { count: String(kb.docCount) })}
                  </span>
                  {checked ? <CheckIcon size={13} className="pi-menu-check" /> : null}
                </button>
              );
            })}
            {kbQuery.isLoading ? (
              <p className="pi-menu-empty">{t("agent.loading")}</p>
            ) : kbs.length === 0 ? (
              <p className="pi-menu-empty">{t("agent.kb.empty")}</p>
            ) : null}
          </div>
          {mounted.length > 0 ? (
            <>
              <div className="pi-menu-sep" />
              <button
                type="button"
                className="pi-menu-item"
                disabled={mutation.isPending}
                onClick={() => mutation.mutate([])}
              >
                <span style={{ flex: 1 }}>{t("agent.kb.clear")}</span>
              </button>
            </>
          ) : null}
          <p className="pi-menu-heading">{t("agent.kb.menuHint")}</p>
        </div>
      )}
    </div>
  );
}

/**
 * 专业指导模式开关：点击切换开/关，开启后向 agent system prompt 注入阶梯式执行规范
 * （范围锁定 / 先搜后做 / 专家级差距分析 / 基线优先 / kill switch / 消歧阶梯）。
 *
 * 做成单个图标按钮（与工具按钮同款），开启时高亮 + 悬浮提示展示完整说明 ——
 * 它是「这轮要不要按执行规范跑」的现场决定，与模式 / 授权 / 知识库同一排。
 */
export function ProGuideChip({ disabled }: { disabled?: boolean }) {
  const t = useT();
  const { on, set } = useProGuide();
  return (
    <PiTip
      label={
        on ? `${t("agent.proGuide.title")} · ${t("agent.proGuide.on")}` : t("agent.proGuide.hint")
      }
    >
      <button
        type="button"
        className={`pi-icon-btn${on ? " active" : ""}`}
        disabled={disabled}
        aria-pressed={on}
        aria-label={t("agent.proGuide.title")}
        onClick={() => set(!on)}
      >
        <GraduationCapIcon size={14} aria-hidden />
      </button>
    </PiTip>
  );
}

/**
 * 模型 + 推理等级选择器。
 *
 * 做成「一个胶囊装两件事 → 点开是两级菜单」，和参考实现一致：模型和推理等级都是
 * 「这一轮发给谁、花多少算力」，属于同一类决定，拆成两个按钮会让工具条多一个入口
 * 却没有更多信息。
 */
export function ModelThinkingPicker({ disabled }: { disabled?: boolean }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<"root" | "model" | "thinking">("root");
  const [query, setQuery] = useState("");
  const close = useCallback(() => setOpen(false), []);
  const ref = useDismiss(open, close);
  const searchRef = useRef<HTMLInputElement>(null);

  const { level, setLevel } = useThinkingLevel();

  // 挂载即取，不等点开：胶囊上要常驻显示当前模型，等点开再拉会让启动后的
  // 胶囊一直显示「未配置模型」，直到用户点一次下拉框。
  const modelsQuery = useQuery({
    queryKey: ["chat-models"],
    queryFn: () => rpcClient.listChatModels(undefined),
  });
  const models = useMemo(() => modelsQuery.data?.models ?? [], [modelsQuery.data]);
  const active = models.find((m) => m.isActive);

  const switchMutation = useMutation({
    mutationFn: (option: {
      type: "local" | "api";
      value: string;
      providerId?: string;
      label?: string;
    }) => rpcClient.selectChatModel(option),
    onSuccess: (data, option) => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["chat-models"] });
      setOpen(false);
      if (data?.ok && option.label) {
        const cid = useChatStore.getState().activeConversationId;
        if (cid != null) {
          rpcClient
            .updateConversationModel({ conversationId: cid, modelId: option.label })
            .catch(() => {});
          queryClient.invalidateQueries({ queryKey: ["conversation", cid] });
        }
      }
      if (data && !data.ok)
        useAgentStore.getState().setModelNotice(data.error ?? t("chat.modelSwitchFailed"));
    },
    onError: (error: unknown) => {
      setOpen(false);
      useAgentStore.getState().setModelNotice(String(error));
    },
  });

  // 按「本地 / 各云端厂商」分组：同名模型散在十几行里没法选。
  const groups = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    const buckets = new Map<string, { label: string; items: ChatModelOption[] }>();
    for (const model of models) {
      if (
        keyword &&
        !model.label.toLowerCase().includes(keyword) &&
        !model.value.toLowerCase().includes(keyword)
      ) {
        continue;
      }
      const key = model.type === "local" ? "__local" : (model.providerId ?? "__cloud");
      const label =
        model.type === "local"
          ? t("agent.model.localGroup")
          : (model.providerName ?? t("agent.model.cloudGroup"));
      const bucket = buckets.get(key) ?? { label, items: [] };
      bucket.items.push(model);
      buckets.set(key, bucket);
    }
    return [...buckets.values()];
  }, [models, query, t]);

  // 首次拉取完成前显示「加载中」，避免闪一帧「未配置模型」误导用户。
  const modelLabel = modelsQuery.isPending
    ? t("agent.loading")
    : (active?.label ?? t("agent.model.none"));
  const levelLabel = t(`agent.reasoning.${level}`);

  useEffect(() => {
    if (open && view === "model") {
      const frame = requestAnimationFrame(() => searchRef.current?.focus());
      return () => cancelAnimationFrame(frame);
    }
  }, [open, view]);

  return (
    <div ref={ref} className="pi-tip-host" style={{ position: "relative" }}>
      <PiTip label={`${modelLabel} · ${t("agent.reasoning.title")}: ${levelLabel}`}>
        <button
          type="button"
          className={`pi-icon-btn composer-model-chip${open ? " active" : ""}`}
          disabled={disabled}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-label={t("agent.model.title")}
          onClick={() => {
            if (!open) {
              setView("root");
              setQuery("");
            }
            setOpen((v) => !v);
          }}
        >
          <CpuIcon size={14} aria-hidden />
          <span className="pi-model-name">{modelLabel}</span>
          {level !== "off" ? (
            <>
              <span className="pi-model-dot" aria-hidden>
                ·
              </span>
              <span className="pi-model-level">{levelLabel}</span>
            </>
          ) : null}
          <ChevronDownIcon size={12} aria-hidden />
        </button>
      </PiTip>

      {open && (
        <div
          className="pi-menu"
          role="menu"
          style={{
            right: 0,
            bottom: "calc(100% + 6px * var(--ui-scale))",
            width: "min(calc(300px * var(--ui-scale)), calc(100vw - 24px))",
            transformOrigin: "bottom right",
          }}
        >
          {view === "root" ? (
            <>
              <button
                type="button"
                role="menuitem"
                className="pi-menu-entry"
                aria-haspopup="menu"
                onClick={() => setView("model")}
              >
                <CpuIcon size={14} aria-hidden />
                <span className="pi-menu-entry-label">{t("agent.model.title")}</span>
                <span className="pi-menu-entry-value" title={modelLabel}>
                  {modelLabel}
                </span>
                <ChevronRightIcon size={14} aria-hidden />
              </button>
              <button
                type="button"
                role="menuitem"
                className="pi-menu-entry"
                aria-haspopup="menu"
                onClick={() => setView("thinking")}
              >
                <BrainIcon size={14} aria-hidden />
                <span className="pi-menu-entry-label">{t("agent.reasoning.title")}</span>
                <span className="pi-menu-entry-value">{levelLabel}</span>
                <ChevronRightIcon size={14} aria-hidden />
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                role="menuitem"
                className="pi-menu-back"
                onClick={() => setView("root")}
              >
                <ChevronLeftIcon size={14} aria-hidden />
                <span>
                  {view === "model" ? t("agent.model.title") : t("agent.reasoning.title")}
                </span>
              </button>
              <div className="pi-menu-sep" />

              {view === "model" ? (
                <>
                  <label className="pi-menu-search">
                    <SearchGlyph />
                    <input
                      ref={searchRef}
                      type="text"
                      value={query}
                      spellCheck={false}
                      autoCorrect="off"
                      autoCapitalize="off"
                      placeholder={t("agent.model.search")}
                      aria-label={t("agent.model.search")}
                      onChange={(event) => setQuery(event.target.value)}
                    />
                  </label>
                  <div className="pi-menu-scroll">
                    {groups.map((group) => (
                      <div
                        key={group.label}
                        className="pi-menu-group"
                        role="group"
                        aria-label={group.label}
                      >
                        <div className="pi-menu-group-label">{group.label}</div>
                        {group.items.map((model) => {
                          const isActive = model.isActive;
                          return (
                            <button
                              key={`${model.type}:${model.value}:${model.providerId ?? ""}`}
                              type="button"
                              role="menuitemradio"
                              aria-checked={isActive}
                              title={model.detail ?? model.label}
                              className={`pi-menu-item${isActive ? " active" : ""}`}
                              disabled={switchMutation.isPending}
                              onClick={() =>
                                switchMutation.mutate({
                                  type: model.type,
                                  value: model.value,
                                  providerId: model.providerId,
                                  label: model.label,
                                })
                              }
                            >
                              <span className="pi-menu-option-main">
                                <span className="pi-menu-option-name">{model.label}</span>
                                <span className="pi-menu-option-meta">
                                  {model.engine ? (
                                    <span className="pi-menu-badge">{model.engine}</span>
                                  ) : null}
                                </span>
                              </span>
                              {isActive ? (
                                <CheckIcon size={14} className="pi-menu-check" aria-hidden />
                              ) : null}
                            </button>
                          );
                        })}
                      </div>
                    ))}
                    {groups.length === 0 ? (
                      <div className="pi-menu-empty">
                        {modelsQuery.isLoading ? t("agent.loading") : t("agent.model.empty")}
                      </div>
                    ) : null}
                  </div>
                </>
              ) : (
                <>
                  <div className="pi-menu-heading">
                    {t("agent.reasoning.supportedBy", { model: modelLabel })}
                  </div>
                  <div className="pi-menu-scroll">
                    {THINKING_LEVELS.map((candidate) => (
                      <button
                        key={candidate}
                        type="button"
                        role="menuitemradio"
                        aria-checked={level === candidate}
                        className={`pi-menu-item${level === candidate ? " active" : ""}`}
                        style={{
                          minHeight: "calc(34px * var(--ui-scale))",
                          padding: "calc(7px * var(--ui-scale)) calc(10px * var(--ui-scale))",
                        }}
                        onClick={() => {
                          close();
                          setLevel(candidate);
                        }}
                      >
                        <span style={{ flex: 1 }}>{t(`agent.reasoning.${candidate}`)}</span>
                        {level === candidate ? (
                          <CheckIcon size={14} className="pi-menu-check" aria-hidden />
                        ) : null}
                      </button>
                    ))}
                  </div>
                </>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

function SearchGlyph() {
  return (
    <svg
      width="13"
      height="13"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      aria-hidden
    >
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-3.5-3.5" />
    </svg>
  );
}

const RING_RADIUS = 9;
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

function formatTokens(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(value >= 10_000_000 ? 0 : 1)}M`;
  if (value >= 10_000) return `${Math.round(value / 1000)}k`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)}k`;
  return String(value);
}

/**
 * 上下文占用水位（Token 使用情况）。
 *
 * 环上是「已用 / 预算」的百分比，点开才是明细 —— 这条信息在工具条上需要的是
 * 「还能塞多少」，而不是一串数字。明细里的输入 / 输出 / 缓存 / 思考来自服务端
 * 实测用量（`chatStats`），没有实测值时整块不显示，而不是拿估算值冒充。
 */
export function ContextInspector({ conversationId }: { conversationId: number }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const ref = useDismiss(open, close);

  const live = useChatStore((s) => s.contextUsage[conversationId]);
  const stats = useChatStore((s) => s.messageStats);
  // 运行中每 1.5s 轮询一次：工具步骤只存在于内存 transcript，回合结束才落库，
  // 不轮询的话整个运行期间占用环都停在上一轮的值（新会话就是 0%）。
  const running = useAgentStore((s) => s.running);

  const usageQuery = useQuery({
    queryKey: ["agent-context-usage", conversationId],
    queryFn: () => rpcClient.getAgentContextUsage({ conversationId }),
    staleTime: 0,
    refetchInterval: running ? 1500 : false,
  });

  // 运行中以后端实时值为准（store 里的 live 是上一轮收尾时写的）；空闲时优先 live
  // （它就是本轮收尾的准确值），没有再回落到查询结果。
  const usage = (running ? (usageQuery.data ?? live) : (live ?? usageQuery.data)) ?? null;

  // 最近一条有实测用量的消息：输入 / 输出 / 缓存 / 思考只有它给得出。
  const lastStats = useMemo(() => {
    const all = Object.values(stats);
    return all.length > 0 ? all[all.length - 1] : null;
  }, [stats]);

  if (!usage) return null;

  const level = usage.percent >= 90 ? "critical" : usage.percent >= 70 ? "warning" : "comfortable";
  // percent 可能因后端数据缺失/解析失败为 NaN，Math.min(1, NaN) 仍是 NaN，
  // 会让 strokeDashoffset 收到 NaN（React 告警、渲染异常）。回退 0（满环）。
  const usedRatio = Number.isFinite(usage.percent) ? Math.min(1, usage.percent / 100) : 0;
  const remaining = usage.remainingTokens;

  const throughput =
    lastStats && lastStats.outputTokens != null && lastStats.generationMs
      ? Math.round((lastStats.outputTokens / lastStats.generationMs) * 1000)
      : null;
  const cacheRate =
    lastStats?.inputTokens && lastStats.cachedTokens != null && lastStats.inputTokens > 0
      ? Math.round((lastStats.cachedTokens / lastStats.inputTokens) * 100)
      : null;
  const hasProviderUsage = Boolean(
    lastStats && (lastStats.inputTokens != null || lastStats.outputTokens != null),
  );

  return (
    <div ref={ref} className="ctx" data-level={level} data-open={open ? "true" : "false"}>
      <button
        type="button"
        className="ctx-trigger"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={t("agent.context.title")}
        onClick={() => setOpen((v) => !v)}
      >
        <svg className="ctx-ring" viewBox="0 0 24 24" aria-hidden>
          <circle className="ctx-ring-track" cx="12" cy="12" r={RING_RADIUS} />
          <circle
            className="ctx-ring-progress"
            cx="12"
            cy="12"
            r={RING_RADIUS}
            strokeDasharray={RING_CIRCUMFERENCE}
            strokeDashoffset={RING_CIRCUMFERENCE * (1 - usedRatio)}
          />
        </svg>
        <span className="ctx-ring-value">{usage.percent}%</span>
      </button>

      {open ? (
        <div className="ctx-pop" role="dialog" aria-label={t("agent.context.title")}>
          <div className="ctx-row">
            <strong className="ctx-big">
              {t("agent.context.left", { count: formatTokens(remaining) })}
            </strong>
            <strong className="ctx-big-pct">{usage.percent}%</strong>
          </div>

          <div className="ctx-section ctx-row">
            <span className="ctx-label">{t("agent.context.window")}</span>
            <strong className="ctx-value">
              {formatTokens(usage.usedTokens)} / {formatTokens(usage.windowTokens)}
            </strong>
            <span className="ctx-weak">
              {usage.source === "usage" ? "" : t("agent.context.estimate")}
            </span>
          </div>

          <div className="ctx-section">
            <div className="ctx-kpi">
              <span className="ctx-label">{t("agent.context.budget")}</span>
              <strong className="ctx-value">{formatTokens(usage.budgetTokens)}</strong>
            </div>
            <div className="ctx-kpi">
              <span className="ctx-label">{t("agent.context.used")}</span>
              <strong className="ctx-value">{formatTokens(usage.usedTokens)}</strong>
            </div>
            {throughput != null ? (
              <div className="ctx-kpi">
                <span className="ctx-label">{t("agent.context.throughput")}</span>
                <strong className="ctx-value">{throughput} tok/s</strong>
              </div>
            ) : null}
          </div>

          {hasProviderUsage || lastStats?.toolCalls != null ? (
            <div className="ctx-section">
              <div className="ctx-summary-row">
                <strong className="ctx-label">{t("agent.context.provider")}</strong>
                <span className="ctx-values">
                  {lastStats?.inputTokens != null ? (
                    <span className="ctx-value">
                      {t("agent.context.input")} {formatTokens(lastStats.inputTokens)}
                    </span>
                  ) : null}
                  {lastStats?.outputTokens != null ? (
                    <span className="ctx-value">
                      {t("agent.context.output")} {formatTokens(lastStats.outputTokens)}
                    </span>
                  ) : null}
                  {lastStats?.cachedTokens != null ? (
                    <span className="ctx-value">
                      {t("agent.context.cacheRead")} {formatTokens(lastStats.cachedTokens)}
                    </span>
                  ) : null}
                  {cacheRate != null ? (
                    <span className="ctx-value">
                      {t("agent.context.cacheRate")} {cacheRate}%
                    </span>
                  ) : null}
                  {lastStats?.reasoningTokens != null ? (
                    <span className="ctx-value">
                      {t("agent.context.reasoning")} {formatTokens(lastStats.reasoningTokens)}
                    </span>
                  ) : null}
                </span>
              </div>
              <div className="ctx-summary-row">
                <strong className="ctx-label">{t("agent.context.tools")}</strong>
                <span className="ctx-values">
                  {lastStats?.toolCalls
                    ? t("agent.context.toolsSummary", {
                        calls: String(lastStats.toolCalls),
                        steps: String(lastStats.steps ?? 0),
                      })
                    : t("agent.context.noTools")}
                </span>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
/**
 * 工具路由胶囊：三态切换 off（关）/ shadow（旁听）/ trim（加速）。
 *
 * 背后是主进程的小模型 choice 路由（agent-router.ts）：用一个很小的本地
 * 分类模型在每轮发送前预判「该用哪个工具」。trim 模式把不相关的工具说明
 * 从大模型的输入里裁掉 —— 大模型要读的东西变少，第一个字出来得更快。
 * 挂在输入框工具条上（和授权 / 模式胶囊同一排）：这是「这轮怎么发请求」
 * 的现场选项。小模型没配置时 trim 也不生效（主进程自动放行全量），所以
 * 这里不禁用，只在菜单里提示一句。
 */
const ROUTER_ORDER: ("off" | "shadow" | "trim")[] = ["off", "shadow", "trim"];
const ROUTER_ICON: Record<"off" | "shadow" | "trim", typeof RouteIcon> = {
  off: CircleIcon,
  shadow: EyeIcon,
  trim: ZapIcon,
};

export function RouterChip({ disabled }: { disabled?: boolean }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const ref = useDismiss(open, close);

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const raw = settingsData?.settings?.ROUTER_MODE as string | undefined;
  // 默认 trim（快速路由）：off / shadow / trim 都是用户可显式选择的合法值；
  // 只有未取回或非法值才回落到默认档 trim（与后端 DEFAULTS / routerMode() 一致）。
  const mode: "off" | "shadow" | "trim" =
    raw === "off" || raw === "shadow" || raw === "trim" ? raw : "trim";

  const statusQuery = useQuery({
    queryKey: ["router-status"],
    queryFn: () => rpcClient.getRouterStatus(undefined),
  });
  const modelConfigured = !!statusQuery.data?.modelExists;

  const mutation = useMutation({
    mutationFn: (next: "off" | "shadow" | "trim") =>
      rpcClient.updateSettings({ settings: { ROUTER_MODE: next } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["router-status"] });
    },
  });

  const label = t(`agent.router.mode.${mode}`);

  return (
    <div ref={ref} className="pi-tip-host" style={{ position: "relative" }}>
      <PiTip label={t("agent.router.title")}>
        <button
          type="button"
          className={`pi-icon-btn${open ? " active" : ""}`}
          disabled={disabled || mutation.isPending}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-label={t("agent.router.title")}
          onClick={() => setOpen((v) => !v)}
        >
          <span>{label}</span>
          <ChevronDownIcon size={12} aria-hidden />
        </button>
      </PiTip>

      {open && (
        <div
          className="pi-menu"
          style={{
            left: 0,
            bottom: "calc(100% + 6px * var(--ui-scale))",
            width: "min(calc(280px * var(--ui-scale)), calc(100vw - 24px))",
          }}
          role="menu"
        >
          {ROUTER_ORDER.map((candidate) => {
            const Icon = ROUTER_ICON[candidate];
            return (
              <button
                key={candidate}
                type="button"
                role="menuitemradio"
                aria-checked={mode === candidate}
                className={`pi-menu-item${mode === candidate ? " active" : ""}`}
                disabled={mutation.isPending}
                onClick={() => {
                  close();
                  mutation.mutate(candidate);
                }}
              >
                <Icon
                  size={14}
                  aria-hidden
                  style={{ flex: "none", color: "var(--ds-text-secondary)" }}
                />
                <span style={{ minWidth: 0, flex: 1 }}>
                  <span style={{ display: "block" }}>{t(`agent.router.mode.${candidate}`)}</span>
                  <span
                    style={{
                      display: "block",
                      fontSize: "calc(11px * var(--ui-scale))",
                      color: "var(--ds-text-muted)",
                    }}
                  >
                    {t(`agent.router.mode.${candidate}.hint`)}
                  </span>
                </span>
                {mode === candidate ? <CheckIcon size={13} className="pi-menu-check" /> : null}
              </button>
            );
          })}
          {!modelConfigured && mode !== "off" ? (
            <div
              style={{
                padding: "calc(6px * var(--ui-scale)) calc(12px * var(--ui-scale))",
                fontSize: "calc(11px * var(--ui-scale))",
                color: "var(--ds-text-muted)",
              }}
            >
              {t("agent.router.noModel")}
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
