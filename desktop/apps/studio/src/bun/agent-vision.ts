/**
 * 视觉子模块：给「纯文本主脑」用的一条看图通路。
 *
 * 为什么单独有这一层：`view_image` 只能把图片塞回主模型，主模型不收图片时
 * （纯文本本地模型 / 未启用的视觉模型）整条视觉能力就被关掉了。这里把「看图」
 * 做成一次独立的一次性 VLM 调用 —— 主脑拿到的是结构化 JSON，而不是图片内容块，
 * 因此模型是否多模态不再决定 Agent 能不能看图。
 *
 * 端点优先级（设置 → 默认模型 → 视觉子模块）：
 *   1. 用户显式配置的 `VISION_PROVIDER_ID` + `VISION_MODEL`（云端服务商）；
 *   2. `VISION_SERVER_PORT` > 0 时，端口上的独立本地视觉服务（显式配置优先于隐式探测）；
 *   3. 本地推理服务器 + 目录里配了可用 mmproj 的模型（llama.cpp 视觉前端）；
 *   4. 已启用云服务商里名字看得出是视觉模型的条目。
 * 都没有时 `resolveVisionEndpoint()` 返回 null，工具整组不注册（不给主脑
 * 一个必然失败的入口）。
 */

import { statSync } from "fs";
import path from "path";

import { generateText } from "ai";
import sharp, { type Sharp } from "sharp";

import type { CloudModelEntry } from "../shared/cloud-providers";
import { getActiveServerPort, getSetting } from "./db/settings";
import * as CloudProviders from "./cloud-providers";
import { localModelHasMmproj, VISION_MODEL_HINTS } from "./chat-model";
import { getLocalModelName, getModel, type ModelEndpoint } from "./vllm/model";
import { imageToBase64, scaleToMaxDim } from "./vllm/utils";
import { localUsageProvider, recordUsageEvent } from "./usage";
import { recordUsage } from "./stats";
import { logEvent } from "./app-log";

/** vision_describe / vision_zoom 接受的图片类型（与 view_image 保持一致）。 */
export const VISION_IMAGE_TYPES: Record<string, string> = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".bmp": "image/bmp",
};

/** 单张原图上限：base64 会再膨胀 1/3，再大先压缩再送视觉模块。 */
export const VISION_MAX_IMAGE_BYTES = 10 * 1024 * 1024;

/** 送 VLM 前缩放到的长边上限（与主流视觉模型的有效分辨率对齐）。 */
const VISION_MAX_DIM = 1568;

export type VisionSource = "configured" | "local" | "cloud";

export type VisionEndpoint = {
  source: VisionSource;
  /** 展示 / 记账用的名字，如「OpenAI/gpt-4o」。 */
  label: string;
  model: string;
  endpoint: ModelEndpoint;
};

/**
 * 解析当前可用的视觉端点。返回 null = 没有任何可用后端，调用方不应注册视觉工具。
 *
 * 注意顺序：先看用户显式配置 —— 配了却解析不出来（服务商被删 / Key 过期）时
 * 继续往下走，而不是直接失败：本地有视觉模型仍然能用。
 */
export function resolveVisionEndpoint(): VisionEndpoint | null {
  const configured = resolveConfiguredEndpoint();
  if (configured) return configured;

  // 显式指定了视觉服务端口就走它 —— 这是「配置」的一部分，优先于隐式的 mmproj 探测。
  const dedicated = resolveDedicatedLocalEndpoint();
  if (dedicated) return dedicated;

  const local = resolveLocalEndpoint();
  if (local) return local;

  return resolveCloudFallbackEndpoint();
}

/**
 * 独立本地视觉服务：`VISION_SERVER_PORT` > 0 时启用，不受 SERVER_MODE 影响
 * （主脑可以在云端，视觉服务仍跑在本机）。模型名取 `VISION_MODEL`，没填就发 "vision"，
 * 本地 OpenAI 兼容服务一般忽略该字段。
 *
 * 这里不做端口存活探测：resolveVisionEndpoint 是同步的、每次构建工具列表都会调，
 * 一次 TCP 探测不值得；端口配错时失败信息会明确指向这个设置。
 */
function resolveDedicatedLocalEndpoint(): VisionEndpoint | null {
  const port = Number((getSetting("VISION_SERVER_PORT") || "").trim() || "0");
  if (!Number.isInteger(port) || port <= 0 || port > 65535) return null;

  const model = (getSetting("VISION_MODEL") || "").trim() || "vision";
  return {
    source: "local",
    label: `127.0.0.1:${port}/${model}`,
    model,
    endpoint: {
      base: `http://127.0.0.1:${port}/v1`,
      model,
      usage: { provider: localUsageProvider(), upstream: "local" },
    },
  };
}

/** 视觉工具是否应该出现在本次 Agent 的工具列表里。 */
export function visionToolsAvailable(): boolean {
  return resolveVisionEndpoint() !== null;
}

function resolveConfiguredEndpoint(): VisionEndpoint | null {
  const providerId = (getSetting("VISION_PROVIDER_ID") || "").trim();
  if (!providerId) return null;
  const provider = CloudProviders.peekCloudProvider(providerId);
  if (!provider || !provider.baseUrl.trim()) return null;

  const configuredModel = (getSetting("VISION_MODEL") || "").trim();
  const model = configuredModel || pickVisionModel(provider.models)?.id || "";
  if (!model) return null;

  return {
    source: "configured",
    label: `${provider.name}/${model}`,
    model,
    endpoint: {
      base: provider.baseUrl,
      apiKey: provider.apiKey,
      model,
      usage: { provider: provider.name, upstream: "cloud" },
    },
  };
}

function resolveLocalEndpoint(): VisionEndpoint | null {
  // 只有全局处于本地模式时，getModel 才会把请求发到本地推理服务器；
  // 云端模式下即使目录里躺着一个带 mmproj 的模型，也没有进程在服务它。
  if (getSetting("SERVER_MODE") !== "local") return null;
  if (!localModelHasMmproj()) return null;

  const model = getLocalModelName();
  if (!model) return null;

  return {
    source: "local",
    label: model,
    model,
    endpoint: {
      base: `http://localhost:${getActiveServerPort()}/v1`,
      model,
      usage: { provider: localUsageProvider(), upstream: "local" },
    },
  };
}

function resolveCloudFallbackEndpoint(): VisionEndpoint | null {
  for (const provider of CloudProviders.peekEnabledCloudProviders()) {
    if (!provider.baseUrl.trim()) continue;
    const entry = pickVisionModel(provider.models);
    if (!entry) continue;
    return {
      source: "cloud",
      label: `${provider.name}/${entry.id}`,
      model: entry.id,
      endpoint: {
        base: provider.baseUrl,
        apiKey: provider.apiKey,
        model: entry.id,
        usage: { provider: provider.name, upstream: "cloud" },
      },
    };
  }
  return null;
}

/** 从服务商的模型列表里挑一个名字看得出是视觉模型的条目。 */
function pickVisionModel(models: CloudModelEntry[]): { id: string } | null {
  for (const entry of models) {
    const id = (entry.id || "").trim();
    if (id && VISION_MODEL_HINTS.test(id)) return { id };
  }
  return null;
}

// ---------------------------------------------------------------------------
// 结构化结果
// ---------------------------------------------------------------------------

export type VisionBbox = [number, number, number, number];

export type VisionDescription = {
  summary: string;
  text: { lines: string[]; lang: string; conf: number };
  objects: { label: string; bbox: VisionBbox; conf: number }[];
  regions: { id: string; bbox: VisionBbox; desc: string }[];
  /** 模型自己标为不确定 / 置信度低于 0.5 的内容，主脑不应把它们当事实。 */
  uncertain: string[];
};

export type VisionDescribeOptions = {
  question?: string;
  detail?: "brief" | "normal" | "detailed";
};

export type VisionCallResult = {
  text: string;
  usage?: { inputTokens?: number; outputTokens?: number };
};

/**
 * 真正发一次 VLM 请求。抽成参数是为了单测能换掉它 —— 测试里不联网、不起服务，
 * 只验证提示词之外的解析 / 归一化 / 裁剪逻辑。
 */
export type VisionCaller = (
  image: Buffer,
  prompt: string,
  endpoint: VisionEndpoint,
  signal?: AbortSignal,
) => Promise<VisionCallResult>;

export type DescribeOutcome =
  | { ok: true; description: VisionDescription; endpoint: VisionEndpoint }
  | { ok: false; raw: string; endpoint: VisionEndpoint };

/** 看图并返回结构化结论。图片路径必须是调用方已解析、已授权的绝对路径。 */
export async function describeImage(
  absPath: string,
  opts: VisionDescribeOptions = {},
  signal?: AbortSignal,
  caller: VisionCaller = callVisionModel,
): Promise<DescribeOutcome> {
  const endpoint = resolveVisionEndpoint();
  if (!endpoint)
    throw new Error("没有可用的视觉模型：请在设置里配置视觉子模块，或启动一个支持图片的本地模型。");

  const buffer = await readImageBuffer(absPath);
  const prompt = buildPrompt(opts, "describe");
  const result = await caller(buffer, prompt, endpoint, signal);
  return finish(result.text, endpoint);
}

/** 裁剪原图的一块区域并放大后二次送 VLM —— 小字 / 细节靠这一手。 */
export async function zoomImage(
  absPath: string,
  bbox: VisionBbox,
  opts: VisionDescribeOptions = {},
  signal?: AbortSignal,
  caller: VisionCaller = callVisionModel,
): Promise<DescribeOutcome> {
  const endpoint = resolveVisionEndpoint();
  if (!endpoint)
    throw new Error("没有可用的视觉模型：请在设置里配置视觉子模块，或启动一个支持图片的本地模型。");

  const buffer = await readImageBuffer(absPath);
  const cropped = await cropRegion(buffer, bbox);
  const prompt = buildPrompt(opts, "zoom");
  const result = await caller(cropped, prompt, endpoint, signal);
  return finish(result.text, endpoint);
}

/** 读图 + 大小检查，与 view_image 同一套限制。 */
async function readImageBuffer(absPath: string): Promise<Buffer> {
  const ext = path.extname(absPath).toLowerCase();
  if (!VISION_IMAGE_TYPES[ext]) {
    throw new Error(
      `不支持的图片类型：${ext || "（无扩展名）"}。支持：${Object.keys(VISION_IMAGE_TYPES).join(", ")}`,
    );
  }
  const size = statSync(absPath).size;
  if (size > VISION_MAX_IMAGE_BYTES) {
    throw new Error(
      `图片太大（${Math.round(size / 1024 / 1024)}MB，上限 ` +
        `${VISION_MAX_IMAGE_BYTES / 1024 / 1024}MB）。先压缩或缩放到长边 ${VISION_MAX_DIM} 再试。`,
    );
  }
  return Buffer.from(await Bun.file(absPath).arrayBuffer());
}

/** 按归一化 bbox 裁剪；裁完太小的区域放大到长边 >= 512，让 VLM 看得清。 */
async function cropRegion(buffer: Buffer, bbox: VisionBbox): Promise<Buffer> {
  const img = sharp(buffer, { failOn: "none" }).rotate();
  const { width = 0, height = 0 } = await img.metadata();
  if (width <= 0 || height <= 0) throw new Error("无法读取图片尺寸");

  const [x1, y1, x2, y2] = bbox;
  const left = Math.max(0, Math.min(width - 1, Math.floor(x1 * width)));
  const top = Math.max(0, Math.min(height - 1, Math.floor(y1 * height)));
  const cropW = Math.max(1, Math.min(width - left, Math.round((x2 - x1) * width)));
  const cropH = Math.max(1, Math.min(height - top, Math.round((y2 - y1) * height)));

  let region: Sharp = img.extract({ left, top, width: cropW, height: cropH });
  const longest = Math.max(cropW, cropH);
  if (longest < 512) {
    region = region.resize({
      width: cropW >= cropH ? 512 : undefined,
      height: cropH > cropW ? 512 : undefined,
      kernel: sharp.kernel.lanczos3,
    });
  }
  region = await scaleToMaxDim(region, VISION_MAX_DIM);
  return region.png().toBuffer();
}

/** 默认调用器：OpenAI 兼容的图片 + 文本消息，并照 OCR 的口径记账。 */
async function callVisionModel(
  image: Buffer,
  prompt: string,
  endpoint: VisionEndpoint,
  signal?: AbortSignal,
): Promise<VisionCallResult> {
  const img = sharp(image, { failOn: "none" }).rotate();
  const scaled = await scaleToMaxDim(img, VISION_MAX_DIM);
  const b64 = await imageToBase64(scaled);

  const result = await generateText({
    model: getModel(endpoint.endpoint),
    messages: [
      {
        role: "user",
        content: [
          { type: "image", image: b64 },
          { type: "text", text: prompt },
        ],
      },
    ],
    maxOutputTokens: 1200,
    temperature: 0.1,
    abortSignal: signal ?? AbortSignal.timeout(120_000),
  });

  const inputTokens = result.usage?.inputTokens ?? 0;
  const outputTokens = result.usage?.outputTokens ?? 0;
  recordUsage(endpoint.label, inputTokens, outputTokens);
  recordUsageEvent({
    channel: "vision",
    upstream: endpoint.endpoint.usage?.upstream ?? "cloud",
    provider: endpoint.endpoint.usage?.provider ?? "API",
    model: endpoint.model,
    inputTokens,
    outputTokens,
  });

  return { text: result.text ?? "", usage: { inputTokens, outputTokens } };
}

function buildPrompt(opts: VisionDescribeOptions, mode: "describe" | "zoom"): string {
  const detail = opts.detail ?? "normal";
  const detailRule =
    detail === "brief"
      ? "Keep summary short; leave objects/regions empty unless something is unmistakable."
      : detail === "detailed"
        ? "Include every readable text line, all notable objects, and up to 8 regions."
        : "Fill summary, every readable text line, and the main objects.";

  const framing =
    mode === "zoom"
      ? "This image is a cropped and enlarged region of a larger image. Analyze only this crop; bbox is relative to the crop."
      : "Analyze the whole image.";

  return [
    "You are the vision sub-module of a text-only agent.",
    framing,
    "Return ONE JSON object and nothing else — no markdown fences, no prose.",
    'Schema: {"summary":string,"text":{"lines":string[],"lang":string,"conf":number},' +
      '"objects":[{"label":string,"bbox":[number,number,number,number],"conf":number}],' +
      '"regions":[{"id":string,"bbox":[number,number,number,number],"desc":string}],' +
      '"uncertain":string[]}',
    "Rules:",
    "- bbox is normalized to 0..1 as [x1,y1,x2,y2], origin at the top-left.",
    "- Put anything you are not sure about (conf < 0.5) into uncertain instead of asserting it.",
    `- Detail level: ${detailRule}`,
    `Question: ${opts.question?.trim() || "概括这张图片里与用户任务相关的内容。"}`,
  ].join("\n");
}

function finish(raw: string, endpoint: VisionEndpoint): DescribeOutcome {
  const parsed = parseVisionDescription(raw);
  if (!parsed) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.vision.non_json",
      message: "视觉子模块返回的不是 JSON，原样回给主脑",
      detail: { endpoint: endpoint.label, sample: raw.slice(0, 300) },
    });
    return { ok: false, raw, endpoint };
  }
  return { ok: true, description: parsed, endpoint };
}

/**
 * 解析并归一化模型输出：去掉 ```json 围栏、取第一个 {...}、裁剪 bbox 到 0..1、
 * 把低置信条目标进 uncertain。
 */
export function parseVisionDescription(raw: string): VisionDescription | null {
  const text = raw
    .trim()
    .replace(/^```(?:json)?\s*/i, "")
    .replace(/\s*```$/, "");
  const start = text.indexOf("{");
  const end = text.lastIndexOf("}");
  if (start < 0 || end <= start) return null;

  let obj: unknown;
  try {
    obj = JSON.parse(text.slice(start, end + 1));
  } catch {
    return null;
  }
  if (!obj || typeof obj !== "object") return null;
  return normalizeDescription(obj as Record<string, unknown>);
}

function normalizeDescription(raw: Record<string, unknown>): VisionDescription {
  const uncertain = stringList(raw.uncertain);

  const textObj = (raw.text && typeof raw.text === "object" ? raw.text : {}) as Record<
    string,
    unknown
  >;
  const lines = stringList(textObj.lines);
  const lang = typeof textObj.lang === "string" ? textObj.lang : "";
  const textConf = confidence(textObj.conf);

  const objects: VisionDescription["objects"] = [];
  for (const item of arrayOfRecords(raw.objects)) {
    const label = typeof item.label === "string" ? item.label : "";
    const bbox = normalizeBbox(item.bbox);
    if (!label || !bbox) continue;
    const conf = confidence(item.conf);
    objects.push({ label, bbox, conf });
    if (conf < 0.5) uncertain.push(`低置信对象：${label}`);
  }

  const regions: VisionDescription["regions"] = [];
  for (const item of arrayOfRecords(raw.regions)) {
    const bbox = normalizeBbox(item.bbox);
    if (!bbox) continue;
    const desc = typeof item.desc === "string" ? item.desc : "";
    const id = typeof item.id === "string" && item.id ? item.id : `r${regions.length + 1}`;
    regions.push({ id, bbox, desc });
  }

  return {
    summary: typeof raw.summary === "string" ? raw.summary : "",
    text: { lines, lang, conf: textConf },
    objects,
    regions,
    uncertain,
  };
}

function normalizeBbox(value: unknown): VisionBbox | null {
  if (!Array.isArray(value) || value.length !== 4) return null;
  const nums = value.map((n) => Number(n));
  if (nums.some((n) => !Number.isFinite(n))) return null;
  let [x1, y1, x2, y2] = nums.map(clamp01) as VisionBbox;
  if (x2 < x1) [x1, x2] = [x2, x1];
  if (y2 < y1) [y1, y2] = [y2, y1];
  return [x1, y1, x2, y2];
}

function clamp01(n: number): number {
  return Math.min(1, Math.max(0, n));
}

/** 缺省置信度按 1 处理：模型没写置信度不等于它不确定，过度告警会让 uncertain 失去意义。 */
function confidence(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) ? clamp01(n) : 1;
}

function arrayOfRecords(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) return [];
  return value.filter((v): v is Record<string, unknown> => !!v && typeof v === "object");
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((v) => (typeof v === "string" ? v : typeof v === "number" ? String(v) : ""))
    .filter((v) => v.trim().length > 0);
}
