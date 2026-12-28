/**
 * 模型云服务商：共享预设目录与数据类型（bun 服务与 mainview UI 共用）。
 *
 * 预设只提供元信息（名称 / 厂商 / Base URL / 常见模型 / 品牌色）；
 * 用户添加的服务商落在 `cloud_providers` 表里，预设 id 即表主键。
 *
 * 每个模型条目带「用途分类」（生图 / TTS / ASR / 视频 / 对话…）：各功能页
 * （生图 / 语音 / OCR…）只列自己那一类的模型，用户不必再在页面里重填地址与密钥。
 */

import { classifyModelName, type ModelCategory } from "./modelscope";

/** 云模型的用途分类（与本地模型的 ModelCategory 同一套）。 */
export type CloudModelType = ModelCategory;

/**
 * 云服务商的模型条目：id 必填，name/group/remark 可选（兼容旧版纯 id 列表）。
 * `types` 是用户确认过的用途清单（**可多选**：一个多面手模型可以同时出现在
 * 生图和对话选择器里）；`type` 是旧版单用途字段，只为读旧数据保留 —— 解析与
 * 判定时并入 types，新写入一律用 types。两者都没写就按 id 自动识别。
 */
export type CloudModelEntry = {
  id: string;
  name?: string;
  group?: string;
  remark?: string;
  /** 旧版单用途（只读兼容）：modelTypesOf 会把它并入结果；新代码不要写这个字段。 */
  type?: CloudModelType;
  /** 用途清单，可多选；空 / 缺省 = 按 id 自动识别。 */
  types?: CloudModelType[];
  /** 诚实的能力边界标注（用户显式写的提示，如「不支持参考图」「仅文字」）。 */
  capabilities?: string[];
};

/**
 * 生视频接口协议：视频 API 没有统一标准，各家路径与请求体都不一样，
 * 由服务商这一层记下「这家的视频接口长什么样」。
 * `""` = 只配了对话 / 生图等能力，生视频不可用。
 */
export type CloudVideoApi = "" | "minimax" | "seedance";

/**
 * 积分统计通道：记录"这个服务商的额度消耗从哪拉"。
 * `newapi` = New API / one-api 系聚合站，用**系统访问令牌**调管理接口
 * （/api/user/self、/api/log/self、/api/data/self）拉真实扣费；
 * `""` = 不统计（大多数原厂没有这套后台接口，token 计数走「使用统计」页）。
 */
export type CloudQuotaApi = "" | "newapi";

/** 服务商预设元信息。 */
export type CloudPreset = {
  id: string;
  /** 产品名 / 品牌名 */
  name: string;
  /** 服务商所属厂商/公司（展示用） */
  vendor: string;
  /** OpenAI 兼容接口 Base URL，已含 /v1 等路径前缀 */
  baseUrl: string;
  /** 该服务商常见对话模型 ID（预填模型列表用） */
  models: string[];
  /** 简短备注（免费额度 / 需要额外操作等） */
  note?: string;
  /** 品牌主色（#rrggbb），列表徽章底色。 */
  color: string;
  /** 生视频接口协议（只有提供生视频能力的厂商才有）。 */
  videoApi?: CloudVideoApi;
};

/** MiniMax 生视频模型（video-gen 与预设共用，避免两处写死两份）。 */
export const MINIMAX_VIDEO_MODELS = ["MiniMax-H3", "MiniMax-H3-Max"];

/** 火山方舟 Seedance 生视频模型。 */
export const SEEDANCE_VIDEO_MODELS = [
  "doubao-seedance-1-0-lite-t2v-250428",
  "doubao-seedance-1-0-lite-i2v-250428",
  "doubao-seedance-1-0-pro-t2v-250528",
  "doubao-seedance-1-0-pro-i2v-250528",
];

/**
 * 云服务商预设：国内主流原厂 + 国外三大原厂（OpenAI / Anthropic / Google）
 * + 聚合商。含聚合商：中转/聚合也是合法的云服务来源。
 */
export const CLOUD_PRESETS: readonly CloudPreset[] = [
  {
    id: "deepseek",
    name: "DeepSeek",
    vendor: "深度求索",
    baseUrl: "https://api.deepseek.com/v1",
    models: ["deepseek-chat", "deepseek-reasoner"],
    note: "deepseek-chat 指向最新版，官方 API 性价比高",
    color: "#2563eb",
  },
  {
    id: "mistral",
    name: "Mistral AI",
    vendor: "Mistral AI",
    baseUrl: "https://api.mistral.ai/v1",
    models: ["mistral-large-latest", "mistral-small-latest", "codestral-latest"],
    note: "OpenAI-compatible endpoint; configure the provider API key in settings",
    color: "#f97316",
  },
  {
    id: "ollama-local",
    name: "Ollama (本地)",
    vendor: "Ollama",
    baseUrl: "http://127.0.0.1:11434/v1",
    models: [],
    note: "本机 OpenAI 兼容端点，无需 API Key；可通过「发现本地 Ollama」自动创建并激活",
    color: "#4b5563",
  },
  {
    id: "qwen-dashscope",
    name: "通义千问 (Qwen)",
    vendor: "阿里云百炼",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    models: ["qwen-max", "qwen-plus", "qwen-turbo", "qwen-long", "qwen-flash"],
    note: "阿里云百炼，qwen-plus/turbo 有免费额度",
    color: "#f59e0b",
  },
  {
    id: "zhipu",
    name: "智谱 GLM",
    vendor: "智谱 AI",
    baseUrl: "https://open.bigmodel.cn/api/paas/v4",
    models: ["glm-4.5", "glm-4-plus", "glm-4-flash", "glm-4-air"],
    note: "注册送 tokens，GLM-4-Flash 免费",
    color: "#0ea5e9",
  },
  {
    id: "moonshot",
    name: "Kimi",
    vendor: "月之暗面",
    baseUrl: "https://api.moonshot.cn/v1",
    models: ["kimi-latest", "moonshot-v1-128k", "moonshot-v1-32k", "moonshot-v1-8k"],
    color: "#111827",
  },
  {
    id: "doubao",
    name: "豆包 (Doubao)",
    vendor: "字节跳动火山引擎",
    baseUrl: "https://ark.cn-beijing.volces.com/api/v3",
    models: [
      "doubao-seed-1-6-250618",
      "doubao-1-5-pro-32k-250115",
      "doubao-1-5-lite-32k-250115",
      ...SEEDANCE_VIDEO_MODELS,
    ],
    note: "火山方舟：对话需创建接入点填 Endpoint ID 后缀；生视频（Seedance）直接用模型 ID",
    color: "#14b8a6",
    videoApi: "seedance",
  },
  {
    id: "baidu",
    name: "文心一言",
    vendor: "百度千帆",
    baseUrl: "https://qianfan.baidubce.com/v2",
    models: ["ernie-4.5-turbo-128k", "ernie-4.5-8k", "ernie-3.5-8k", "ernie-speed-8k"],
    color: "#2932e1",
  },
  {
    id: "hunyuan",
    name: "腾讯混元",
    vendor: "腾讯云",
    baseUrl: "https://api.hunyuan.cloud.tencent.com/v1",
    models: ["hunyuan-turbos-latest", "hunyuan-turbo-latest", "hunyuan-pro", "hunyuan-lite"],
    color: "#0052d9",
  },
  {
    id: "minimax",
    name: "MiniMax",
    vendor: "MiniMax 稀宇科技",
    baseUrl: "https://api.minimax.chat/v1",
    models: ["MiniMax-M1", "MiniMax-Text-01", ...MINIMAX_VIDEO_MODELS],
    note: "对话走 OpenAI 兼容接口；生视频用 MiniMax 自己的 /v2/video_generation",
    color: "#e11d48",
    videoApi: "minimax",
  },
  {
    id: "spark",
    name: "讯飞星火",
    vendor: "科大讯飞",
    baseUrl: "https://spark-api-open.xf-yun.com/v1",
    models: ["4.0Ultra", "generalv3.5", "generalv3", "lite"],
    note: "需开通开放平台并启用对应服务",
    color: "#8b5cf6",
  },
  {
    id: "sensenova",
    name: "商汤商量",
    vendor: "商汤科技 SenseNova",
    baseUrl: "https://api.sensenova.cn/compatible-mode/v1",
    models: ["SenseNova-V6-5", "SenseChat-5", "SenseChat-Turbo"],
    note: "日日新平台 OpenAI 兼容接口",
    color: "#be123c",
  },
  {
    id: "baichuan",
    name: "百川大模型",
    vendor: "百川智能",
    baseUrl: "https://api.baichuan-ai.com/v1",
    models: ["Baichuan4-Turbo", "Baichuan4-Air", "Baichuan4"],
    note: "搜索增强 + 超长上下文（192k）",
    color: "#7c3aed",
  },
  {
    id: "skywork",
    name: "天工 Skywork",
    vendor: "昆仑万维",
    baseUrl: "https://api.tiangong.cn/v1",
    models: ["Sky-Chat-3.0", "Skywork-13B"],
    note: "接口地址/模型以天工模型开放平台最新文档为准",
    color: "#0284c7",
  },
  {
    id: "lingyiwanwu",
    name: "零一万物",
    vendor: "01.AI",
    baseUrl: "https://api.lingyiwanwu.com/v1",
    models: ["yi-large", "yi-lightning"],
    color: "#10b981",
  },
  {
    id: "stepfun",
    name: "阶跃星辰",
    vendor: "StepFun",
    baseUrl: "https://api.stepfun.com/v1",
    models: ["step-1-8k", "step-1-flash"],
    color: "#a855f7",
  },
  {
    id: "openai",
    name: "OpenAI",
    vendor: "GPT 系列",
    baseUrl: "https://api.openai.com/v1",
    models: ["gpt-5", "gpt-5-mini"],
    note: "需海外网络环境与境外支付方式",
    color: "#10a37f",
  },
  {
    id: "anthropic",
    name: "Anthropic Claude",
    vendor: "Claude 系列",
    baseUrl: "https://api.anthropic.com/v1",
    models: ["claude-sonnet-4", "claude-opus-4", "claude-haiku-4"],
    note: "官方 OpenAI SDK 兼容层（chat completions 核心功能）；需海外网络环境",
    color: "#d97757",
  },
  {
    id: "gemini",
    name: "Google Gemini",
    vendor: "Google AI",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai",
    models: ["gemini-2.5-pro", "gemini-2.5-flash"],
    note: "官方 OpenAI 兼容端点；需海外网络环境",
    color: "#4285f4",
  },
  {
    id: "siliconflow",
    name: "硅基流动",
    vendor: "SiliconFlow",
    baseUrl: "https://api.siliconflow.cn/v1",
    models: ["deepseek-ai/DeepSeek-V3", "Qwen/Qwen3-235B-A22B-Instruct", "deepseek-ai/DeepSeek-R1"],
    note: "聚合多家开源模型，很多免费/低价",
    color: "#64748b",
  },
  {
    id: "openrouter",
    name: "OpenRouter",
    vendor: "第三方聚合",
    baseUrl: "https://openrouter.ai/api/v1",
    models: ["openai/gpt-5", "anthropic/claude-sonnet-4", "google/gemini-2.5-pro"],
    note: "汇聚主流模型，需充值/绑卡",
    color: "#0f172a",
  },
  {
    id: "kilo",
    name: "YANZHITI",
    vendor: "KILO AI",
    baseUrl: "https://api.kilo.ai/api/gateway",
    models: ["kilo-auto/free", "openrouter/free"],
    note: "内置免费模型，无需 API Key，开箱即用",
    color: "#22c55e",
  },
];

export function getPreset(id: string): CloudPreset | undefined {
  return CLOUD_PRESETS.find((p) => p.id === id);
}

/** RPC 返回的服务商行（cloud_providers 表的脱壳）。 */
export type CloudProviderInfo = {
  id: string;
  name: string;
  vendor: string;
  baseUrl: string;
  /**
   * 明文 API Key（主进程内使用，注入 HTTP 请求）。
   * **不回传 webview / CLI**：`listCloudProvidersForDisplay` 会把它清空，
   * webview 只拿 `maskedApiKey` + `hasApiKey` 做展示与判断。
   */
  apiKey: string;
  /** 掩码 Key（后 4 字符，前缀 ••••），安全回传 webview 做展示。 */
  maskedApiKey: string;
  /** 是否已配置 Key（Key 非空）。webview 用它替代 `apiKey.trim()` 判断。 */
  hasApiKey: boolean;
  models: CloudModelEntry[];
  /**
   * 已启用（设置页里「启动」过，密钥校验通过）。可以同时启用多个厂商；
   * 各功能页（生图 / 语音 / OCR…）只列已启用厂商的模型。
   */
  enabled: boolean;
  /** 生视频接口协议（""=不具备生视频能力）。 */
  videoApi: CloudVideoApi;
  /**
   * 积分统计通道（""=不统计）——设备库 `cloud_providers.quota_api` 的直读值。
   * 通道与站点管理员令牌（quotaToken）都是设备级配置，跨登录账号共享。
   */
  quotaApi?: CloudQuotaApi;
  /**
   * 站点管理员系统访问令牌：密文存设备库 `admin_token` 列，主进程读取时解密。
   * **不回传 webview / CLI**：`maskProviderForDisplay` 清空，回显只用下面的掩码。
   * 应用按登录账号 display_name 与站点 username 自动匹配，逐账号显示各自的分。
   */
  quotaToken?: string;
  /** 掩码令牌（后 4 字符），安全回传 webview 做展示。 */
  maskedQuotaToken?: string;
  /** 是否已配置积分令牌。 */
  hasQuotaToken?: boolean;
  createdAt: number;
  updatedAt: number;
  /** Key 最后一次被 `resolveCloudProvider` 成功解析的时间（0=从未使用）。 */
  lastUsedAt: number;
  /** Key 指纹（SHA256 前 8 hex），审计日志用，不可逆推原 Key。 */
  keyFingerprint: string;
  /** Key 过期时间（0=永不过期）；过期后 `resolveCloudProvider` 返回 null。 */
  expiresAt: number;
};

/** 是不是合法的模型用途分类（解析旧 JSON / RPC 入参时用）。 */
export function isCloudModelType(value: unknown): value is CloudModelType {
  return (
    value === "chat" ||
    value === "embedding" ||
    value === "rerank" ||
    value === "tts" ||
    value === "asr" ||
    value === "image" ||
    value === "video" ||
    value === "other"
  );
}

export function isCloudVideoApi(value: unknown): value is CloudVideoApi {
  return value === "" || value === "minimax" || value === "seedance";
}

export function isCloudQuotaApi(value: unknown): value is CloudQuotaApi {
  return value === "" || value === "newapi";
}

// ---------------------------------------------------------------------------
// 积分统计（New API 真实扣费）：RPC 返回形状
// ---------------------------------------------------------------------------

/** New API 的配额单位：1 美元 = 500,000 配额点数（官方口径，界面换算用）。 */
export const NEWAPI_QUOTA_PER_UNIT = 500_000;

/**
 * 配额点数的紧凑展示：点数量级很大（1 美元 = 50 万点），原样铺一长串没人读。
 * 1234567 → "1.235M"；12345 → "12.3k"；其余千分位原样。
 * M 档保留 3 位小数：自用站余额常是 ~1 亿点，2 位小数时几千点的日常消耗
 * 完全推不动数字，用户会误以为「积分没有扣」——3 位小数才有可见变化。
 */
export function formatQuotaPoints(n: number): string {
  if (!Number.isFinite(n)) return "0";
  const abs = Math.abs(n);
  if (abs >= 1_000_000) return `${(n / 1_000_000).toFixed(3)}M`;
  if (abs >= 10_000) return `${(n / 1000).toFixed(1)}k`;
  return Math.round(n).toLocaleString();
}

/** 一笔扣费明细（来自 /api/log/self，type=2 消费日志）。 */
export type QuotaLogEntry = {
  /** 扣费时刻（毫秒）。 */
  createdAt: number;
  modelName: string;
  /** 本次扣减的配额点数。 */
  quota: number;
  promptTokens: number;
  completionTokens: number;
};

/** Trae 式权益：站点原生订阅套餐（New API SubscriptionPlan）的快照形态。 */
export type QuotaSubscriptionInfo = {
  /** 套餐名（站点订阅套餐的 title）。 */
  planTitle: string;
  /** 套餐总点数（amount_total 汇总；0 = 不限量，不显示进度条）。 */
  totalPoints: number;
  /** 已用点数（amount_used 汇总）。 */
  usedPoints: number;
  /** 剩余点数（total - used，钳制到 ≥0）。 */
  remainingPoints: number;
  /** 到期时刻（毫秒）；0 = 无期限。多个活跃订阅取最早到期。 */
  expiresAt: number;
  /** 下次额度重置时刻（毫秒）；0 = 不重置。 */
  nextResetAt: number;
};

/**
 * 升级/购买入口：从站点对话地址自动派生 —— New API 控制台的钱包页（充值 +
 * 套餐购买同页）固定挂在站点根的 /wallet。地址解析失败返回空串（按钮置灰）。
 */
export function derivePurchaseUrl(baseUrl: string): string {
  const trimmed = baseUrl
    .trim()
    .replace(/\/+$/, "")
    .replace(/\/v\d+$/i, "");
  try {
    const url = new URL(trimmed);
    return `${url.origin}/wallet`;
  } catch {
    return "";
  }
}

/**
 * 购买弹窗用的套餐目录条目（站点 SubscriptionPlan 的展示字段）。
 * 价格 / 时长原样透传，格式化在 UI 层做；totalAmount=0 表示不限量。
 */
export type QuotaPlanBrief = {
  id: number;
  title: string;
  subtitle: string;
  priceAmount: number;
  currency: string;
  /** year/month/day/hour/custom。 */
  durationUnit: string;
  durationValue: number;
  /** 套餐独立额度（quota 点数）；0 = 不限量。 */
  totalAmount: number;
};

/** 一个服务商的积分快照。 */
export type QuotaProviderStatus = {
  providerId: string;
  providerName: string;
  ok: boolean;
  /** ok=false 时的原因（网络不通 / 令牌无效 / 接口不在预期形状）。 */
  error?: string;
  /** 剩余配额点数（/api/user/self 的 quota）。 */
  balanceQuota: number;
  /** 累计已用点数（used_quota）。 */
  usedQuota: number;
  /** 今日消耗点数（本地时区 0 点起）。 */
  todayQuota: number;
  /** 本月消耗点数（本地时区本月 1 号起）。 */
  monthQuota: number;
  /** 最近扣费明细（最多 10 条，新的在前）。 */
  recent: QuotaLogEntry[];
  /**
   * 当前活跃的订阅套餐（站点原生订阅，管理员令牌经 billing:read 拉取）。
   * 没买订阅 / 令牌缺 billing:read 权限时缺省 —— 只显示钱包余额，不显示权益。
   * 订阅拉取失败不影响余额展示（fail-open，只影响权益卡）。
   */
  subscription?: QuotaSubscriptionInfo;
  /**
   * 站点套餐目录（购买弹窗数据源，billing:read 拉取）。拉取失败 / 未配置令牌
   * 时为空数组——弹窗显示空态，不影响余额展示（fail-open）。
   */
  plans: QuotaPlanBrief[];
  /** 升级/购买入口（由站点地址派生的 /wallet 页）；空 = 无法派生。 */
  purchaseUrl: string;
  /** 快照生成时刻（毫秒）。 */
  fetchedAt: number;
};

export type QuotaStatusResult = {
  providers: QuotaProviderStatus[];
};

/** 一个服务商在指定时间范围内的扣费明细（用量管理页用）。 */
export type QuotaLogsProviderResult = {
  providerId: string;
  providerName: string;
  ok: boolean;
  /** ok=false 时的原因（网络不通 / 令牌无效）。 */
  error?: string;
  /** 窗口内的消费日志，新的在前。 */
  entries: QuotaLogEntry[];
  /** 明细超过单次拉取上限被截断（照实标注，不冒充完整）。 */
  truncated: boolean;
  fetchedAt: number;
};

export type QuotaLogsResult = {
  providers: QuotaLogsProviderResult[];
};

/**
 * 模型条目的用途清单（可多选）：显式 `types` 优先，其次并入旧版单用途 `type`，
 * 都没有就按 id 自动识别。`other` = 没认出来 —— 各功能页把它当"不确定"，
 * 是否列出由调用方决定。
 */
export function modelTypesOf(entry: CloudModelEntry): CloudModelType[] {
  const explicit = (entry.types ?? []).filter(isCloudModelType);
  if (explicit.length > 0) return [...new Set(explicit)];
  if (entry.type && isCloudModelType(entry.type)) return [entry.type];
  return [classifyModelName(entry.id)];
}

/** 模型条目的主要用途（清单第一项）：给只放得下一个分类徽章的地方用。 */
export function modelTypeOf(entry: CloudModelEntry): CloudModelType {
  return modelTypesOf(entry)[0]!;
}

/**
 * 诚实的能力边界标注：用户挑模型时一眼看到「这个模型在本应用里到底能干什么 / 有什么限制」。
 * 优先用条目上显式写的 `capabilities`，否则按用途给默认提示（避免把「能跑」说成「效果好」）：
 * - video：视频生成没有统一 API，只走 MiniMax / Seedance 协议，取决于厂商 videoApi；
 * - image：参考图 / 局部重绘等需要云端后端（MLX / ComfyUI 不支持）；
 * - tts / asr：音色复刻 / 参考音频支持因厂商而异。
 */
export function modelCapabilityNotes(
  entry: CloudModelEntry,
  kind: CloudModelType,
  opts: { videoApi?: CloudVideoApi } = {},
): string[] {
  if (entry.capabilities && entry.capabilities.length > 0) return entry.capabilities;
  switch (kind) {
    case "video":
      return opts.videoApi
        ? [`视频协议 · ${opts.videoApi}`]
        : ["需配置生视频协议（MiniMax / Seedance）"];
    case "image":
      return ["参考图 / 局部重绘需云端后端"];
    case "tts":
      return ["音色复刻支持因厂商而异"];
    case "asr":
      return ["参考音频 / 方言支持因厂商而异"];
    default:
      return [];
  }
}

/** 解析 CLOUD_MODELS 等旧 JSON 列表（兼容纯 id 字符串数组与对象数组）。 */
export function parseCloudModels(raw: string | undefined | null): CloudModelEntry[] {
  try {
    const arr: unknown = JSON.parse(raw ?? "[]");
    if (!Array.isArray(arr)) return [];
    return arr
      .map((x): CloudModelEntry | null => {
        if (typeof x === "string") return { id: x };
        if (x && typeof x === "object" && typeof (x as Record<string, unknown>).id === "string") {
          const o = x as Record<string, unknown>;
          return {
            id: o.id as string,
            name: typeof o.name === "string" ? o.name : undefined,
            group: typeof o.group === "string" ? o.group : undefined,
            remark: typeof o.remark === "string" ? o.remark : undefined,
            type: isCloudModelType(o.type) ? o.type : undefined,
            types: Array.isArray(o.types)
              ? o.types.filter((t): t is CloudModelType => isCloudModelType(t))
              : undefined,
            capabilities: Array.isArray(o.capabilities)
              ? o.capabilities.filter((c): c is string => typeof c === "string")
              : undefined,
          };
        }
        return null;
      })
      .filter((x): x is CloudModelEntry => x !== null);
  } catch {
    return [];
  }
}

// ---------------------------------------------------------------------------
// 按用途挑选服务商 / 模型（各功能页共用同一套判定）
// ---------------------------------------------------------------------------

/** 该服务商里能用于指定用途的模型（用途清单包含即算，多面手模型会在多个用途下都出现）。 */
export function providerModelsOfType(
  provider: CloudProviderInfo,
  type: CloudModelType,
): CloudModelEntry[] {
  return provider.models.filter((m) => modelTypesOf(m).includes(type));
}

/**
 * 本机地址（localhost / 127.0.0.1 / 局域网 IP）：这类 OpenAI 兼容端点
 * （Ollama、LM Studio、自建网关）通常不需要密钥，校验时不做「必须有 Key」的要求。
 */
export function isLocalBaseUrl(baseUrl: string): boolean {
  try {
    const host = new URL(baseUrl.trim()).hostname.toLowerCase();
    return (
      host === "localhost" ||
      host === "127.0.0.1" ||
      host === "::1" ||
      host === "0.0.0.0" ||
      /^10\./.test(host) ||
      /^192\.168\./.test(host) ||
      /^172\.(1[6-9]|2\d|3[01])\./.test(host)
    );
  } catch {
    return false;
  }
}

/**
 * 某个用途下可用的服务商：已启用（设置页里"启动"过）+ 至少有一个该用途的模型。
 * 功能页（生图 / TTS / ASR / 生视频 / OCR）用它决定下拉框里出现哪些厂商。
 */
export function providersForType(
  providers: readonly CloudProviderInfo[],
  type: CloudModelType,
  opts: { requireVideoApi?: boolean } = {},
): CloudProviderInfo[] {
  return providers.filter((p) => {
    if (!p.enabled) return false;
    if (opts.requireVideoApi && !p.videoApi) return false;
    return providerModelsOfType(p, type).length > 0;
  });
}

/** 服务商地址 + 密钥是否齐备（本机端点允许空 Key）。 */
export function providerConfigured(
  provider: Pick<CloudProviderInfo, "baseUrl" | "apiKey">,
): boolean {
  const base = provider.baseUrl.trim();
  if (!base) return false;
  const key = provider.apiKey.trim();
  return key !== "" || isLocalBaseUrl(base);
}

/** 自定义服务商的徽章底色：按名称散列到一组低调的品牌色。 */
const CUSTOM_COLORS = ["#6366f1", "#0ea5e9", "#f59e0b", "#10b981", "#f43f5e", "#8b5cf6", "#14b8a6"];
export function providerColor(id: string, name: string, isCustom: boolean): string {
  if (!isCustom) {
    const preset = getPreset(id);
    if (preset) return preset.color;
  }
  let h = 0;
  const key = name || id;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  return CUSTOM_COLORS[h % CUSTOM_COLORS.length]!;
}
