import * as Yanzhiti07Sidecar from "./yanzhiti07-sidecar";
import { updateSettings } from "./db/settings";
import type {
  HealthProbeResult,
  RsiProbeResult,
  SidecarStatus,
} from "./yanzhiti07-sidecar";

/** RPC 层只读探针：委托给 sidecar 调 GET /api/rsi/status（不写账本/不调模型）。 */
export async function rpcYanzhiti07Probe() {
  return Yanzhiti07Sidecar.probeYanzhiti07RsiStatus();
}

export type Yanzhiti07SidecarViewConfig = {
  mode: string;
  port: string;
  repoDir: string;
  pythonConfigured: boolean;
};

export type Yanzhiti07SidecarView = {
  status: SidecarStatus;
  config: Yanzhiti07SidecarViewConfig;
  health: HealthProbeResult | null;
  rsi: RsiProbeResult | null;
  error?: string;
};

/**
 * 桌面 UI 读取的唯一聚合入口：sidecar 状态 + 配置快照（不回传 token）+ 运行中时的健康/RSI 摘要。
 * 失败信息只保留脱敏后的 reason 字符串，不回传子进程环境或凭据。
 */
export async function getYanzhiti07SidecarView(): Promise<Yanzhiti07SidecarView> {
  const status = Yanzhiti07Sidecar.getYanzhiti07Status();
  const config: Yanzhiti07SidecarViewConfig = {
    mode: "disabled",
    port: "8655",
    repoDir: "",
    pythonConfigured: false,
  };
  try {
    const resolved = Yanzhiti07Sidecar.readSidecarConfig();
    config.mode = resolved.mode === "enabled" ? "enabled" : "disabled";
    config.port = resolved.port;
    config.repoDir = resolved.repoDir;
    config.pythonConfigured = Boolean(resolved.python);
  } catch {
    // 配置读取失败时保持保守默认值
  }

  let health: HealthProbeResult | null = null;
  let rsi: RsiProbeResult | null = null;
  let error: string | undefined;
  if (status.state === "running") {
    try {
      health = await Yanzhiti07Sidecar.probeYanzhiti07();
      if (!health.ok) error = health.error ?? "health_failed";
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    }
    try {
      rsi = await Yanzhiti07Sidecar.probeYanzhiti07RsiStatus();
      if (!rsi.ok && !error) error = rsi.error ?? "rsi_probe_failed";
    } catch (err) {
      if (!error) error = err instanceof Error ? err.message : String(err);
    }
  } else if (status.reason) {
    error = status.reason;
  }
  return { status, config, health, rsi, error };
}

export type Yanzhiti07SetEnabledResult = {
  ok: boolean;
  status: SidecarStatus;
  error?: string;
};

/**
 * UI 启停开关：先持久化 YANZHITI07_SIDECAR_MODE（device 域 settings 唯一真源），
 * 再走既有 sidecar start/stop 状态机；失败只降级并回传脱敏 reason，不抛异常给渲染层。
 */
export async function setYanzhiti07SidecarEnabled(
  enabled: boolean,
): Promise<Yanzhiti07SetEnabledResult> {
  try {
    updateSettings({
      YANZHITI07_SIDECAR_MODE: enabled ? "enabled" : "disabled",
    });
  } catch (err) {
    return {
      ok: false,
      status: Yanzhiti07Sidecar.getYanzhiti07Status(),
      error: err instanceof Error ? err.message : String(err),
    };
  }
  try {
    const status = enabled
      ? await Yanzhiti07Sidecar.startYanzhiti07()
      : await Yanzhiti07Sidecar.stopYanzhiti07();
    const ok = enabled
      ? status.state === "running"
      : status.state === "stopped" || status.state === "disabled";
    return {
      ok,
      status,
      error: ok ? undefined : status.reason ?? "sidecar_not_running",
    };
  } catch (err) {
    return {
      ok: false,
      status: Yanzhiti07Sidecar.getYanzhiti07Status(),
      error: err instanceof Error ? err.message : String(err),
    };
  }
}
