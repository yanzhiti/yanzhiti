import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BoxIcon,
  CheckIcon,
  CopyIcon,
  DownloadIcon,
  Loader2Icon,
  MonitorIcon,
  PlusIcon,
  RefreshCwIcon,
  TerminalIcon,
  WrenchIcon,
  XIcon,
} from "lucide-react";

import { Card, CardContent, CardHeader, CardTitle } from "@ui/card";
import { Button } from "@ui/button";
import { Badge } from "@ui/badge";
import { Switch } from "@ui/switch";
import { rpcClient } from "@lib/rpc";
import { useT } from "@stores/ui-lang";
import { useAppStore } from "@stores/app";
import { useChatStore } from "@stores/chat";
import { useSolidcraftDownloadStore } from "@stores/solidcraft-download";
import type { McpServerConfig } from "@/shared/mcp";

function buildSolidcraftServer(cliPath: string): McpServerConfig {
  return {
    name: "solidcraft",
    type: "stdio",
    command: cliPath,
    args: ["mcp"],
    url: "",
    headers: {},
    env: {},
    enabled: true,
  };
}

// 示例指令走 i18n（cad.examples.1-4），中英文界面各自切换；跳 Agent 时传 t(ex) 的译文
const EXAMPLES = ["cad.examples.1", "cad.examples.2", "cad.examples.3", "cad.examples.4"];

export function CadScreen() {
  const t = useT();
  const setActiveApp = useAppStore((s) => s.setActiveApp);
  const qc = useQueryClient();
  const [copied, setCopied] = useState<number | null>(null);
  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["mcp-servers"],
    queryFn: () => rpcClient.mcpListServers(),
  });

  const server = data?.servers.find((s) => s.name === "solidcraft");
  const connected = server?.status?.connected ?? false;
  const toolCount = server?.status?.toolCount ?? 0;

  const addMutation = useMutation({
    mutationFn: (srv: McpServerConfig) => rpcClient.mcpSaveServer({ server: srv }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["mcp-servers"] }),
  });

  // 重新连接：复用设置页的测试连接（带 id 时主进程按库里配置连，成功写回连接缓存）。
  // 进页面若发现未连接自动试一次（启动预热是静默的，失败后没人重试，徽标会一直挂红）；
  // retriedRef 保证每个服务器只自动试一次，失败后由用户手动点按钮。
  const reconnectMutation = useMutation({
    mutationFn: (srv: McpServerConfig) => rpcClient.mcpTestServer({ server: srv }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["mcp-servers"] }),
  });
  const retriedRef = useRef<number | null>(null);
  useEffect(() => {
    if (isLoading || !server || connected) return;
    const sid = server.id ?? -1;
    if (retriedRef.current === sid) return;
    retriedRef.current = sid;
    reconnectMutation.mutate(server);
    // 依赖里不含 mutation 对象：retriedRef 已挡住重复触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLoading, server, connected]);

  const copyAndOpen = async (text: string, idx: number) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {}
    setCopied(idx);
    if (copyTimer.current) clearTimeout(copyTimer.current);
    copyTimer.current = setTimeout(() => setCopied(null), 2000);
    // 与提示词库「去试试」同一入口：塞进 pendingPrompt，Agent 页 Composer 的
    // useEffect 会把它填进输入框并聚焦 —— 只跳页不预填，用户还得手动粘贴。
    useChatStore.getState().setPendingPrompt(text);
    setActiveApp("agent");
  };

  // Solidcraft 安装包下载：进度靠主进程推送（solidcraftDownloadChanged）。推送在
  // 个别环境会静默丢失（实测出现过下载全程收不到进度的情况），所以下载中另加
  // 1s 轮询兜底 —— 状态是整体快照，轮询与推送混用无一致性风险。
  const dl = useSolidcraftDownloadStore((s) => s.state);
  const busy = dl.phase === "downloading" || dl.phase === "installing";
  useEffect(() => {
    rpcClient
      .solidcraftDownloadStatus()
      .then(({ state }) => useSolidcraftDownloadStore.getState().setState(state))
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(() => {
      rpcClient
        .solidcraftDownloadStatus()
        .then(({ state }) => useSolidcraftDownloadStore.getState().setState(state))
        .catch(() => {});
    }, 1000);
    return () => clearInterval(timer);
  }, [busy]);

  // 本机安装检测：装完（含重启后）显示「已安装」与 CLI 真实路径，MCP 配置也用它。
  const { data: installInfo } = useQuery({
    queryKey: ["solidcraft-install"],
    queryFn: () => rpcClient.solidcraftDetectInstall(),
  });
  const cliPath = installInfo?.cliPath ?? null;

  const startDownload = useMutation({
    mutationFn: () => rpcClient.solidcraftDownloadStart(),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["solidcraft-install"] }),
  });
  const cancelDownload = useMutation({
    mutationFn: () => rpcClient.solidcraftDownloadCancel(),
  });

  // GUI 实时会话：开关（意图）持久化在主进程；guiRunning 是端口实时探测，
  // 5s 轮询让窗口被手动关掉时徽标跟得上。
  const { data: guiState } = useQuery({
    queryKey: ["solidcraft-gui"],
    queryFn: async () => (await rpcClient.solidcraftGuiState()).state,
    refetchInterval: 5000,
  });
  const guiMutation = useMutation({
    mutationFn: (enabled: boolean) => rpcClient.solidcraftGuiSet({ enabled }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["solidcraft-gui"] }),
  });
  const guiLaunchFailed =
    guiState?.enabled &&
    !guiState.guiRunning &&
    !!guiState.detail &&
    guiState.detail !== "gui-not-running" &&
    guiState.detail !== "control-port-not-listening";

  return (
    // flex-1 + min-h-0 + overflow-y-auto：布局容器是 overflow-hidden，页面自带滚动
    // （与 benchmark-screen 同一写法），否则窗口矮时「安装步骤」被裁掉且滚不动。
    <div className="mx-auto flex min-h-0 w-full max-w-3xl flex-1 flex-col gap-6 overflow-y-auto p-6">
      <div className="flex items-center gap-3">
        <BoxIcon className="size-8 text-primary" />
        <div>
          <h1 className="text-xl font-semibold">{t("cad.title")}</h1>
          <p className="text-sm text-muted-foreground">{t("cad.subtitle")}</p>
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center justify-between">
            <span className="flex items-center gap-2">
              <WrenchIcon className="size-4" /> Solidcraft MCP
            </span>
            {isLoading ? (
              <Loader2Icon className="size-4 animate-spin" />
            ) : !server ? (
              <Badge variant="secondary">{t("cad.status.notConfigured")}</Badge>
            ) : connected ? (
              <Badge variant="default" className="bg-success-emphasis">
                {t("cad.status.connected")} · {toolCount} {t("cad.status.tools")}
              </Badge>
            ) : (
              <Badge variant="destructive">{t("cad.status.disconnected")}</Badge>
            )}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {!server ? (
            <div className="flex flex-col gap-3">
              <p className="text-sm text-muted-foreground">{t("cad.installHint")}</p>
              <Button
                onClick={() =>
                  addMutation.mutate(
                    buildSolidcraftServer(
                      cliPath ?? "C:\\Program Files\\SolidCraft\\solidcraft-cli.exe",
                    ),
                  )
                }
                disabled={addMutation.isPending}
              >
                <PlusIcon className="size-4" /> {t("cad.addServer")}
              </Button>
              {cliPath && (
                <p className="text-xs text-muted-foreground">
                  {t("cad.detectedPath", { path: cliPath })}
                </p>
              )}
            </div>
          ) : (
            <div className="text-sm text-muted-foreground">
              <code className="rounded bg-muted px-1.5 py-0.5">{server.command}</code>
            </div>
          )}

          {/* 已配置但未连接：给手动重连入口 + 失败原因（启动预热失败是静默的） */}
          {server && !connected && (
            <div className="mt-3 flex flex-col gap-2 border-t pt-3">
              <div>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={reconnectMutation.isPending}
                  onClick={() => reconnectMutation.mutate(server)}
                >
                  {reconnectMutation.isPending ? (
                    <Loader2Icon className="size-4 animate-spin" />
                  ) : (
                    <RefreshCwIcon className="size-4" />
                  )}
                  {t("cad.reconnect")}
                </Button>
              </div>
              {reconnectMutation.isError && (
                <p className="text-xs text-destructive">
                  {t("cad.reconnect.failed", {
                    error:
                      reconnectMutation.error instanceof Error
                        ? reconnectMutation.error.message
                        : String(reconnectMutation.error),
                  })}
                </p>
              )}
            </div>
          )}

          {installInfo?.installed && (
            <div className="mt-3 flex flex-col gap-1.5 border-t pt-3">
              <div className="flex items-center justify-between gap-3">
                <div className="flex min-w-0 items-center gap-2">
                  <MonitorIcon className="size-4 shrink-0" />
                  <span className="text-sm font-medium">{t("cad.gui.toggle")}</span>
                  {guiMutation.isPending ? (
                    <Badge variant="secondary">
                      <Loader2Icon className="size-3 animate-spin" />
                      {t("cad.gui.switching")}
                    </Badge>
                  ) : guiState?.enabled && guiState.guiRunning ? (
                    <Badge className="bg-success-emphasis">{t("cad.gui.badge.live")}</Badge>
                  ) : guiState?.enabled ? (
                    // 开关开了但窗口还没起：懒启动语义，Agent 建模时才拉 —— 不是「无头模式」。
                    <Badge variant="secondary">{t("cad.gui.badge.pending")}</Badge>
                  ) : (
                    <Badge variant="secondary">{t("cad.gui.badge.headless")}</Badge>
                  )}
                </div>
                <Switch
                  size="sm"
                  checked={guiState?.enabled ?? false}
                  disabled={guiMutation.isPending}
                  onCheckedChange={(v) => guiMutation.mutate(v)}
                />
              </div>
              <p className="text-xs text-muted-foreground">{t("cad.gui.desc")}</p>
              {guiLaunchFailed && (
                <p className="text-xs text-destructive">
                  {t("cad.gui.launchFailed", { error: guiState?.detail ?? "" })}
                </p>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{t("cad.examples.title")}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {EXAMPLES.map((ex, i) => (
            <div key={i} className="flex items-center justify-between gap-3 rounded-lg border p-3">
              <span className="text-sm">{t(ex)}</span>
              <Button variant="ghost" size="sm" onClick={() => copyAndOpen(t(ex), i)}>
                {copied === i ? <CheckIcon className="size-4" /> : <CopyIcon className="size-4" />}
                {t("cad.examples.openAgent")}
              </Button>
            </div>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <TerminalIcon className="size-4" /> {t("cad.install.title")}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {installInfo?.installed && cliPath && (
            <div className="mb-2 flex items-center gap-1.5 rounded-lg border border-success-emphasis/25 bg-success-emphasis/10 px-2.5 py-1.5 text-xs">
              <CheckIcon className="size-3.5 shrink-0 text-success-emphasis" />
              <span className="shrink-0 font-medium text-success-emphasis">
                {t("cad.install.installed")}
              </span>
              <code className="min-w-0 flex-1 truncate rounded bg-muted px-1.5 py-0.5 text-muted-foreground">
                {cliPath}
              </code>
            </div>
          )}
          {/* 装完就收敛：已配置什么都不显示，未配置只留一句引导；步骤和下载按钮仅未安装时出现 */}
          {installInfo?.installed ? (
            !server && (
              <p className="text-sm text-muted-foreground">{t("cad.install.configHint")}</p>
            )
          ) : (
            <ol className="list-inside list-decimal space-y-1.5 text-sm text-muted-foreground">
              <li>
                {t("cad.install.step1")}{" "}
                <Button
                  size="sm"
                  variant="outline"
                  className="h-7"
                  disabled={busy || startDownload.isPending}
                  onClick={() => startDownload.mutate()}
                >
                  {dl.phase === "downloading" ? (
                    <Loader2Icon className="size-4 animate-spin" />
                  ) : (
                    <DownloadIcon className="size-4" />
                  )}
                  {t("cad.download.button")}
                </Button>
              </li>
              <li>{t("cad.install.step2")}</li>
              <li>{t("cad.install.step3")}</li>
              <li>{t("cad.install.step4")}</li>
            </ol>
          )}
          {dl.phase !== "idle" && (
            <div className="mt-2.5 space-y-1.5 rounded-lg border bg-muted/30 p-2.5">
              {dl.phase === "downloading" && (
                <>
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span>
                      {dl.percent != null
                        ? t("cad.download.downloading", {
                            percent: String(Math.round(dl.percent)),
                          })
                        : t("cad.download.preparing")}
                    </span>
                    <span className="text-muted-foreground">
                      {dl.speed > 0 ? `${(dl.speed / 1048576).toFixed(1)} MB/s` : ""}
                    </span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full bg-primary transition-all"
                      style={{ width: `${Math.round(dl.percent ?? 0)}%` }}
                    />
                  </div>
                  <div className="flex justify-end">
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7"
                      disabled={cancelDownload.isPending}
                      onClick={() => cancelDownload.mutate()}
                    >
                      <XIcon className="size-4" /> {t("cad.download.cancel")}
                    </Button>
                  </div>
                </>
              )}
              {dl.phase === "installing" && (
                <p className="flex items-center gap-2 text-xs">
                  <Loader2Icon className="size-3.5 animate-spin" />
                  {t("cad.download.installing")}
                </p>
              )}
              {dl.phase === "completed" && (
                <p className="flex items-center gap-2 text-xs text-success-emphasis">
                  <CheckIcon className="size-3.5" /> {t("cad.download.completed")}
                </p>
              )}
              {dl.phase === "failed" && (
                <div className="flex items-center justify-between gap-2 text-xs">
                  <span className="text-destructive">
                    {t("cad.download.failed", { error: dl.error ?? "" })}
                  </span>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7 shrink-0"
                    onClick={() => startDownload.mutate()}
                  >
                    {t("cad.download.retry")}
                  </Button>
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
