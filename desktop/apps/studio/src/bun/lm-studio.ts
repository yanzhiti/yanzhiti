/**
 * LM Studio 一键接入。
 *
 * 两件事，都收口在这里，前端只管调 RPC：
 *   1. 连接「正在运行的服务」：LM Studio 的本地推理服务器（OpenAI 兼容 /v1），
 *      默认 127.0.0.1:1234。探测候选地址 → 拉到 /v1/models 清单 → 幂等地
 *      建/更新一个固定 id 的云服务商行 → 激活它（切到 remote 模式并自动选模型）。
 *      全程本机端点、免密钥，走的就是 cloud-providers 那套「厂商 → 模型」体系，
 *      连上之后对话 / 翻译 / 网关读的还是原来的 VLLM_* / CLOUD_PROVIDER 槽位。
 *   2. 「导入模型文件」的状态查询：LM Studio 下载在 ~/.lmstudio/models 的权重
 *      本来就进了本地模型扫描范围（见 model-scan.getScanDirs），这里只把「发现
 *      了几条、分别是什么」读出来给界面展示，导入动作复用 addModelDir / 启动流程。
 *
 * 为什么单独建文件而不是塞进 rpc/index.ts：探测候选、幂等 upsert、激活顺序这些
 * 都可以独立单测（mock fetch + 临时数据库），不用起整个 RPC。
 */

import { eq } from "drizzle-orm";

import { deviceDb as db } from "./db";
import { deviceCloudProviders } from "./db/device-schema";
import { getSetting, updateSettings } from "./db/settings";
import { logEvent } from "./app-log";
import {
  fetchRemoteModels,
  getCloudProviderInfo,
  activateCloudProvider,
} from "./cloud-providers";
import { classifyModelName, type ModelCategory } from "../shared/modelscope";
import { isLocalBaseUrl, type CloudModelEntry, type CloudProviderInfo } from "../shared/cloud-providers";
import { existsSync, readdirSync } from "fs";
import path from "path";
import { getLmStudioDir } from "./model-scan";

/** 一键连接创建的服务商固定 id：重复点连接是更新同一行，不会堆出多个厂商。 */
export const LM_STUDIO_PROVIDER_ID = "lm-studio-local";
/** 展示名与厂商标记（写库用，展示文案走 i18n）。 */
export const LM_STUDIO_PROVIDER_NAME = "LM Studio";
export const LM_STUDIO_VENDOR = "本地服务";

/**
 * 候选地址。LM Studio「开发者」页启动的本地服务器默认 1234；
 * 也常被改成 1235 / 8080，列全一点，探测很轻（GET /v1/models，超时 1.5s）。
 * 去重且 127.0.0.1 / localhost 都试——少数环境只解析其中一个。
 */
export const LM_STUDIO_CANDIDATE_BASES: readonly string[] = [
  "http://127.0.0.1:1234/v1",
  "http://localhost:1234/v1",
  "http://127.0.0.1:1235/v1",
  "http://localhost:1235/v1",
  "http://127.0.0.1:8080/v1",
];

const DEFAULT_TIMEOUT_MS = 1500;

export type LmStudioProbeResult = {
  ok: boolean;
  baseUrl?: string;
  models?: string[];
  error?: string;
  /** 实际探测过的候选地址（界面上「没找到」时给用户看该去哪开服务）。 */
  tried?: string[];
};

/**
 * 探测 LM Studio 服务：候选地址逐个试 /v1/models，返回第一个拿到清单的。
 * 传入 baseUrl 时只探这一个（用户在界面上手动填了地址）。
 */
export async function probeLmStudio(input: {
  baseUrl?: string;
  timeoutMs?: number;
} = {}): Promise<LmStudioProbeResult> {
  const timeoutMs = input.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const custom = (input.baseUrl ?? "").trim();
  const bases = custom
    ? [custom]
    : LM_STUDIO_CANDIDATE_BASES.slice();
  const tried: string[] = [];

  for (const base of bases) {
    tried.push(base);
    // 本机端点不该挂代理；fetchRemoteModels 内部会走全局 fetch，loopback 由 proxy.ts
    // 直接放行，这里无需特殊处理。
    const r = await fetchRemoteModels({ baseUrl: base, timeoutMs });
    if (r.ok) {
      const models = [...new Set(r.models.map((m) => m.trim()).filter(Boolean))].sort();
      return { ok: true, baseUrl: base, models, tried };
    }
  }
  return {
    ok: false,
    error: custom
      ? `未能从 ${custom} 读取模型清单（/v1/models），请确认 LM Studio 已开启本地服务器且地址正确。`
      : "未发现本机 LM Studio 服务。请在 LM Studio 的「开发者 / Developer」页点「启动服务器 / Start Server」，然后重试。",
    tried,
  };
}

/** 把 /v1/models 的模型 id 变成 cloud provider 条目，按名字打上用途分类。 */
function toModelEntries(ids: readonly string[]): CloudModelEntry[] {
  return ids.map((id) => {
    const category: ModelCategory = classifyModelName(id);
    // LM Studio 里典型的对话模型 classifyModelName 多半认得出；认不出的（other）
    // 也保留 —— 自建/本地模型名字五花八门，漏掉比多列一条更糟。
    return { id, types: [category === "other" ? "chat" : category] };
  });
}

export type LmStudioConnectResult = {
  ok: boolean;
  providerId?: string;
  baseUrl?: string;
  models?: string[];
  error?: string;
};

/**
 * 一键连接：探测 → 幂等建/更新服务商 → 激活。
 *
 * 幂等用固定 id 实现：不管点几次、地址变没变，都是同一行，模型和地址就地更新。
 * 激活放在最后（activateCloudProvider 会切 remote + 选第一个对话模型），这样
 * 探测失败时不会把用户从原来的模型上踢走。
 */
export async function connectLmStudio(input: {
  baseUrl?: string;
  timeoutMs?: number;
} = {}): Promise<LmStudioConnectResult> {
  const probe = await probeLmStudio(input);
  if (!probe.ok || !probe.baseUrl || !probe.models) {
    return { ok: false, error: probe.error ?? "探测 LM Studio 服务失败" };
  }
  if (probe.models.length === 0) {
    return {
      ok: false,
      baseUrl: probe.baseUrl,
      error: "LM Studio 服务已连通，但还没有加载任何模型。请先在 LM Studio 里加载一个模型再重试。",
    };
  }

  const now = Date.now();
  const models = JSON.stringify(toModelEntries(probe.models));
  const existing = getCloudProviderInfo(LM_STUDIO_PROVIDER_ID);
  if (existing) {
    db.update(deviceCloudProviders)
      .set({ baseUrl: probe.baseUrl, models, apiKey: "", enabled: 1, updatedAt: now })
      .where(eq(deviceCloudProviders.id, LM_STUDIO_PROVIDER_ID))
      .run();
  } else {
    db.insert(deviceCloudProviders)
      .values({
        id: LM_STUDIO_PROVIDER_ID,
        name: LM_STUDIO_PROVIDER_NAME,
        vendor: LM_STUDIO_VENDOR,
        baseUrl: probe.baseUrl,
        apiKey: "",
        models,
        enabled: 1,
        createdAt: now,
        updatedAt: now,
      })
      .run();
  }

  const activated = activateCloudProvider(LM_STUDIO_PROVIDER_ID);
  if (!activated.ok) {
    return { ok: false, error: activated.error ?? "激活 LM Studio 服务商失败" };
  }

  // 云端上下文窗口：本地 LM Studio 的窗口由它自己决定，写一个宽松默认，
  // 超窗时 context 治理会从报错自动校正（见 cloud-provider-panel 的 REMOTE_CTX_SIZE 流程）。
  if (!getSetting("REMOTE_CTX_SIZE").trim()) {
    updateSettings({ REMOTE_CTX_SIZE: "32768" });
  }

  logEvent({
    source: "app",
    event: "lm-studio.connected",
    message: `一键连接 LM Studio：${probe.baseUrl}，识别 ${probe.models.length} 个模型`,
    detail: { baseUrl: probe.baseUrl, models: probe.models.length },
  });

  return {
    ok: true,
    providerId: LM_STUDIO_PROVIDER_ID,
    baseUrl: probe.baseUrl,
    models: probe.models,
  };
}

/** 断开：停用并取消激活 LM Studio 服务商，回到本地推理（没连过也当成功）。 */
export function disconnectLmStudio(): { ok: boolean; error?: string } {
  const info = getCloudProviderInfo(LM_STUDIO_PROVIDER_ID);
  if (!info) return { ok: true };
  try {
    if (getSetting("CLOUD_PROVIDER") === LM_STUDIO_PROVIDER_ID) {
      updateSettings({ SERVER_MODE: "local", CLOUD_PROVIDER: "" });
    }
    db.update(deviceCloudProviders)
      .set({ enabled: 0, updatedAt: Date.now() })
      .where(eq(deviceCloudProviders.id, LM_STUDIO_PROVIDER_ID))
      .run();
    logEvent({ source: "app", event: "lm-studio.disconnected", message: "断开 LM Studio 连接" });
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 列出 LM Studio 默认目录里的模型文件（只列一层仓库名 + 权重文件名，不做深度扫描）。
 * 真正的导入/启动走本地模型页既有流程；这里只给「一键连接」卡片一个轻量的发现预览。
 */
export function listLmStudioFiles(): {
  ok: boolean;
  dir: string;
  exists: boolean;
  files: string[];
  error?: string;
} {
  const dir = getLmStudioDir();
  if (!existsSync(dir)) return { ok: true, dir, exists: false, files: [] };
  const files: string[] = [];
  try {
    const walk = (current: string, depth: number) => {
      if (depth > 4 || files.length > 500) return;
      for (const entry of readdirSync(current, { withFileTypes: true })) {
        if (entry.name.startsWith(".")) continue;
        const full = path.join(current, entry.name);
        if (entry.isDirectory()) walk(full, depth + 1);
        else if (/\.(gguf|ggml)$/i.test(entry.name)) files.push(full);
      }
    };
    walk(dir, 0);
    return { ok: true, dir, exists: true, files: files.sort() };
  } catch (e) {
    return { ok: false, dir, exists: true, files, error: e instanceof Error ? e.message : String(e) };
  }
}

export type LmStudioStatus = {
  connected: boolean;
  providerId?: string;
  baseUrl?: string;
  models?: CloudModelEntry[];
  active?: boolean;
};

/** 当前连接状态：给前端卡片回显「已连 / 未连 + 地址 + 模型」。 */
export function getLmStudioStatus(): LmStudioStatus {
  const info: CloudProviderInfo | null = getCloudProviderInfo(LM_STUDIO_PROVIDER_ID);
  if (!info) return { connected: false };
  const active = getSetting("CLOUD_PROVIDER") === LM_STUDIO_PROVIDER_ID;
  return {
    connected: info.enabled && (info.baseUrl ? isLocalBaseUrl(info.baseUrl) : false),
    providerId: info.id,
    baseUrl: info.baseUrl,
    models: info.models,
    active,
  };
}
