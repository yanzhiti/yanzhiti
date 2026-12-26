import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckIcon,
  CircleAlertIcon,
  CrownIcon,
  GlobeIcon,
  LoaderIcon,
  NetworkIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import { Spinner } from "@ui/spinner";
import { Switch } from "@ui/switch";
import { useT } from "@stores/ui-lang";
import { useVipStore } from "@stores/vip";
import { VipApplyDialog } from "./vip-apply-dialog";
import {
  PROXY_MODES,
  maskProxyUrl,
  normalizeProxyUrl,
  proxyForUrl,
  type ProxyConfig,
  type ProxyMode,
} from "@/shared/proxy";
import { cn } from "@/mainview/lib/utils";
import { PageHeader, SettingsSection, SettingRow } from "./setting-ui";

/** 「谁走代理、谁直连」的采样地址：覆盖用户最关心的四类目标。 */
const SAMPLES: { key: string; url: string }[] = [
  {
    key: "settings.proxy.sample.models",
    url: "https://www.modelscope.cn/openapi/v1/models?page=1",
  },
  { key: "settings.proxy.sample.cloud", url: "https://api.openai.com/v1/models" },
  { key: "settings.proxy.sample.local", url: "http://127.0.0.1:8080/v1/models" },
  { key: "settings.proxy.sample.lan", url: "http://192.168.1.9:11434/v1/models" },
];

/**
 * 设置 → 偏好 → 通用：网络代理。
 *
 * 这张卡决定「出去的网络请求怎么走」：云端模型（对话 / 生图 / 语音 / OCR / 视频）、
 * 模型与引擎下载、联网检索、远端备份都按这里的设置走代理，回环地址（本地推理服务、
 * 网关、媒体服务）永远直连 —— 判定规则与主进程同一份（`shared/proxy.ts`），
 * 所以界面上的采样与真实行为不会说两套话。
 */
export function GeneralTab({
  form,
  updateField,
  platform,
}: {
  form: Record<string, string>;
  updateField: (key: string, value: string) => void;
  /** 主进程平台（`getSettings().platform`），用于门控 Windows 专属的开机自启。 */
  platform?: string;
}) {
  const t = useT();
  const queryClient = useQueryClient();
  const [testResult, setTestResult] = useState<string | null>(null);
  // VIP 自助申请弹窗开关。
  const [applyOpen, setApplyOpen] = useState(false);
  // 开机自启失败的如实反馈（开发态 / 注册表拒绝写入时）。
  const [autoLaunchError, setAutoLaunchError] = useState<string | null>(null);

  // VIP 授权状态（订阅整份 store，刷新后本区块会重渲染）。
  const vip = useVipStore();
  // 开发者模式（VIP / 网络激活）：运维向区块与 VIP 授权管理只对它展开。
  const unlocked = useVipStore((s) => s.isVip || s.activated);

  const mode = (PROXY_MODES as readonly string[]).includes(form.PROXY_MODE ?? "")
    ? (form.PROXY_MODE as ProxyMode)
    : "system";
  const rawUrl = form.PROXY_URL ?? "";
  const allowLocalNetwork = (form.PROXY_ALLOW_LOCAL_NETWORK ?? "1") !== "0";
  // 开机自启：仅 Windows 有落地实现（HKCU\...\Run），其它平台显式禁用。
  const autoLaunchSupported = platform === "win32";
  const autoLaunchEnabled = form.AUTO_LAUNCH === "1";
  const urlCheck = rawUrl.trim() ? normalizeProxyUrl(rawUrl) : null;
  const urlInvalid = mode === "custom" && !!urlCheck && !urlCheck.ok;

  // 防卡死保护（草稿直接用 form 里的字符串口径：开关 "1"/"0"、阈值百分比 "85"、保留内存 MB "1024"；
  // 老库缺行时 form 里没有这些键，?? 兜底默认值，避免按钮在设置加载完成前一直禁用）。
  const guardEnabled = (form.MODEL_MEMORY_GUARD ?? "1") !== "0";
  const guardThresholdPct = Number(form.MODEL_MEMORY_GUARD_THRESHOLD ?? "85");
  const guardMinFreeMb = Number(form.MODEL_MEMORY_GUARD_MIN_FREE_MB ?? "1024");
  const guardInputsValid =
    Number.isFinite(guardThresholdPct) &&
    guardThresholdPct >= 50 &&
    guardThresholdPct <= 100 &&
    Number.isFinite(guardMinFreeMb) &&
    guardMinFreeMb >= 128;

  const statusQuery = useQuery({
    queryKey: ["proxy-status"],
    queryFn: () => rpcClient.getProxyStatus(undefined),
    // 系统代理可能被别的程序改掉：进页面时取一次，之后手动刷新（保存 / 测试）即可。
    staleTime: 30_000,
  });

  const saveMutation = useMutation({
    mutationFn: () =>
      rpcClient.updateSettings({
        settings: {
          PROXY_MODE: mode,
          PROXY_URL: rawUrl.trim(),
          PROXY_ALLOW_LOCAL_NETWORK: allowLocalNetwork ? "1" : "0",
        },
      }),
    onSuccess: () => {
      setTestResult(null);
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["proxy-status"] });
    },
    onError: (error: unknown) =>
      setTestResult(t("settings.proxy.testFailed", { error: String(error) })),
  });

  const autoLaunchMutation = useMutation({
    mutationFn: (enabled: boolean) => rpcClient.setAutoLaunch({ enabled }),
    onSuccess: (result) => {
      setAutoLaunchError(result.ok ? null : (result.error ?? t("settings.autolaunch.failed")));
      // 以主进程真实结果为准：开发态写不进去时把开关退回去，而不是停在「已开」。
      updateField("AUTO_LAUNCH", result.ok && result.enabled ? "1" : "0");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error: unknown) => {
      updateField("AUTO_LAUNCH", "0");
      setAutoLaunchError(t("settings.autolaunch.failed", { error: String(error) }));
    },
  });

  const testMutation = useMutation({
    // 带上表单里正在编辑的值：用户可以先填地址试通再保存。
    mutationFn: () =>
      rpcClient.testProxy({
        mode,
        url: rawUrl.trim(),
        allowLocalNetwork,
      }),
    onSuccess: (result) => {
      setTestResult(
        result.ok
          ? t("settings.proxy.testOk", {
              status: String(result.status ?? 200),
              ms: String(result.latencyMs ?? 0),
              host: result.target ?? "",
            })
          : t("settings.proxy.testFailed", { error: result.error ?? "" }),
      );
      queryClient.invalidateQueries({ queryKey: ["proxy-status"] });
    },
    onError: (error) => {
      setTestResult(t("settings.proxy.testFailed", { error: String(error) }));
    },
  });

  // 防卡死保护保存：把界面口径（百分比 / MB）原样落库，主进程 guard 读取时钳范围。
  const guardSaveMutation = useMutation({
    mutationFn: () =>
      rpcClient.updateSettings({
        settings: {
          MODEL_MEMORY_GUARD: guardEnabled ? "1" : "0",
          MODEL_MEMORY_GUARD_THRESHOLD: String(guardThresholdPct),
          MODEL_MEMORY_GUARD_MIN_FREE_MB: String(guardMinFreeMb),
        },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error: unknown) =>
      setTestResult(t("settings.proxy.testFailed", { error: String(error) })),
  });

  // 采样用「当前界面上的草稿」而不是已保存的值：换完就能看到谁走代理，不用先保存。
  const status = statusQuery.data;
  const draftConfig: ProxyConfig = {
    mode,
    url:
      mode === "custom"
        ? urlCheck?.ok
          ? urlCheck.url
          : ""
        : mode === "system"
          ? (status?.systemUrl ?? "")
          : "",
    allowLocalNetwork,
  };
  const effectiveLabel =
    mode === "none"
      ? t("settings.proxy.direct")
      : draftConfig.url
        ? maskProxyUrl(draftConfig.url)
        : t("settings.proxy.direct");

  const saveDisabled =
    saveMutation.isPending || urlInvalid || (mode === "custom" && !rawUrl.trim());

  return (
    <div className="flex flex-col gap-4">
      <PageHeader title={t("settings.general.title")} description={t("settings.general.desc")} />

      {/* 开机自启：注册表 HKCU\...\Run 一项；开发态（bun run）没有可自启的宿主，
          开关会退回并给出原因，而不是假装成功。 */}
      <SettingsSection
        title={t("settings.autolaunch.title")}
        description={t("settings.autolaunch.desc")}
      >
        <SettingRow
          title={t("settings.autolaunch.enable")}
          description={
            autoLaunchSupported
              ? t("settings.autolaunch.enableDesc")
              : t("settings.autolaunch.unsupported")
          }
        >
          <Switch
            checked={autoLaunchEnabled}
            disabled={!autoLaunchSupported || autoLaunchMutation.isPending}
            onCheckedChange={(next) => autoLaunchMutation.mutate(next)}
            aria-label={t("settings.autolaunch.enable")}
          />
        </SettingRow>
        {autoLaunchError && (
          <div className="flex items-start gap-1 border-b px-4 py-2 text-[11px] text-destructive last:border-b-0">
            <CircleAlertIcon className="mt-0.5 size-3 shrink-0" />
            {autoLaunchError}
          </div>
        )}
      </SettingsSection>

      <SettingsSection title={t("settings.proxy.title")} description={t("settings.proxy.desc")}>
        <SettingRow title={t("settings.proxy.mode")} description={t("settings.proxy.modeDesc")}>
          <Select
            value={mode}
            onValueChange={(value) => {
              updateField("PROXY_MODE", value);
              setTestResult(null);
            }}
          >
            <SelectTrigger className="h-8 w-40 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="system">{t("settings.proxy.mode.system")}</SelectItem>
              <SelectItem value="custom">{t("settings.proxy.mode.custom")}</SelectItem>
              <SelectItem value="none">{t("settings.proxy.mode.none")}</SelectItem>
            </SelectContent>
          </Select>
        </SettingRow>

        {mode === "custom" && (
          <SettingRow
            title={t("settings.proxy.url")}
            description={t("settings.proxy.urlDesc")}
            stacked
          >
            <Input
              value={rawUrl}
              onChange={(e) => {
                updateField("PROXY_URL", e.target.value);
                setTestResult(null);
              }}
              placeholder="http://127.0.0.1:7890"
              spellCheck={false}
              className={cn("h-8 font-mono text-xs", urlInvalid && "border-destructive")}
            />
            {urlCheck && !urlCheck.ok && (
              <p className="flex items-start gap-1 text-[11px] text-destructive">
                <CircleAlertIcon className="mt-0.5 size-3 shrink-0" />
                {urlCheck.error}
              </p>
            )}
          </SettingRow>
        )}

        <SettingRow
          title={t("settings.proxy.allowLocalNetwork")}
          description={t("settings.proxy.allowLocalNetworkDesc")}
        >
          <Switch
            checked={allowLocalNetwork}
            onCheckedChange={(on) => updateField("PROXY_ALLOW_LOCAL_NETWORK", on ? "1" : "0")}
            aria-label={t("settings.proxy.allowLocalNetwork")}
          />
        </SettingRow>

        <SettingRow
          title={t("settings.proxy.current")}
          description={t("settings.proxy.currentDesc")}
        >
          <div className="flex items-center gap-2">
            <span className="flex items-center gap-1.5 font-mono text-[11px] text-muted-foreground">
              {mode === "none" || !draftConfig.url ? (
                <NetworkIcon className="size-3.5" />
              ) : (
                <GlobeIcon className="size-3.5 text-primary" />
              )}
              {effectiveLabel}
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 text-xs"
              disabled={testMutation.isPending || saveDisabled}
              onClick={() => testMutation.mutate()}
            >
              {testMutation.isPending ? (
                <LoaderIcon data-icon="inline-start" className="animate-spin" />
              ) : (
                <GlobeIcon data-icon="inline-start" />
              )}
              {testMutation.isPending ? t("settings.proxy.testing") : t("settings.proxy.test")}
            </Button>
          </div>
        </SettingRow>

        {testResult && (
          <div className="border-b px-4 py-2 text-[11px] text-muted-foreground">{testResult}</div>
        )}

        {/* 采样明细 / PAC 提示偏运维向：普通用户只关心代理开没开、通不通，ADMIN 才展开。 */}
        {unlocked && (
          <div className="flex flex-col gap-1 px-4 py-3">
            <Label className="text-[11px] font-normal text-muted-foreground">
              {t("settings.proxy.samples")}
            </Label>
            {SAMPLES.map((sample) => {
              const viaProxy = proxyForUrl(sample.url, draftConfig) != null;
              return (
                <div
                  key={sample.key}
                  data-slot="proxy-sample"
                  data-via-proxy={viaProxy ? "true" : "false"}
                  className="flex items-center gap-2 text-[11px]"
                >
                  <span className="w-36 shrink-0 truncate text-muted-foreground">
                    {t(sample.key)}
                  </span>
                  <span className="min-w-0 flex-1 truncate font-mono text-muted-foreground/70">
                    {new URL(sample.url).host}
                  </span>
                  <span
                    className={cn(
                      "rounded px-1.5 py-0.5",
                      viaProxy ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground",
                    )}
                  >
                    {viaProxy ? t("settings.proxy.viaProxy") : t("settings.proxy.direct")}
                  </span>
                </div>
              );
            })}
          </div>
        )}

        {unlocked && mode === "system" && status?.pacUrl && !status.systemUrl && (
          <div className="border-b px-4 py-2 text-[11px] text-amber-600 dark:text-amber-500">
            {t("settings.proxy.pacHint")}
          </div>
        )}

        <div className="flex items-center gap-3 px-4 py-3">
          <Button size="sm" onClick={() => saveMutation.mutate()} disabled={saveDisabled}>
            {saveMutation.isPending ? (
              <Spinner data-icon="inline-start" />
            ) : saveMutation.isSuccess ? (
              <CheckIcon data-icon="inline-start" />
            ) : null}
            {saveMutation.isSuccess ? t("common.saved") : t("common.save")}
          </Button>
          <p className="text-[11px] text-muted-foreground">{t("settings.proxy.hint")}</p>
        </div>
      </SettingsSection>

      {/* 防卡死保护：三层防线（启动前预检 / 运行中低内存自动卸载 / 启动超时清孤儿）
          的用户开关与阈值，逻辑在 bun/model-memory-guard.ts。 */}
      <SettingsSection
        title={t("settings.memoryGuard.title")}
        description={t("settings.memoryGuard.desc")}
      >
        <SettingRow
          title={t("settings.memoryGuard.enable")}
          description={t("settings.memoryGuard.enableDesc")}
        >
          <Switch
            checked={guardEnabled}
            onCheckedChange={(on) => updateField("MODEL_MEMORY_GUARD", on ? "1" : "0")}
            aria-label={t("settings.memoryGuard.enable")}
          />
        </SettingRow>

        <SettingRow
          title={t("settings.memoryGuard.threshold")}
          description={t("settings.memoryGuard.thresholdDesc")}
        >
          <Input
            type="number"
            min={50}
            max={100}
            value={form.MODEL_MEMORY_GUARD_THRESHOLD ?? "85"}
            onChange={(e) => updateField("MODEL_MEMORY_GUARD_THRESHOLD", e.target.value)}
            aria-label={t("settings.memoryGuard.threshold")}
            className={cn("h-8 w-24 text-xs", !guardInputsValid && "border-destructive")}
          />
        </SettingRow>

        <SettingRow
          title={t("settings.memoryGuard.minFree")}
          description={t("settings.memoryGuard.minFreeDesc")}
        >
          <Input
            type="number"
            min={128}
            step={128}
            value={form.MODEL_MEMORY_GUARD_MIN_FREE_MB ?? "1024"}
            onChange={(e) => updateField("MODEL_MEMORY_GUARD_MIN_FREE_MB", e.target.value)}
            aria-label={t("settings.memoryGuard.minFree")}
            className={cn("h-8 w-32 text-xs", !guardInputsValid && "border-destructive")}
          />
        </SettingRow>

        <div className="flex items-center gap-3 border-t px-4 py-3">
          <Button
            size="sm"
            onClick={() => guardSaveMutation.mutate()}
            disabled={guardSaveMutation.isPending || !guardInputsValid}
          >
            {guardSaveMutation.isPending ? (
              <Spinner data-icon="inline-start" />
            ) : guardSaveMutation.isSuccess ? (
              <CheckIcon data-icon="inline-start" />
            ) : null}
            {guardSaveMutation.isSuccess ? t("common.saved") : t("common.save")}
          </Button>
          <p className="text-[11px] text-muted-foreground">{t("settings.memoryGuard.hint")}</p>
        </div>
      </SettingsSection>

      {/* VIP 授权管理（状态 / machineId 抄录 / 自助申请）：授权分发走私下渠道，
          授权状态由高级功能栏本身体现即可，这块管理界面只对 ADMIN 可见。 */}
      {unlocked && (
        <SettingsSection title={t("vip.title")} description={t("vip.desc")}>
          <div className="px-4 py-3">
            <div
              className={cn(
                "flex items-center gap-2 rounded-md px-3 py-2 text-xs",
                vip.isVip ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground",
              )}
            >
              {vip.isVip ? (
                <CrownIcon className="size-4" />
              ) : (
                <CircleAlertIcon className="size-4" />
              )}
              <span className="font-medium">
                {vip.isVip
                  ? t("vip.active", {
                      tier:
                        vip.tier === "owner"
                          ? t("vip.tier.owner")
                          : vip.tier === "vip"
                            ? t("vip.tier.vip")
                            : t("vip.tier.trial"),
                    })
                  : t("vip.inactive")}
              </span>
            </div>

            {/* 本机标识：加白名单时直接抄，避免手敲出错。 */}
            <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[11px]">
              <dt className="text-muted-foreground">{t("vip.machineLabel")}</dt>
              <dd className="font-mono break-all">{vip.machineName || "—"}</dd>
              <dt className="text-muted-foreground">{t("vip.idLabel")}</dt>
              <dd className="font-mono break-all text-muted-foreground/80">
                {vip.machineId || "—"}
              </dd>
            </dl>

            {vip.expiresAt != null && (
              <p className="mt-2 text-[11px] text-muted-foreground">
                {t("vip.expires", { date: new Date(vip.expiresAt).toLocaleDateString() })}
              </p>
            )}
            {vip.error && (
              <p className="mt-2 flex items-start gap-1 text-[11px] text-destructive">
                <CircleAlertIcon className="mt-0.5 size-3 shrink-0" />
                {vip.error}
              </p>
            )}
          </div>

          <div className="flex items-center gap-3 border-t px-4 py-3">
            <Button
              size="sm"
              variant="outline"
              disabled={vip.loading}
              onClick={() => setApplyOpen(true)}
            >
              <CrownIcon data-icon="inline-start" className="size-3.5" />
              {t("vip.apply.button")}
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={vip.loading}
              onClick={() => void vip.refresh(true)}
            >
              {vip.loading ? (
                <LoaderIcon data-icon="inline-start" className="animate-spin" />
              ) : (
                <CrownIcon data-icon="inline-start" className="size-3.5" />
              )}
              {t("vip.check")}
            </Button>
            <p className="text-[11px] text-muted-foreground">{t("vip.hint")}</p>
          </div>
        </SettingsSection>
      )}

      {unlocked && <VipApplyDialog open={applyOpen} onOpenChange={setApplyOpen} />}

      <p className="text-[11px] text-muted-foreground">{t("settings.proxy.updateHint")}</p>
    </div>
  );
}
