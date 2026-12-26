import * as Yanzhiti07Sidecar from "./yanzhiti07-sidecar";
import * as Gateway from "./gateway";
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

export type Yanzhiti07ModelsSummary = {
  ok: boolean;
  endpoint: string;
  models: string[];
  error?: string;
};

export type DeskGatewayModelsSummary = {
  ok: boolean;
  localOnly: boolean;
  gatewayRunning: boolean;
  models: string[];
  error?: string;
};

export type ModelsDiffSummary = {
  onlyIn07: string[];
  onlyInDesk: string[];
  common: string[];
  counts: { from07: number; fromDesk: number; onlyIn07: number; onlyInDesk: number; common: number };
};

export type Yanzhiti07ModelsVisibility = {
  from07: Yanzhiti07ModelsSummary;
  fromDesk: DeskGatewayModelsSummary;
  diff: ModelsDiffSummary;
  error?: string;
};

export type Yanzhiti07SidecarView = {
  status: SidecarStatus;
  config: Yanzhiti07SidecarViewConfig;
  health: HealthProbeResult | null;
  rsi: RsiProbeResult | null;
  models: Yanzhiti07ModelsVisibility | null;
  error?: string;
};

async function fetchJsonList(
  url: string,
  timeoutMs: number,
): Promise<{ ok: boolean; status: number | null; body: unknown; error?: string }> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), Math.max(1, timeoutMs));
  try {
    const res = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    if (res.status !== 200) {
      return { ok: false, status: res.status, body: null, error: `http_${res.status}` };
    }
    const body = (await res.json()) as unknown;
    return { ok: true, status: 200, body };
  } catch (err) {
    return {
      ok: false,
      status: null,
      body: null,
      error: controller.signal.aborted ? "timeout" : err instanceof Error ? err.message : String(err),
    };
  } finally {
    clearTimeout(timer);
  }
}

function idsFromLocalModels(body: unknown): string[] {
  if (!Array.isArray(body)) return [];
  const out: string[] = [];
  for (const item of body) {
    if (item !== null && typeof item === "object") {
      const rec = item as Record<string, unknown>;
      const id = typeof rec.id === "string" ? rec.id : typeof rec.name === "string" ? rec.name : "";
      if (id) out.push(id);
    }
  }
  return Array.from(new Set(out)).sort();
}

function idsFromProviders(body: unknown): string[] {
  if (!Array.isArray(body)) return [];
  const out: string[] = [];
  for (const prov of body) {
    if (prov === null || typeof prov !== "object") continue;
    const models = (prov as Record<string, unknown>).models;
    if (!Array.isArray(models)) continue;
    for (const m of models) {
      if (m !== null && typeof m === "object") {
        const rec = m as Record<string, unknown>;
        const id = typeof rec.id === "string" ? rec.id : typeof rec.name === "string" ? rec.name : "";
        if (id) out.push(id);
      } else if (typeof m === "string" && m) {
        out.push(m);
      }
    }
  }
  return Array.from(new Set(out)).sort();
}

/**
 * 只读拉取 07 可用模型清单：实测 /v1/models 在 07 app 上返回 404；
 * 实际只读端点优先 /api/local-models/models（扁平本地模型清单），
 * 失效/为空时回退 /api/models（provider 列表内嵌套 models 拍平）。不写任何数据。
 */
async function collect07Models(port: number, timeoutMs: number): Promise<Yanzhiti07ModelsSummary> {
  const base = `http://127.0.0.1:${port}`;
  const localUrl = `${base}/api/local-models/models`;
  const local = await fetchJsonList(localUrl, timeoutMs);
  if (local.ok) {
    const ids = idsFromLocalModels(local.body);
    if (ids.length > 0) {
      return { ok: true, endpoint: "/api/local-models/models", models: ids };
    }
  }
  const providersUrl = `${base}/api/models`;
  const providers = await fetchJsonList(providersUrl, timeoutMs);
  if (providers.ok) {
    const ids = idsFromProviders(providers.body);
    return { ok: true, endpoint: "/api/models", models: ids };
  }
  return {
    ok: false,
    endpoint: "/api/local-models/models",
    models: [],
    error: providers.error ?? local.error ?? "models_probe_failed",
  };
}

async function collectModelsVisibility(port: number, timeoutMs: number): Promise<Yanzhiti07ModelsVisibility> {
  const from07 = await collect07Models(port, timeoutMs);
  let fromDesk: DeskGatewayModelsSummary;
  try {
    const res = await Gateway.listGatewayModelIdsForView();
    fromDesk = {
      ok: res.ok,
      localOnly: res.localOnly,
      gatewayRunning: res.gatewayRunning,
      models: res.ids,
      error: res.error,
    };
  } catch (err) {
    fromDesk = {
      ok: false,
      localOnly: true,
      gatewayRunning: false,
      models: [],
      error: err instanceof Error ? err.message : String(err),
    };
  }
  const set07 = new Set(from07.models);
  const setDesk = new Set(fromDesk.models);
  const onlyIn07 = from07.models.filter((id) => !setDesk.has(id));
  const onlyInDesk = fromDesk.models.filter((id) => !set07.has(id));
  const common = from07.models.filter((id) => setDesk.has(id));
  const diff: ModelsDiffSummary = {
    onlyIn07,
    onlyInDesk,
    common,
    counts: {
      from07: from07.models.length,
      fromDesk: fromDesk.models.length,
      onlyIn07: onlyIn07.length,
      onlyInDesk: onlyInDesk.length,
      common: common.length,
    },
  };
  return {
    from07,
    fromDesk,
    diff,
    error: from07.ok ? undefined : from07.error ?? "models_probe_failed",
  };
}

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
  let models: Yanzhiti07ModelsVisibility | null = null;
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
    if (status.port !== null) {
      try {
        models = await collectModelsVisibility(status.port, 10_000);
      } catch (err) {
        models = {
          from07: {
            ok: false,
            endpoint: "/api/local-models/models",
            models: [],
            error: err instanceof Error ? err.message : String(err),
          },
          fromDesk: { ok: false, localOnly: true, gatewayRunning: false, models: [] },
          diff: {
            onlyIn07: [],
            onlyInDesk: [],
            common: [],
            counts: { from07: 0, fromDesk: 0, onlyIn07: 0, onlyInDesk: 0, common: 0 },
          },
          error: err instanceof Error ? err.message : String(err),
        };
      }
    }
  } else if (status.reason) {
    error = status.reason;
  }
  return { status, config, health, rsi, models, error };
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
