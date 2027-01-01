import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangleIcon,
  FileTextIcon,
  HistoryIcon,
  ImageIcon,
  Loader2Icon,
  XIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { DelegateAgentButton } from "@components/delegate-agent-button";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import { Switch } from "@ui/switch";
import { formatSize } from "@/mainview/lib/format";
import { Textarea } from "@ui/textarea";
import { useT } from "@stores/ui-lang";
import { useJevInstallStore } from "@stores/jev-install";
import { useBrowserPanelStore } from "@stores/browser-panel";
import { PageHeader, SettingsSection, SettingRow } from "./setting-ui";
import { PersonaSection } from "./persona-section";

/**
 * 设置 → Agent 能力：对齐 Codex 的那批开关。
 *
 * 现在有两组：
 * - 项目指令（AGENTS.md）：从工作区向上找到仓库根逐级装载，注入系统提示；
 * - 看图工具（view_image）：只有视觉模型收得下图片内容块，默认按模型名自动判断。
 *
 * 这里同时把「实际读到了哪几个文件」「当前模型能不能收图」显示出来 ——
 * 开关是抽象的，"装载了什么"才是用户能核对的事实。
 */
export function AgentCapsTab() {
  const t = useT();
  const queryClient = useQueryClient();

  const instructionsQuery = useQuery({
    queryKey: ["agent-instructions"],
    queryFn: () => rpcClient.getAgentInstructions(undefined),
  });
  const capsQuery = useQuery({
    queryKey: ["agent-capabilities"],
    queryFn: () => rpcClient.getAgentCapabilities(undefined),
  });
  const snapshotsQuery = useQuery({
    queryKey: ["agent-snapshots", "settings"],
    queryFn: () => rpcClient.listAgentSnapshots(undefined),
  });
  const sandboxQuery = useQuery({
    queryKey: ["agent-sandbox"],
    queryFn: () => rpcClient.getAgentSandbox(undefined),
  });
  const notifyQuery = useQuery({
    queryKey: ["agent-notify"],
    queryFn: () => rpcClient.getAgentNotify(undefined),
  });
  const hooksQuery = useQuery({
    queryKey: ["agent-hooks"],
    queryFn: () => rpcClient.getAgentHooks(undefined),
  });
  // hooks / events / errors 都是数组字段：后端给错类型（字符串 / null）时照样渲染得出来。
  // 只用 `?? []` 是不够的 —— 它挡得住 null/undefined，挡不住"给了个字符串"
  // （字符串的 .map / .join 不存在，整页就崩在这一行）。
  const rawHooks = hooksQuery.data?.hooks;
  const hookList = Array.isArray(rawHooks) ? rawHooks : [];
  const rawHookErrors = hooksQuery.data?.errors;
  const hookErrors = Array.isArray(rawHookErrors) ? rawHookErrors : [];
  const rawHookEvents = hooksQuery.data?.events;
  const hookEvents = Array.isArray(rawHookEvents) ? rawHookEvents : [];
  // 快照：两个数值字段都嵌在对象里（gcThresholds.bytes / usage.bytes）。缺一层 `?.`
  // 就整页崩，所以这里一并取值，类型不对就当"没数据"处理。
  const snapGcBytesRaw = snapshotsQuery.data?.gcThresholds?.bytes;
  const snapGcBytes = typeof snapGcBytesRaw === "number" ? snapGcBytesRaw : 0;
  const snapUsageBytesRaw = snapshotsQuery.data?.usage?.bytes;
  const snapUsageBytes = typeof snapUsageBytesRaw === "number" ? snapUsageBytesRaw : null;
  // 闲时自进化（RSI）：轮询 5 秒兜底（主进程每轮跑完还会主动推 agentEvolutionChanged）。
  const evolutionQuery = useQuery({
    queryKey: ["agent-evolution"],
    queryFn: () => rpcClient.getAgentEvolution(undefined),
    refetchInterval: 5000,
  });
  // 自进化仪表盘：聚合能力评分/策略/宪章/下一代六模块统计。
  const evoDashboardQuery = useQuery({
    queryKey: ["agent-evolution-dashboard"],
    queryFn: () => rpcClient.getEvolutionDashboard({}),
    refetchInterval: 10000,
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["agent-instructions"] });
    queryClient.invalidateQueries({ queryKey: ["agent-capabilities"] });
    queryClient.invalidateQueries({ queryKey: ["agent-snapshots"] });
    queryClient.invalidateQueries({ queryKey: ["agent-sandbox"] });
    queryClient.invalidateQueries({ queryKey: ["agent-notify"] });
    queryClient.invalidateQueries({ queryKey: ["agent-hooks"] });
    queryClient.invalidateQueries({ queryKey: ["agent-evolution"] });
  };

  const setInstructions = useMutation({
    mutationFn: (params: { enabled?: boolean; maxBytes?: number }) =>
      rpcClient.setAgentInstructions(params),
    onSuccess: invalidate,
  });
  const setVision = useMutation({
    mutationFn: (mode: "auto" | "on" | "off") =>
      rpcClient.setAgentCapabilities({ visionTool: mode }),
    onSuccess: invalidate,
  });
  const setSnapshots = useMutation({
    mutationFn: (enabled: boolean) => rpcClient.setAgentSnapshots({ enabled }),
    onSuccess: invalidate,
  });
  /** 手动整理影子仓库：设置页显示占用，顺手给一个"立即清理"的入口。 */
  const [gcError, setGcError] = useState<string | null>(null);
  const gcSnapshots = useMutation({
    mutationFn: () => rpcClient.gcAgentSnapshots(undefined),
    onSuccess: (r) => {
      setGcError(r.ok ? null : t("settings.agentCaps.jev.opFailed"));
      invalidate();
    },
    onError: (e) => setGcError(e instanceof Error ? e.message : String(e)),
  });
  const setHooks = useMutation({
    mutationFn: (raw: string) => rpcClient.setAgentHooks({ raw }),
    onSuccess: invalidate,
  });
  const setNotify = useMutation({
    mutationFn: (command: string) => rpcClient.setAgentNotify({ command }),
    onSuccess: invalidate,
  });
  const setSandbox = useMutation({
    mutationFn: (params: {
      mode?: "off" | "workspace-write" | "read-only";
      allowNetwork?: boolean;
    }) => rpcClient.setAgentSandbox(params),
    onSuccess: invalidate,
  });
  /** 自进化：模式 / 闲置阈值 / 巡检间隔都直接写通用设置表（这些键本就明文存在 settings 里）。 */
  const setEvolve = useMutation({
    mutationFn: (values: Record<string, string>) => rpcClient.updateSettings({ settings: values }),
    onSuccess: invalidate,
  });
  /** 步数上限：直接写通用设置表（这两个键本就明文存在 settings 里）。 */
  const updateSteps = useMutation({
    mutationFn: (values: Record<string, string>) => rpcClient.updateSettings({ settings: values }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agent-step-limit"] }),
  });
  /**
   * 面板浏览器总开关（AGENT_BROWSER_ENABLED）。关掉后主进程不再注册
   * browser_control，面板也不再创建原生子视图；已有页签由面板自己关闭。
   */
  const setBrowserPanel = useMutation({
    mutationFn: (enabled: boolean) =>
      rpcClient.updateSettings({ settings: { AGENT_BROWSER_ENABLED: enabled ? "1" : "0" } }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["agent-step-limit"] });
      const state = await rpcClient.browserPanelState().catch(() => null);
      if (state) useBrowserPanelStore.getState().setSnapshot(state);
    },
  });
  // JEV 校准评估引擎（内置 Skywork-Reward-V2）：状态查询 + 全套操作。
  const jevInstall = useJevInstallStore();
  const jevQuery = useQuery({
    queryKey: ["jev-status"],
    queryFn: () => rpcClient.getJevStatus(undefined),
  });
  const jevSettingsQuery = useQuery({
    queryKey: ["jev-settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const invalidateJev = () => {
    queryClient.invalidateQueries({ queryKey: ["jev-status"] });
    queryClient.invalidateQueries({ queryKey: ["jev-settings"] });
  };
  const setJevSettings = useMutation({
    mutationFn: (values: Record<string, string>) => rpcClient.updateSettings({ settings: values }),
    onSuccess: (data) => {
      // updateSettings 的 DB 失败是 resolve({ok:false})，不是 reject：
      // 不在这里接住，TanStack Query 会当作成功，用户看到的开关瞬间弹回且毫无提示。
      if (data && data.ok === false) {
        onJevFailure(data);
        return;
      }
      invalidateJev();
    },
    onError: (error) => onJevFailure(undefined, error),
  });
  // 失败必须可见：这些 RPC 返回 {ok:false,error} 是 resolve 而非 reject，
  // TanStack Query 视为成功 —— 不在这里显式接住，错误就静默消失（用户只看到
  // "按钮点了没反应"）。网络层异常同理走 onError。
  const onJevFailure = (
    data: { ok?: boolean; error?: string } | undefined,
    transport?: unknown,
  ) => {
    const message =
      data && data.ok === false
        ? (data.error ?? t("settings.agentCaps.jev.opFailed"))
        : transport instanceof Error
          ? transport.message
          : String(transport ?? t("settings.agentCaps.jev.opFailed"));
    useJevInstallStore.getState().setError(message);
  };
  const installJev = useMutation({
    mutationFn: () => rpcClient.installJevEngine(undefined),
    onSuccess: (data) => {
      if (!data.ok) onJevFailure(data);
      invalidateJev();
    },
    onError: (e) => onJevFailure(undefined, e),
  });
  const downloadJevModel = useMutation({
    mutationFn: () => rpcClient.downloadJevModel(undefined),
    onSuccess: (data) => {
      if (!data.ok) onJevFailure(data);
      invalidateJev();
    },
    onError: (e) => onJevFailure(undefined, e),
  });
  const startJev = useMutation({
    mutationFn: () => rpcClient.startJev(undefined),
    onSuccess: (data) => {
      if (!data.ok) onJevFailure(data);
      invalidateJev();
    },
    onError: (e) => onJevFailure(undefined, e),
  });
  const stopJev = useMutation({
    mutationFn: () => rpcClient.stopJev(undefined),
    onSuccess: (data) => {
      if (!data.ok) onJevFailure(data);
      invalidateJev();
    },
    onError: (e) => onJevFailure(undefined, e),
  });
  const cleanupJev = useMutation({
    mutationFn: () => rpcClient.cleanupJevEngine(undefined),
    onSuccess: (data) => {
      if (!data.ok) onJevFailure(data);
      invalidateJev();
    },
    onError: (e) => onJevFailure(undefined, e),
  });

  // 工具路由器（小模型 choice 路由）：状态 + 已下载 GGUF 清单 + 自检。
  const routerQuery = useQuery({
    queryKey: ["router-status"],
    queryFn: () => rpcClient.getRouterStatus(undefined),
    refetchInterval: 5000,
  });
  const routerModelsQuery = useQuery({
    queryKey: ["installed-models"],
    queryFn: () => rpcClient.listInstalledModels(undefined),
  });
  const invalidateRouter = () => {
    queryClient.invalidateQueries({ queryKey: ["router-status"] });
    queryClient.invalidateQueries({ queryKey: ["settings"] });
  };
  const setRouterSettings = useMutation({
    mutationFn: (values: Record<string, string>) => rpcClient.updateSettings({ settings: values }),
    onSuccess: invalidateRouter,
  });
  const [routerSelfTestResult, setRouterSelfTestResult] = useState<{
    ok: boolean;
    error?: string;
    topTool?: string;
    confidence?: number;
    seconds?: number;
  } | null>(null);
  const routerSelfTest = useMutation({
    mutationFn: () => rpcClient.routerSelfTest(undefined),
    onSuccess: (data) => setRouterSelfTestResult(data),
    onError: (e) =>
      setRouterSelfTestResult({ ok: false, error: e instanceof Error ? e.message : String(e) }),
  });
  const stopRouter = useMutation({
    mutationFn: () => rpcClient.stopRouterServer(undefined),
    onSuccess: invalidateRouter,
  });
  const jevSelfTest = useMutation({
    mutationFn: () => rpcClient.jevSelfTest(undefined),
  });
  const [selfTestMsg, setSelfTestMsg] = useState<string | null>(null);
  const [jevTimeoutDraft, setJevTimeoutDraft] = useState("");
  const [jevConfDraft, setJevConfDraft] = useState("");
  const [jevTempDraft, setJevTempDraft] = useState("");
  const [moaIntervalDraft, setMoaIntervalDraft] = useState("");
  const [moaVerifierDraft, setMoaVerifierDraft] = useState("");
  const [moaRefDraft, setMoaRefDraft] = useState("");

  const instructions = instructionsQuery.data;
  const caps = capsQuery.data;
  const limitKb = instructions ? Math.round(instructions.maxBytes / 1024) : 8;

  // 上限输入框用本地态：每次按键都提交会把输入框和查询结果来回顶，
  // 也让服务端收到一串没意义的中间值（1 -> 12 -> 128）。
  const [limitDraft, setLimitDraft] = useState(String(limitKb));
  const [notifyDraft, setNotifyDraft] = useState("");
  const [hooksDraft, setHooksDraft] = useState("[]");
  useEffect(() => {
    setLimitDraft(String(limitKb));
  }, [limitKb]);

  // 外部通知命令同样用本地态 + 失焦提交：跑一次命令不该在每次按键时发生。
  useEffect(() => {
    setNotifyDraft(notifyQuery.data?.command ?? "");
  }, [notifyQuery.data?.command]);

  useEffect(() => {
    setHooksDraft(hooksQuery.data?.raw ?? "[]");
  }, [hooksQuery.data?.raw]);

  // 步数上限：读取通用设置表里的 AGENT_MAX_STEPS / AGENT_SUBAGENT_MAX_STEPS。
  // 同时读 AGENT_TURN_MAX_TOOL_CALLS / AGENT_TURN_TIMEOUT_MS（任务预算：工具调用上限是任务运行级）。
  const settingsQuery = useQuery({
    queryKey: ["agent-step-limit"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const mainSteps = Number(settingsQuery.data?.settings?.AGENT_MAX_STEPS ?? "99999") || 99999;
  const subSteps = Number(settingsQuery.data?.settings?.AGENT_SUBAGENT_MAX_STEPS ?? "12") || 12;
  const turnMaxToolCalls =
    Number(settingsQuery.data?.settings?.AGENT_TURN_MAX_TOOL_CALLS ?? "0") || 0;
  const turnTimeoutMs = Number(settingsQuery.data?.settings?.AGENT_TURN_TIMEOUT_MS ?? "0") || 0;
  // 把上限设为很大的数即视为「不限制」；统一开关据此推断并同时控制主/子两个上限。
  // 阈值须大于默认值 99999，否则默认值本身就会触发「不限制」导致开关无法关闭。
  const STEP_UNLIMITED = 100000;
  const stepUnlimited = mainSteps >= STEP_UNLIMITED;
  const [mainDraft, setMainDraft] = useState(String(mainSteps));
  const [subDraft, setSubDraft] = useState(String(subSteps));
  const [toolCallsDraft, setToolCallsDraft] = useState(String(turnMaxToolCalls));
  const [turnTimeoutDraft, setTurnTimeoutDraft] = useState(
    String(Math.round(turnTimeoutMs / 1000)),
  );
  useEffect(() => {
    setMainDraft(String(mainSteps));
  }, [mainSteps]);
  useEffect(() => {
    setSubDraft(String(subSteps));
  }, [subSteps]);
  useEffect(() => {
    setToolCallsDraft(String(turnMaxToolCalls));
  }, [turnMaxToolCalls]);
  useEffect(() => {
    setTurnTimeoutDraft(String(Math.round(turnTimeoutMs / 1000)));
  }, [turnTimeoutMs]);

  // 自进化：闲置阈值 / 巡检间隔的本地草稿态（与步数上限同样的"失焦提交"套路）。
  const evolution = evolutionQuery.data;
  // state 是嵌套对象：它缺了（`{}` 或后端只回了部分字段）时，下面那些
  // `state.round` / `state.phase` 会连着整页一起崩，所以统一从这一层取。
  const evolutionState = evolution?.state;
  // recent 是数组字段：给了字符串 / null 时 `.length` / `.slice` 都没有。
  const rawEvolutionRecent = evolution?.recent;
  const evolutionRecent = Array.isArray(rawEvolutionRecent) ? rawEvolutionRecent : [];
  const [idleMsDraft, setIdleMsDraft] = useState(String(evolution?.idleMs ?? 600000));
  const [intervalMsDraft, setIntervalMsDraft] = useState(String(evolution?.intervalMs ?? 300000));
  useEffect(() => {
    setIdleMsDraft(String(evolution?.idleMs ?? 600000));
  }, [evolution?.idleMs]);
  useEffect(() => {
    setIntervalMsDraft(String(evolution?.intervalMs ?? 300000));
  }, [evolution?.intervalMs]);

  const commitEvolveTiming = () => {
    const idle = Number(idleMsDraft);
    const interval = Number(intervalMsDraft);
    if (!Number.isFinite(idle) || idle < 0 || !Number.isFinite(interval) || interval < 0) {
      setIdleMsDraft(String(evolution?.idleMs ?? 600000));
      setIntervalMsDraft(String(evolution?.intervalMs ?? 300000));
      return;
    }
    setEvolve.mutate({
      AGENT_EVOLVE_IDLE_MS: String(Math.round(idle)),
      AGENT_EVOLVE_INTERVAL_MS: String(Math.round(interval)),
    });
  };

  const commitLimit = () => {
    const kb = Number(limitDraft);
    if (!Number.isFinite(kb) || kb < 1 || Math.round(kb) === limitKb) {
      setLimitDraft(String(limitKb));
      return;
    }
    setInstructions.mutate({ maxBytes: Math.floor(kb * 1024) });
  };

  // 步数上限：主/子都填合法（≥1）才提交，非法或没变化则回退草稿。
  const commitSteps = () => {
    const main = Number(mainDraft);
    const sub = Number(subDraft);
    const mainOk = Number.isFinite(main) && main >= 1;
    const subOk = Number.isFinite(sub) && sub >= 1;
    if (!mainOk) setMainDraft(String(mainSteps));
    if (!subOk) setSubDraft(String(subSteps));
    if (!mainOk || !subOk) return;
    const m = String(Math.round(main));
    const s = String(Math.round(sub));
    if (m === String(mainSteps) && s === String(subSteps)) return;
    updateSteps.mutate({ AGENT_MAX_STEPS: m, AGENT_SUBAGENT_MAX_STEPS: s });
  };

  // 任务预算：工具调用上限（任务运行级，0=关闭）与墙钟上限秒数（0=不限）。
  const commitTurnBudget = () => {
    const calls = Number(toolCallsDraft);
    const secs = Number(turnTimeoutDraft);
    const callsOk = Number.isFinite(calls) && calls >= 0;
    const secsOk = Number.isFinite(secs) && secs >= 0;
    if (!callsOk) setToolCallsDraft(String(turnMaxToolCalls));
    if (!secsOk) setTurnTimeoutDraft(String(Math.round(turnTimeoutMs / 1000)));
    if (!callsOk || !secsOk) return;
    const c = String(Math.round(calls));
    const ms = String(Math.round(secs) * 1000);
    if (c === String(turnMaxToolCalls) && ms === String(turnTimeoutMs)) return;
    updateSteps.mutate({ AGENT_TURN_MAX_TOOL_CALLS: c, AGENT_TURN_TIMEOUT_MS: ms });
  };

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title={t("settings.agentCaps.title")}
        description={t("settings.agentCaps.desc")}
      />

      <PersonaSection />

      <SettingsSection
        title={t("settings.agentCaps.instructions.title")}
        description={t("settings.agentCaps.instructions.desc")}
        actions={
          instructionsQuery.isLoading ? (
            <Loader2Icon className="size-4 animate-spin text-muted-foreground" />
          ) : (
            <Switch
              checked={instructions?.enabled ?? true}
              onCheckedChange={(checked) => setInstructions.mutate({ enabled: checked })}
            />
          )
        }
      >
        <SettingRow
          title={t("settings.agentCaps.instructions.limit")}
          description={
            instructions?.userPath
              ? t("settings.agentCaps.instructions.userFile") + `: ${instructions.userPath}`
              : undefined
          }
        >
          <Input
            className="h-8 w-24 text-xs"
            type="number"
            min={1}
            max={256}
            value={limitDraft}
            onChange={(event) => setLimitDraft(event.target.value)}
            onBlur={commitLimit}
            onKeyDown={(event) => {
              if (event.key === "Enter") commitLimit();
            }}
          />
          <span className="text-xs text-muted-foreground">KB</span>
        </SettingRow>

        <SettingRow title={t("settings.agentCaps.instructions.files")} stacked>
          {instructionsQuery.isLoading ? (
            <div className="h-8 animate-pulse rounded bg-muted" />
          ) : instructions && (instructions.files?.length ?? 0) > 0 ? (
            <ul className="flex flex-col gap-1">
              {instructions.files.map((file) => (
                <li key={file.path} className="flex items-center gap-2 text-xs">
                  <FileTextIcon className="size-3.5 shrink-0 text-muted-foreground" />
                  <span
                    className={
                      file.source === "user"
                        ? "rounded bg-info-emphasis/10 px-1 text-[10px] text-info-intense dark:text-info-strong"
                        : "rounded bg-muted px-1 text-[10px] text-muted-foreground"
                    }
                  >
                    {t(
                      file.source === "user"
                        ? "settings.agentCaps.instructions.source.user"
                        : "settings.agentCaps.instructions.source.project",
                    )}
                  </span>
                  <span className="min-w-0 flex-1 truncate font-mono" title={file.path}>
                    {file.path}
                  </span>
                  <span className="shrink-0 text-muted-foreground">
                    {(file.bytes / 1024).toFixed(1)} KB
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-muted-foreground">
              {instructions?.workspace
                ? t("settings.agentCaps.instructions.noFiles")
                : t("settings.agentCaps.instructions.noWorkspace")}
            </p>
          )}
          {instructions?.truncated && (
            <p className="text-xs text-amber-600 dark:text-amber-400">
              {t("settings.agentCaps.instructions.truncated")}
            </p>
          )}
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.vision.title")}
        description={t("settings.agentCaps.vision.desc")}
      >
        <SettingRow title={t("settings.agentCaps.vision.mode")}>
          <Select
            value={caps?.visionTool ?? "auto"}
            onValueChange={(value) => setVision.mutate(value as "auto" | "on" | "off")}
          >
            <SelectTrigger className="h-8 w-44 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="auto">{t("settings.agentCaps.vision.mode.auto")}</SelectItem>
              <SelectItem value="on">{t("settings.agentCaps.vision.mode.on")}</SelectItem>
              <SelectItem value="off">{t("settings.agentCaps.vision.mode.off")}</SelectItem>
            </SelectContent>
          </Select>
        </SettingRow>
        <SettingRow
          title={t("settings.agentCaps.vision.current")}
          description={caps?.modelName || "—"}
        >
          <span
            className={
              caps?.visionAvailable
                ? "flex items-center gap-1 text-xs text-success-intense dark:text-success-strong"
                : "flex items-center gap-1 text-xs text-muted-foreground"
            }
          >
            <ImageIcon className="size-3.5" />
            {t(
              caps?.visionAvailable
                ? "settings.agentCaps.vision.available"
                : "settings.agentCaps.vision.unavailable",
            )}
          </span>
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.sandbox.title")}
        description={t("settings.agentCaps.sandbox.desc")}
      >
        <SettingRow
          title={t("settings.agentCaps.sandbox.mode")}
          description={
            sandboxQuery.data?.supported === false
              ? sandboxQuery.data.backend === "bwrap"
                ? t("settings.agentCaps.sandbox.noBwrap")
                : t("settings.agentCaps.sandbox.unsupported", {
                    platform: sandboxQuery.data.platform,
                  })
              : t("settings.agentCaps.sandbox.backend", {
                  backend: sandboxQuery.data?.backend ?? "none",
                })
          }
        >
          <Select
            value={sandboxQuery.data?.mode ?? "off"}
            onValueChange={(value) =>
              setSandbox.mutate({ mode: value as "off" | "workspace-write" | "read-only" })
            }
            disabled={sandboxQuery.data?.supported === false}
          >
            <SelectTrigger className="h-8 w-44 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="off">{t("settings.agentCaps.sandbox.mode.off")}</SelectItem>
              <SelectItem value="workspace-write">
                {t("settings.agentCaps.sandbox.mode.workspaceWrite")}
              </SelectItem>
              <SelectItem value="read-only">
                {t("settings.agentCaps.sandbox.mode.readOnly")}
              </SelectItem>
            </SelectContent>
          </Select>
        </SettingRow>
        {/* 升级流程是"被拦之后发生什么"的说明，没有开关可点，用一段说明占一行。 */}
        <p className="border-b px-4 py-3 text-xs text-muted-foreground last:border-b-0">
          {t("settings.agentCaps.sandbox.escalation")}
        </p>
        {/* Landlock：把"本机到底能不能用"照实写出来（真探测结果，不是理论上可以）。 */}
        <p className="border-b px-4 py-3 text-xs text-muted-foreground last:border-b-0">
          {t("settings.agentCaps.sandbox.landlock", {
            note: sandboxQuery.data?.landlock?.note ?? "—",
          })}
        </p>
        <SettingRow
          title={t("settings.agentCaps.sandbox.network")}
          description={t("settings.agentCaps.sandbox.networkHint")}
        >
          <Switch
            checked={sandboxQuery.data?.allowNetwork ?? true}
            disabled={sandboxQuery.data?.mode !== "workspace-write"}
            onCheckedChange={(checked) => setSandbox.mutate({ allowNetwork: checked })}
          />
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.browser.title")}
        description={t("settings.agentCaps.browser.desc")}
      >
        <SettingRow title={t("settings.agentCaps.browser.enabled")}>
          <Switch
            checked={settingsQuery.data?.settings?.AGENT_BROWSER_ENABLED !== "0"}
            onCheckedChange={(checked) => setBrowserPanel.mutate(checked)}
          />
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.hooks.title")}
        description={t("settings.agentCaps.hooks.desc")}
      >
        <SettingRow title={t("settings.agentCaps.hooks.config")} stacked>
          <Textarea
            className="min-h-24 font-mono text-xs"
            spellCheck={false}
            placeholder={t("settings.agentCaps.hooks.placeholder")}
            value={hooksDraft}
            onChange={(event) => setHooksDraft(event.target.value)}
            onBlur={() => {
              if (hooksDraft !== (hooksQuery.data?.raw ?? "[]")) setHooks.mutate(hooksDraft);
            }}
          />
          <p className="text-[11px] text-muted-foreground">
            {t("settings.agentCaps.hooks.hint", {
              events: hookEvents.join(" / "),
            })}
          </p>
          {hookList.length > 0 && (
            <ul className="flex flex-col gap-0.5 text-[11px] text-muted-foreground">
              {hookList.map((hook, index) => (
                <li key={`${hook.event}-${index}`} className="truncate font-mono">
                  {hook.event} · {hook.command}
                </li>
              ))}
            </ul>
          )}
          {hookErrors.length > 0 && (
            <ul className="flex flex-col gap-0.5 text-[11px] text-destructive">
              {hookErrors.map((error) => (
                <li key={error}>{error}</li>
              ))}
            </ul>
          )}
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.notify.title")}
        description={t("settings.agentCaps.notify.desc")}
      >
        <SettingRow title={t("settings.agentCaps.notify.command")} stacked>
          <Input
            className="h-8 font-mono text-xs"
            placeholder={t("settings.agentCaps.notify.placeholder")}
            value={notifyDraft}
            onChange={(event) => setNotifyDraft(event.target.value)}
            onBlur={() => {
              if (notifyDraft.trim() !== (notifyQuery.data?.command ?? ""))
                setNotify.mutate(notifyDraft);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") setNotify.mutate(notifyDraft);
            }}
          />
          <p className="text-[11px] text-muted-foreground">
            {t("settings.agentCaps.notify.hint")}
            {notifyQuery.data?.configured ? ` · ${t("settings.agentCaps.notify.on")}` : ""}
          </p>
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.snapshots.title")}
        description={t("settings.agentCaps.snapshots.desc")}
        actions={
          snapshotsQuery.isLoading ? (
            <Loader2Icon className="size-4 animate-spin text-muted-foreground" />
          ) : (
            <Switch
              checked={snapshotsQuery.data?.enabled ?? true}
              disabled={snapshotsQuery.data?.gitAvailable === false}
              onCheckedChange={(checked) => setSnapshots.mutate(checked)}
            />
          )
        }
      >
        <SettingRow
          title={t("settings.agentCaps.snapshots.status")}
          description={
            snapshotsQuery.data?.workspace || t("settings.agentCaps.instructions.noWorkspace")
          }
        >
          <span className="flex items-center gap-1 text-xs text-muted-foreground">
            <HistoryIcon className="size-3.5" />
            {snapshotsQuery.data?.gitAvailable === false
              ? t("settings.agentCaps.snapshots.noGit")
              : t("settings.agentCaps.snapshots.turns", {
                  count: String(snapshotsQuery.data?.turns ?? 0),
                })}
          </span>
        </SettingRow>

        {/* 占用与维护：影子仓库会跟着回合数长，用户要能看见它吃了多少、随时能清理。 */}
        <SettingRow
          title={t("settings.agentCaps.snapshots.disk")}
          description={t("settings.agentCaps.snapshots.diskHint", {
            threshold: String(Math.round(snapGcBytes / 1024 / 1024)),
          })}
        >
          <span className="text-xs text-muted-foreground tabular-nums">
            {snapUsageBytes === null ? "—" : formatSize(snapUsageBytes)}
          </span>
          <Button
            variant="outline"
            size="xs"
            className="h-7 text-[11px]"
            disabled={gcSnapshots.isPending || snapUsageBytes === null}
            onClick={() => gcSnapshots.mutate()}
          >
            {gcSnapshots.isPending ? <Loader2Icon className="size-3 animate-spin" /> : null}
            {t("settings.agentCaps.snapshots.gc")}
          </Button>
        </SettingRow>
        {gcError && (
          <p
            role="alert"
            className="border-b px-4 py-2 text-[11px] text-destructive last:border-b-0"
          >
            {gcError}
          </p>
        )}
        {gcSnapshots.data?.ok && (
          <p className="border-b px-4 py-2 text-[11px] text-muted-foreground last:border-b-0">
            {gcSnapshots.data.ran
              ? t("settings.agentCaps.snapshots.gcDone", {
                  before: formatSize(gcSnapshots.data.bytesBefore),
                  after: formatSize(gcSnapshots.data.bytesAfter),
                })
              : (gcSnapshots.data.reason ?? t("settings.agentCaps.snapshots.gcSkipped"))}
          </p>
        )}
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.stepLimit.title")}
        description={t("settings.agentCaps.stepLimit.desc")}
      >
        <SettingRow
          title={t("settings.agentCaps.stepLimit.unlimited")}
          description={t("settings.agentCaps.stepLimit.unlimitedHint")}
        >
          <Switch
            checked={stepUnlimited}
            onCheckedChange={(checked) =>
              updateSteps.mutate({
                AGENT_MAX_STEPS: checked ? String(STEP_UNLIMITED) : "99999",
                AGENT_SUBAGENT_MAX_STEPS: checked ? String(STEP_UNLIMITED) : "12",
              })
            }
          />
        </SettingRow>
        <SettingRow
          title={t("settings.agentCaps.stepLimit.main")}
          description={t("settings.agentCaps.stepLimit.mainHint")}
        >
          <Input
            className="h-8 w-24 text-xs"
            type="number"
            min={1}
            disabled={stepUnlimited}
            value={mainDraft}
            onChange={(event) => setMainDraft(event.target.value)}
            onBlur={commitSteps}
            onKeyDown={(event) => {
              if (event.key === "Enter") commitSteps();
            }}
          />
          <span className="text-xs text-muted-foreground">步</span>
        </SettingRow>
        <SettingRow
          title={t("settings.agentCaps.stepLimit.subagent")}
          description={t("settings.agentCaps.stepLimit.subagentHint")}
        >
          <Input
            className="h-8 w-24 text-xs"
            type="number"
            min={1}
            disabled={stepUnlimited}
            value={subDraft}
            onChange={(event) => setSubDraft(event.target.value)}
            onBlur={commitSteps}
            onKeyDown={(event) => {
              if (event.key === "Enter") commitSteps();
            }}
          />
          <span className="text-xs text-muted-foreground">步</span>
        </SettingRow>
        <p className="border-b px-4 py-3 text-xs text-muted-foreground last:border-b-0">
          {t("settings.agentCaps.stepLimit.closeHint")}
        </p>
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.turnBudget.title")}
        description={t("settings.agentCaps.turnBudget.desc")}
      >
        <SettingRow
          title={t("settings.agentCaps.turnBudget.toolCalls")}
          description={t("settings.agentCaps.turnBudget.toolCallsHint")}
        >
          <Input
            className="h-8 w-24 text-xs"
            type="number"
            min={0}
            value={toolCallsDraft}
            onChange={(event) => setToolCallsDraft(event.target.value)}
            onBlur={commitTurnBudget}
            onKeyDown={(event) => {
              if (event.key === "Enter") commitTurnBudget();
            }}
          />
          <span className="text-xs text-muted-foreground">次（0=关闭）</span>
        </SettingRow>
        <SettingRow
          title={t("settings.agentCaps.turnBudget.timeout")}
          description={t("settings.agentCaps.turnBudget.timeoutHint")}
        >
          <Input
            className="h-8 w-24 text-xs"
            type="number"
            min={0}
            value={turnTimeoutDraft}
            onChange={(event) => setTurnTimeoutDraft(event.target.value)}
            onBlur={commitTurnBudget}
            onKeyDown={(event) => {
              if (event.key === "Enter") commitTurnBudget();
            }}
          />
          <span className="text-xs text-muted-foreground">秒（0=不限）</span>
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.compact.title")}
        description={t("settings.agentCaps.compact.desc")}
      >
        <SettingRow
          title={t("settings.agentCaps.compact.mode")}
          description={t("settings.agentCaps.compact.mode.desc")}
          stacked
        >
          <Select
            value={settingsQuery.data?.settings?.AGENT_COMPACT_MODE || "summary"}
            onValueChange={(v) =>
              setRouterSettings.mutate({ AGENT_COMPACT_MODE: v })
            }
          >
            <SelectTrigger className="h-8 w-56 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(["trim", "summary", "summary-strict"] as const).map((mode) => (
                <SelectItem key={mode} value={mode} className="text-xs">
                  {t(`settings.agentCaps.compact.mode.${mode}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.agentCaps.evolve.title")}
        description={t("settings.agentCaps.evolve.desc")}
      >
        <SettingRow
          title={t("settings.agentCaps.evolve.mode")}
          description={t("settings.agentCaps.evolve.localOnly")}
        >
          <Select
            value={evolution?.mode ?? "off"}
            onValueChange={(value) => setEvolve.mutate({ AGENT_EVOLVE_MODE: value })}
          >
            <SelectTrigger className="h-8 w-44 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="off">{t("settings.agentCaps.evolve.mode.off")}</SelectItem>
              <SelectItem value="idle">{t("settings.agentCaps.evolve.mode.idle")}</SelectItem>
              <SelectItem value="always">{t("settings.agentCaps.evolve.mode.always")}</SelectItem>
            </SelectContent>
          </Select>
        </SettingRow>

        <SettingRow
          title={t("settings.agentCaps.evolve.idleMs")}
          description={t("settings.agentCaps.evolve.idleHint")}
        >
          <Input
            className="h-8 w-28 text-xs"
            type="number"
            min={0}
            value={idleMsDraft}
            onChange={(event) => setIdleMsDraft(event.target.value)}
            onBlur={commitEvolveTiming}
            onKeyDown={(event) => {
              if (event.key === "Enter") commitEvolveTiming();
            }}
          />
          <span className="text-xs text-muted-foreground">毫秒</span>
        </SettingRow>

        <SettingRow
          title={t("settings.agentCaps.evolve.intervalMs")}
          description={t("settings.agentCaps.evolve.status")}
        >
          <Input
            className="h-8 w-28 text-xs"
            type="number"
            min={0}
            value={intervalMsDraft}
            onChange={(event) => setIntervalMsDraft(event.target.value)}
            onBlur={commitEvolveTiming}
            onKeyDown={(event) => {
              if (event.key === "Enter") commitEvolveTiming();
            }}
          />
          <span className="text-xs text-muted-foreground">毫秒</span>
        </SettingRow>

        {/* 当前状态：让用户看清"后台到底在不在跑、跑了几轮、是用模型还是纯规则"。 */}
        <SettingRow title={t("settings.agentCaps.evolve.status")} stacked>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <span>
              {t("settings.agentCaps.evolve.round")}：
              <span className="tabular-nums">{evolutionState?.round ?? 0}</span>
            </span>
            <span>
              {t("settings.agentCaps.evolve.phase")}：
              <span className="text-foreground">{evolutionState?.phase ?? "—"}</span>
            </span>
            <span>
              {t("settings.agentCaps.evolve.lastRun")}：
              {evolutionState?.lastRunAt
                ? new Date(evolutionState.lastRunAt).toLocaleString()
                : "—"}
            </span>
            <span
              className={
                evolutionState?.usedModel
                  ? "flex items-center gap-1 text-success-intense dark:text-success-strong"
                  : "flex items-center gap-1 text-amber-600 dark:text-amber-400"
              }
            >
              {evolutionState?.usedModel
                ? t("settings.agentCaps.evolve.usedModel")
                : t("settings.agentCaps.evolve.ruleOnly")}
            </span>
          </div>
          {evolutionState?.conclusion && (
            <p className="mt-1 rounded bg-muted px-2 py-1 text-[11px] leading-relaxed text-muted-foreground">
              {t("settings.agentCaps.evolve.conclusion")}：{evolutionState?.conclusion}
            </p>
          )}
          {evolutionRecent.length > 0 && (
            <ul className="mt-1 flex flex-col gap-0.5 text-[11px] text-muted-foreground">
              {evolutionRecent.slice(0, 5).map((run) => (
                <li key={run.round} className="flex items-center gap-2">
                  <span className="tabular-nums">#{run.round}</span>
                  <span className="text-foreground">{run.phase}</span>
                  <span>
                    {run.usedModel
                      ? t("settings.agentCaps.evolve.usedModel")
                      : t("settings.agentCaps.evolve.ruleOnly")}
                  </span>
                  <span className="text-muted-foreground/70">
                    {run.createdAt ? new Date(run.createdAt).toLocaleString() : "—"}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </SettingRow>
      </SettingsSection>

      {/* 下一代自进化六模块状态：反思/经验/基准/元代理/提示进化。 */}
      <SettingsSection
        title={t("settings.agentCaps.nextGen.title")}
        description={t("settings.agentCaps.nextGen.desc")}
      >
        {(() => {
          const ng = evoDashboardQuery.data?.nextGen;
          if (!ng) {
            return (
              <SettingRow title={t("settings.agentCaps.nextGen.title")} stacked>
                <p className="text-xs text-muted-foreground">
                  {t("settings.agentCaps.nextGen.noData")}
                </p>
              </SettingRow>
            );
          }
          return (
            <>
              {/* 模块A：反思引擎 */}
              <SettingRow
                title={t("settings.agentCaps.nextGen.reflection")}
                description={t("settings.agentCaps.nextGen.reflection.hint")}
                stacked
              >
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  <span>
                    {t("settings.agentCaps.nextGen.total")}：
                    <span className="tabular-nums">{ng.reflection.total}</span>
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
              </SettingRow>

              {/* 模块F：经验池 */}
              <SettingRow
                title={t("settings.agentCaps.nextGen.experience")}
                description={t("settings.agentCaps.nextGen.experience.hint")}
                stacked
              >
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  <span>
                    {t("settings.agentCaps.nextGen.total")}：
                    <span className="tabular-nums">{ng.experience.total}</span>
                  </span>
                  <span>
                    {t("settings.agentCaps.nextGen.active")}：
                    <span className="text-success-intense tabular-nums dark:text-success-strong">
                      {ng.experience.active}
                    </span>
                  </span>
                </div>
                {ng.experience.topPatterns.length > 0 && (
                  <ul className="mt-1 flex flex-col gap-0.5 text-[11px] text-muted-foreground">
                    {ng.experience.topPatterns.slice(0, 3).map((p) => (
                      <li key={p.pattern} className="flex items-center gap-2">
                        <span className="max-w-48 truncate text-foreground">{p.pattern}</span>
                        <span className="tabular-nums">×{p.count}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </SettingRow>

              {/* 模块E：基准评测 */}
              <SettingRow
                title={t("settings.agentCaps.nextGen.bench")}
                description={t("settings.agentCaps.nextGen.bench.hint")}
                stacked
              >
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  <span>
                    {t("settings.agentCaps.nextGen.lastScore")}：
                    <span className="text-foreground tabular-nums">
                      {ng.bench.lastScore != null ? ng.bench.lastScore.toFixed(1) : "—"}
                    </span>
                  </span>
                  {ng.bench.history.length > 1 &&
                    (() => {
                      const last = ng.bench.history[ng.bench.history.length - 1];
                      const prev = ng.bench.history[ng.bench.history.length - 2];
                      if (!last || !prev) return null;
                      return (
                        <span className="tabular-nums">
                          {last.overallScore >= prev.overallScore ? "↑" : "↓"}
                        </span>
                      );
                    })()}
                </div>
              </SettingRow>

              {/* 模块C：元代理 */}
              <SettingRow
                title={t("settings.agentCaps.nextGen.meta")}
                description={t("settings.agentCaps.nextGen.meta.hint")}
                stacked
              >
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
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
                  <span>
                    {t("settings.agentCaps.nextGen.harnessVer")}：
                    <span className="font-mono text-foreground">
                      {ng.meta.activeHarnessVersion ?? "—"}
                    </span>
                  </span>
                </div>
              </SettingRow>

              {/* 模块D：提示进化 */}
              <SettingRow
                title={t("settings.agentCaps.nextGen.promptEvo")}
                description={t("settings.agentCaps.nextGen.promptEvo.hint")}
                stacked
              >
                <div className="flex flex-col gap-0.5 text-[11px] text-muted-foreground">
                  {ng.promptEvo.length === 0 && (
                    <span>{t("settings.agentCaps.nextGen.noData")}</span>
                  )}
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
                      <span className="max-w-60 truncate">{seg.contentPreview}</span>
                    </div>
                  ))}
                </div>
              </SettingRow>
            </>
          );
        })()}
      </SettingsSection>

      {/* JEV 校准评估引擎：闭源 JEV 的本地开源替代（内置 Skywork-Reward-V2）。 */}
      {(() => {
        const jev = jevQuery.data;
        const jevEnabled = jevSettingsQuery.data?.settings?.JEV_ENABLED === "1";
        const jevModelRepo = jevSettingsQuery.data?.settings?.JEV_MODEL_REPO || "";
        const engineBadge = jev
          ? jev.engineInstalled
            ? `${t("settings.agentCaps.jev.state.ready")} (${jev.engineVersion ?? "?"})`
            : t("settings.agentCaps.jev.state.notInstalled")
          : "…";
        const modelBadge = jev
          ? jev.modelReady
            ? t("settings.agentCaps.jev.state.ready")
            : t("settings.agentCaps.jev.state.notInstalled")
          : "…";
        const workerBadge = jev
          ? jev.workerRunning
            ? t("settings.agentCaps.jev.state.running")
            : t("settings.agentCaps.jev.state.stopped")
          : "…";
        const commitJev = (values: Record<string, string>) => setJevSettings.mutate(values);
        const busy = installJev.isPending || downloadJevModel.isPending || startJev.isPending;
        // 安装/下载进行中：进度行常驻（pip 装依赖 + 1.19GB 权重要好几分钟，
        // 没有它用户只会看到按钮转圈，观感就是"点了没反应"）。
        const phaseActive =
          !["idle", "ready", "error"].includes(jevInstall.phase) && !!jevInstall.message;
        return (
          <SettingsSection
            title={t("settings.agentCaps.jev.title")}
            description={t("settings.agentCaps.jev.desc")}
            actions={
              <Switch
                checked={jevEnabled}
                onCheckedChange={(checked) => commitJev({ JEV_ENABLED: checked ? "1" : "0" })}
              />
            }
          >
            {phaseActive && (
              <div
                className="flex items-center gap-2 rounded-md border border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground"
                role="status"
              >
                <Loader2Icon className="size-3 animate-spin" aria-hidden />
                <span className="min-w-0 truncate">{jevInstall.message}</span>
              </div>
            )}
            {jevInstall.error && (
              <div
                className="flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
                role="alert"
              >
                <AlertTriangleIcon className="size-3 shrink-0" aria-hidden />
                <span className="min-w-0 flex-1 break-all">{jevInstall.error}</span>
                {/* 引擎还没装上时给逃生口：转给 Agent（Goal 模式）自主装好。 */}
                {!jev?.engineInstalled && (
                  <DelegateAgentButton target="jev" context={{ error: jevInstall.error }} />
                )}
                <button
                  type="button"
                  className="shrink-0 opacity-70 hover:opacity-100"
                  title={t("agent.dismiss")}
                  onClick={() => useJevInstallStore.getState().clear()}
                >
                  <XIcon className="size-3" aria-hidden />
                </button>
              </div>
            )}
            <SettingRow
              title={t("settings.agentCaps.jev.state.python")}
              description={jev?.pythonPath ?? undefined}
            >
              <span className="text-xs text-muted-foreground">
                {jev
                  ? jev.pythonFound
                    ? t("settings.agentCaps.jev.state.ready")
                    : t("settings.agentCaps.jev.state.notFound")
                  : "…"}
              </span>
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.jev.state.engine")}>
              <span className="text-xs text-muted-foreground">{engineBadge}</span>
            </SettingRow>
            <SettingRow
              title={t("settings.agentCaps.jev.state.model")}
              description={jev?.modelRepo}
            >
              <span className="text-xs text-muted-foreground">{modelBadge}</span>
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.jev.state.worker")}>
              <span className="text-xs text-muted-foreground">{workerBadge}</span>
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.jev.engine")} stacked>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={installJev.isPending}
                  onClick={() => installJev.mutate()}
                >
                  {installJev.isPending && <Loader2Icon className="size-3 animate-spin" />}
                  {installJev.isPending
                    ? t("settings.agentCaps.jev.installing")
                    : t("settings.agentCaps.jev.install")}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={cleanupJev.isPending}
                  onClick={() => cleanupJev.mutate()}
                >
                  {t("settings.agentCaps.jev.cleanup")}
                </Button>
              </div>
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.jev.model")} stacked>
              <div className="flex flex-wrap items-center gap-2">
                <Select
                  value={jevModelRepo || "Skywork/Skywork-Reward-V2-Qwen3-0.6B"}
                  onValueChange={(v) => commitJev({ JEV_MODEL_REPO: v })}
                >
                  <SelectTrigger className="h-8 w-80 text-xs">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {[
                      "Skywork/Skywork-Reward-V2-Qwen3-0.6B",
                      "Skywork/Skywork-Reward-V2-Qwen3-1.7B",
                      "Skywork/Skywork-Reward-V2-Qwen3-4B",
                    ].map((repo) => (
                      <SelectItem key={repo} value={repo} className="text-xs">
                        {repo}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={downloadJevModel.isPending || busy}
                  onClick={() => downloadJevModel.mutate()}
                >
                  {downloadJevModel.isPending && <Loader2Icon className="size-3 animate-spin" />}
                  {downloadJevModel.isPending
                    ? t("settings.agentCaps.jev.downloading")
                    : t("settings.agentCaps.jev.downloadModel")}
                </Button>
              </div>
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.jev.state.worker")} stacked>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={startJev.isPending || busy}
                  onClick={() => startJev.mutate()}
                >
                  {startJev.isPending && <Loader2Icon className="size-3 animate-spin" />}
                  {t("settings.agentCaps.jev.start")}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={stopJev.isPending}
                  onClick={() => stopJev.mutate()}
                >
                  {t("settings.agentCaps.jev.stop")}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={jevSelfTest.isPending || !jev?.workerRunning}
                  onClick={() => {
                    setSelfTestMsg(null);
                    jevSelfTest.mutate(undefined, {
                      onSuccess: (r) =>
                        setSelfTestMsg(
                          r.ok
                            ? t("settings.agentCaps.jev.selfTestOk").replace(
                                "{seconds}",
                                String(r.seconds?.toFixed?.(1) ?? "?"),
                              )
                            : `${r.error ?? "self-test failed"}${r.code ? ` (${r.code})` : ""}`,
                        ),
                      onError: (e) => setSelfTestMsg(String(e)),
                    });
                  }}
                >
                  {jevSelfTest.isPending && <Loader2Icon className="size-3 animate-spin" />}
                  {t("settings.agentCaps.jev.selfTest")}
                </Button>
                {selfTestMsg && (
                  <span className="text-xs text-muted-foreground">{selfTestMsg}</span>
                )}
              </div>
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.jev.timeout")}>
              <Input
                className="h-8 w-24 text-xs"
                type="number"
                min={500}
                max={30000}
                placeholder={jevSettingsQuery.data?.settings?.JEV_TIMEOUT_MS ?? "3000"}
                value={jevTimeoutDraft}
                onChange={(e) => setJevTimeoutDraft(e.target.value)}
                onBlur={() => {
                  if (jevTimeoutDraft.trim()) commitJev({ JEV_TIMEOUT_MS: jevTimeoutDraft.trim() });
                  setJevTimeoutDraft("");
                }}
              />
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.jev.minConfidence")}>
              <Input
                className="h-8 w-24 text-xs"
                type="number"
                min={0.05}
                max={0.95}
                step={0.05}
                placeholder={jevSettingsQuery.data?.settings?.JEV_MIN_CONFIDENCE ?? "0.65"}
                value={jevConfDraft}
                onChange={(e) => setJevConfDraft(e.target.value)}
                onBlur={() => {
                  if (jevConfDraft.trim()) commitJev({ JEV_MIN_CONFIDENCE: jevConfDraft.trim() });
                  setJevConfDraft("");
                }}
              />
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.jev.temperature")}>
              <Input
                className="h-8 w-24 text-xs"
                type="number"
                min={0.1}
                max={10}
                step={0.1}
                placeholder={jevSettingsQuery.data?.settings?.JEV_TEMPERATURE ?? "1.0"}
                value={jevTempDraft}
                onChange={(e) => setJevTempDraft(e.target.value)}
                onBlur={() => {
                  if (jevTempDraft.trim()) commitJev({ JEV_TEMPERATURE: jevTempDraft.trim() });
                  setJevTempDraft("");
                }}
              />
            </SettingRow>
            <SettingRow
              title={t("settings.agentCaps.jev.policyMode")}
              description={t("settings.agentCaps.jev.policyMode.desc")}
              stacked
            >
              <Select
                value={jevSettingsQuery.data?.settings?.AGENT_POLICY_MODE || "off"}
                onValueChange={(v) => commitJev({ AGENT_POLICY_MODE: v })}
              >
                <SelectTrigger className="h-8 w-56 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(["off", "shadow", "hybrid"] as const).map((mode) => (
                    <SelectItem key={mode} value={mode} className="text-xs">
                      {t(`settings.agentCaps.jev.policyMode.${mode}`)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </SettingRow>
          </SettingsSection>
        );
      })()}

      {/* 完成判定双门：门1 验没验（verify-gate）→ 门2 验的是不是用户要的（comparator）。
          借鉴 GRH 事件 comparator run：编译通过 ≠ 证明了原命题。auto=弱模型开/强模型关。 */}
      <SettingsSection
        title={t("settings.agentCaps.completionGates.title")}
        description={t("settings.agentCaps.completionGates.desc")}
      >
        <SettingRow
          title={t("settings.agentCaps.completionGates.verifyGate")}
          description={t("settings.agentCaps.completionGates.verifyGate.desc")}
          stacked
        >
          <Select
            value={jevSettingsQuery.data?.settings?.AGENT_VERIFY_GATE_MODE || "auto"}
            onValueChange={(v) => setJevSettings.mutate({ AGENT_VERIFY_GATE_MODE: v })}
          >
            <SelectTrigger className="h-8 w-56 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(["off", "auto", "shadow", "on"] as const).map((mode) => (
                <SelectItem key={mode} value={mode} className="text-xs">
                  {t(`settings.agentCaps.completionGates.mode.${mode}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </SettingRow>
        <SettingRow
          title={t("settings.agentCaps.completionGates.comparator")}
          description={t("settings.agentCaps.completionGates.comparator.desc")}
          stacked
        >
          <Select
            value={jevSettingsQuery.data?.settings?.AGENT_COMPARATOR_MODE || "auto"}
            onValueChange={(v) => setJevSettings.mutate({ AGENT_COMPARATOR_MODE: v })}
          >
            <SelectTrigger className="h-8 w-56 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(["off", "auto", "shadow", "on"] as const).map((mode) => (
                <SelectItem key={mode} value={mode} className="text-xs">
                  {t(`settings.agentCaps.completionGates.mode.${mode}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </SettingRow>
      </SettingsSection>

      {/* 工具路由器：小模型 choice 路由（预判工具 → 裁剪工具集 → 加速首字）。 */}
      {(() => {
        const router = routerQuery.data;
        const routerMode = router?.mode ?? "trim";
        const routerModelPath = router?.modelPath || "";
        const serverBadge = router
          ? router.serverRunning
            ? `${t("settings.agentCaps.router.state.running")} (${router.serverPort ?? "?"})`
            : router.serverStarting
              ? t("settings.agentCaps.router.state.starting")
              : t("settings.agentCaps.router.state.stopped")
          : "…";
        const modelBadge = router
          ? router.modelExists
            ? t("settings.agentCaps.router.state.ready")
            : t("settings.agentCaps.router.state.notSelected")
          : "…";
        // 只列 GGUF（路由走 llama.cpp 单实例），小体积排前面 —— 路由要的就是快。
        // models 是数组字段：后端给错类型（字符串 / null）时 `?? []` 挡不住，
        // 字符串的 .filter 不存在会整页崩，所以先用 Array.isArray 兜一层。
        const rawRouterModels = routerModelsQuery.data?.models;
        const ggufModels = (Array.isArray(rawRouterModels) ? rawRouterModels : [])
          .filter((m) => m?.kind === "gguf")
          .sort((a, b) => (a?.size ?? 0) - (b?.size ?? 0));
        const commitRouter = (values: Record<string, string>) => setRouterSettings.mutate(values);
        return (
          <SettingsSection
            title={t("settings.agentCaps.router.title")}
            description={t("settings.agentCaps.router.desc")}
            actions={
              <Select value={routerMode} onValueChange={(v) => commitRouter({ ROUTER_MODE: v })}>
                <SelectTrigger className="h-8 w-32 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(["off", "shadow", "trim"] as const).map((m) => (
                    <SelectItem key={m} value={m} className="text-xs">
                      {t(`settings.agentCaps.router.mode.${m}`)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            }
          >
            <SettingRow
              title={t("settings.agentCaps.router.state.model")}
              description={routerModelPath || undefined}
            >
              <span className="text-xs text-muted-foreground">{modelBadge}</span>
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.router.state.server")}>
              <span className="text-xs text-muted-foreground">{serverBadge}</span>
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.router.model")} stacked>
              <div className="flex flex-wrap items-center gap-2">
                <Select
                  value={routerModelPath || ""}
                  onValueChange={(v) => commitRouter({ ROUTER_MODEL_PATH: v })}
                >
                  <SelectTrigger className="h-8 w-80 text-xs">
                    <SelectValue placeholder={t("settings.agentCaps.router.modelPlaceholder")} />
                  </SelectTrigger>
                  <SelectContent>
                    {ggufModels.length ? (
                      ggufModels.map((m) => (
                        <SelectItem key={m.path} value={m.path} className="text-xs">
                          {m.repo || m.fileName} · {((m.size ?? 0) / 1024 ** 3).toFixed(1)}GB
                        </SelectItem>
                      ))
                    ) : (
                      <SelectItem value="" className="text-xs">
                        {t("settings.agentCaps.router.noModels")}
                      </SelectItem>
                    )}
                  </SelectContent>
                </Select>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={stopRouter.isPending || !router?.serverRunning}
                  onClick={() => stopRouter.mutate()}
                >
                  {t("settings.agentCaps.router.stopServer")}
                </Button>
              </div>
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.router.timeout")}>
              <Input
                className="h-8 w-24 text-xs"
                type="number"
                min={300}
                max={10000}
                placeholder="1500"
                onBlur={(e) => {
                  const v = e.target.value.trim();
                  if (v) commitRouter({ ROUTER_TIMEOUT_MS: v });
                }}
              />
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.router.maxTools")}>
              <Input
                className="h-8 w-24 text-xs"
                type="number"
                min={8}
                max={64}
                placeholder="16"
                onBlur={(e) => {
                  const v = e.target.value.trim();
                  if (v) commitRouter({ ROUTER_MAX_TOOLS: v });
                }}
              />
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.router.selfTest")} stacked>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={routerSelfTest.isPending || !router?.modelExists}
                  onClick={() => routerSelfTest.mutate()}
                >
                  {routerSelfTest.isPending && <Loader2Icon className="size-3 animate-spin" />}
                  {t("settings.agentCaps.router.runSelfTest")}
                </Button>
                {routerSelfTestResult ? (
                  routerSelfTestResult.ok ? (
                    <span className="text-xs text-muted-foreground">
                      {t("settings.agentCaps.router.selfTestOk", {
                        tool: routerSelfTestResult.topTool ?? "?",
                        confidence: ((routerSelfTestResult.confidence ?? 0) * 100).toFixed(0),
                        seconds: (routerSelfTestResult.seconds ?? 0).toFixed(2),
                      })}
                    </span>
                  ) : (
                    <span className="text-xs text-destructive">{routerSelfTestResult.error}</span>
                  )
                ) : null}
              </div>
            </SettingRow>
          </SettingsSection>
        );
      })()}

      {/* MoA 进度验证器：JEV 量表评分 + 停滞时参考咨询（都由上面的 JEV 引擎驱动）。 */}
      {(() => {
        const moaEnabled = jevSettingsQuery.data?.settings?.MOA_ENABLED === "1";
        const moaInterval = jevSettingsQuery.data?.settings?.MOA_INTERVAL_STEPS ?? "3";
        const moaVerifier = jevSettingsQuery.data?.settings?.MOA_MAX_VERIFIER_CALLS ?? "20";
        const moaReference = jevSettingsQuery.data?.settings?.MOA_MAX_REFERENCE_CALLS ?? "3";
        const commitMoa = (values: Record<string, string>) => setJevSettings.mutate(values);
        const commitDraft = (
          draft: string,
          setter: (v: string) => void,
          key: "MOA_INTERVAL_STEPS" | "MOA_MAX_VERIFIER_CALLS" | "MOA_MAX_REFERENCE_CALLS",
        ) => {
          if (draft.trim()) commitMoa({ [key]: draft.trim() });
          setter("");
        };
        return (
          <SettingsSection
            title={t("settings.agentCaps.moa.title")}
            description={t("settings.agentCaps.moa.desc")}
            actions={
              <Switch
                checked={moaEnabled}
                onCheckedChange={(checked) => commitMoa({ MOA_ENABLED: checked ? "1" : "0" })}
              />
            }
          >
            <SettingRow title={t("settings.agentCaps.moa.interval")}>
              <Input
                className="h-8 w-24 text-xs"
                type="number"
                min={1}
                max={20}
                placeholder={moaInterval}
                value={moaIntervalDraft}
                onChange={(e) => setMoaIntervalDraft(e.target.value)}
                onBlur={() =>
                  commitDraft(moaIntervalDraft, setMoaIntervalDraft, "MOA_INTERVAL_STEPS")
                }
              />
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.moa.maxVerifier")}>
              <Input
                className="h-8 w-24 text-xs"
                type="number"
                min={0}
                max={100}
                placeholder={moaVerifier}
                value={moaVerifierDraft}
                onChange={(e) => setMoaVerifierDraft(e.target.value)}
                onBlur={() =>
                  commitDraft(moaVerifierDraft, setMoaVerifierDraft, "MOA_MAX_VERIFIER_CALLS")
                }
              />
            </SettingRow>
            <SettingRow title={t("settings.agentCaps.moa.maxReference")}>
              <Input
                className="h-8 w-24 text-xs"
                type="number"
                min={0}
                max={10}
                placeholder={moaReference}
                value={moaRefDraft}
                onChange={(e) => setMoaRefDraft(e.target.value)}
                onBlur={() => commitDraft(moaRefDraft, setMoaRefDraft, "MOA_MAX_REFERENCE_CALLS")}
              />
            </SettingRow>
          </SettingsSection>
        );
      })()}
    </div>
  );
}
