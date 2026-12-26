/**
 * VIP 机器授权（共享层）。
 *
 * 设计：服务端用 Ed25519 私钥对 `machines.json` 整体签名，App 内嵌**公钥**验签，
 * 绝不下发私钥。名单里每台机器按「计算机名 `name`」或「硬件指纹 `machineId`」匹配，
 * 并带 `tier`（档位）与 `expiresAt`（到期时间）。验签失败 / 不在名单 / 已过期 → 非 VIP，
 * 左侧高级功能栏（AppRail）保持隐藏。
 *
 * 这一层同时被主进程（Bun，WebCrypto）与渲染进程导入，因此**只放常量、类型与
 * 纯函数**，不触碰任何 DOM / Node 专有 API。
 */

/** 内嵌的 Ed25519 公钥（JWK，仅含公钥字段）。私钥只在签名机 / 服务端，永不进仓库。 */
export const VIP_PUBLIC_JWK = {
  kty: "OKP",
  crv: "Ed25519",
  x: "vQf-FGsLskY5_ASx4mPAn4n1EcPPR6dPTiCyWEervAw",
} as const;

/** 签名名单托管地址（标准 443）。放服务器上即可全网生效，零后端。 */
export const VIP_LIST_URL = "https://xingzier.com/vip/machines.json";

/** 缓存有效期内（毫秒）不重复联网：24 小时足够，又能在换名单后 1 天内自愈。 */
export const VIP_CACHE_TTL_MS = 24 * 60 * 60 * 1000;

export type VipTier = "owner" | "vip" | "trial";

/** 单台机器的授权记录（名单里的 `machines` 数组元素）。 */
export type VipMachine = {
  /** 计算机名（Windows `hostname`，大小写不敏感）。与 machineId 二选一即可。 */
  name?: string;
  /** 硬件指纹（MachineGuid 等稳定标识的 SHA-256 十六进制）。与 name 二选一即可。 */
  machineId?: string;
  /** 档位：owner = 永久免费（自己）；vip = 付费年/月会员；trial = 限时试用。 */
  tier: VipTier;
  /** 到期时间（epoch 毫秒）；留空 = 永久（owner）。 */
  expiresAt?: number | null;
  /** 备注（人类可读，例如购买渠道）。仅展示用，不参与校验。 */
  note?: string;
};

/** 服务端下发的签名名单（签名覆盖 `schema` / `updatedAt` / `machines` 三部分）。 */
export type VipList = {
  schema: 2;
  updatedAt: string;
  /** Base64(Ed25519( canonicalize({schema,updatedAt,machines}) ))。 */
  sign: string;
  machines: VipMachine[];
};

/** 当前机器的授权状态（RPC 返回值，前端 store 直接用）。 */
export type VipStatus = {
  /** 是否放行高级功能栏。 */
  isVip: boolean;
  /** 命中的档位；非 VIP 为 null。 */
  tier: VipTier | null;
  /** 本机计算机名（用于展示「你是哪台机器」）。 */
  machineName: string;
  /** 本机硬件指纹（用于展示，便于加白名单时抄）。 */
  machineId: string;
  /** 授权到期时间 epoch 毫秒；null = 永久。 */
  expiresAt: number | null;
  /** 本次判定的来源：server = 刚联网校验；cache = 读本地缓存；offline = 离线兜底。 */
  source: "server" | "cache" | "offline";
  /** 判定时刻 epoch 毫秒。 */
  checkedAt: number;
  /** 人类可读说明（展示用）。 */
  note?: string;
  /** 出错时的原因（网络 / 验签失败等）。 */
  error?: string;
};

/**
 * 规范化序列化：递归按 key 排序后无空格 JSON。
 * 签名与验签都要重建同一段字节，必须**确定性**——手写拼接不可靠，统一走这里。
 */
export function canonicalize(value: unknown): string {
  if (value === null || typeof value !== "object") {
    // 基本类型：数字 / 字符串 / 布尔原样。
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return "[" + value.map((item) => canonicalize(item)).join(",") + "]";
  }
  const obj = value as Record<string, unknown>;
  const keys = Object.keys(obj).sort();
  const parts = keys.map((k) => JSON.stringify(k) + ":" + canonicalize(obj[k]));
  return "{" + parts.join(",") + "}";
}

/** 取出「待签名负载」——名单里除 `sign` 外的部分，确定性序列化。 */
export function signingPayload(list: VipList): string {
  return canonicalize({ schema: list.schema, updatedAt: list.updatedAt, machines: list.machines });
}

/**
 * 用内嵌公钥验证名单签名。返回 true 表示签名有效（且结构合法）。
 * 任何异常（坏 base64 / 公钥导入失败 / 验签不通过）都返回 false——宁可判非 VIP。
 */
export async function verifyVipList(list: VipList): Promise<boolean> {
  try {
    if (list.schema !== 2 || !Array.isArray(list.machines) || typeof list.sign !== "string") {
      return false;
    }
    const key = await crypto.subtle.importKey(
      "jwk",
      // 内嵌公钥只含公开字段，可直接喂给 WebCrypto。
      VIP_PUBLIC_JWK as unknown as JsonWebKey,
      { name: "Ed25519" },
      false,
      ["verify"],
    );
    const sig = base64ToBytes(list.sign);
    const data = new TextEncoder().encode(signingPayload(list));
    return await crypto.subtle.verify("Ed25519", key, sig as BufferSource, data as BufferSource);
  } catch {
    return false;
  }
}

/** Base64（标准 / URL 安全均可）解码为 Uint8Array。 */
export function base64ToBytes(input: string): Uint8Array {
  // 兼容 URL-safe 变体（把 -_ 换回 +/）。
  const norm = input.replace(/-/g, "+").replace(/_/g, "/");
  const pad = norm.length % 4 === 0 ? "" : "=".repeat(4 - (norm.length % 4));
  const bin = atob(norm + pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/** Uint8Array → 标准 Base64 字符串。 */
export function bytesToBase64(bytes: Uint8Array): string {
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]!);
  return btoa(bin);
}

/** Uint8Array → URL-safe Base64（无填充），用于放进紧凑的申请码。 */
export function bytesToBase64url(bytes: Uint8Array): string {
  return bytesToBase64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// ---------------------------------------------------------------------------
// VIP 自助申请（用户端生成申请码 → 开发者端验签后签发）
// ---------------------------------------------------------------------------

/** 申请码版本（与脚本 scripts/approve-vip.mjs 对齐）。 */
export const VIP_APP_SCHEMA = 1 as const;

/**
 * 一台机器的 VIP 申请：由 App 在本机生成，含机器标识 + 期望档位 + 联系方式。
 * 由本机设备私钥签名（devicePub/sig 在信封里）。开发者端验签即可确认
 * 「申请方确实控制这台机器」，防止别人冒用计算机名白嫖。
 */
export type VipApplication = {
  schema: typeof VIP_APP_SCHEMA;
  /** 计算机名（与 VIP 名单的 name 字段对齐）。 */
  machineName: string;
  /** 硬件指纹（与 VIP 名单的 machineId 字段对齐）。 */
  machineId: string;
  /** 期望档位（用户自助申请一般选 vip / trial）。 */
  tier: VipTier;
  /** 联系方式（微信 / 邮箱等），仅展示 + 写进名单 note。 */
  contact: string;
  /** 备注（可选）。 */
  note?: string;
  /** 申请时刻 epoch 毫秒。 */
  requestedAt: number;
  /** 随机串，避免同机重复申请被去重误判。 */
  nonce: string;
};

/** 申请信封 = 申请内容 + 设备公钥（JWK.x，base64url）+ 签名（base64url）。 */
export type VipApplicationEnvelope = VipApplication & {
  /** 设备 Ed25519 公钥的 JWK.x（base64url，32 字节）。 */
  devicePub: string;
  /** Ed25519 签名（base64url），覆盖 canonicalize(申请内容)。 */
  sig: string;
};

/** 把申请信封编码成一行紧凑码（用户复制发给开发者）。 */
export function encodeApplication(env: VipApplicationEnvelope): string {
  return bytesToBase64url(new TextEncoder().encode(JSON.stringify(env)));
}

/** 解析申请码；任何损坏 / 缺字段都返回 null。 */
export function parseApplication(code: string): VipApplicationEnvelope | null {
  try {
    const json = new TextDecoder().decode(base64ToBytes(code));
    const env = JSON.parse(json) as VipApplicationEnvelope;
    if (
      env.schema !== VIP_APP_SCHEMA ||
      typeof env.devicePub !== "string" ||
      typeof env.sig !== "string"
    ) {
      return null;
    }
    return env;
  } catch {
    return null;
  }
}

/** 取出信封里的「申请内容」部分（去掉设备公钥与签名），重建待验签字节。 */
export function applicationPayload(app: VipApplication): string {
  const obj: Record<string, unknown> = {
    schema: app.schema,
    machineName: app.machineName,
    machineId: app.machineId,
    tier: app.tier,
    contact: app.contact,
    requestedAt: app.requestedAt,
    nonce: app.nonce,
  };
  if (app.note != null) obj.note = app.note;
  return canonicalize(obj);
}

/**
 * 用信封里的设备公钥验签。返回 true 表示申请确实由该机器生成、未被篡改。
 * 纯函数、走 WebCrypto，主进程与渲染进程都能跑。
 */
export async function verifyApplicationSignature(env: VipApplicationEnvelope): Promise<boolean> {
  try {
    const payload = applicationPayload(env);
    const pubBytes = base64ToBytes(env.devicePub);
    const key = await crypto.subtle.importKey(
      "raw",
      pubBytes as BufferSource,
      { name: "Ed25519" },
      false,
      ["verify"],
    );
    const sig = base64ToBytes(env.sig);
    return await crypto.subtle.verify(
      "Ed25519",
      key,
      sig as BufferSource,
      new TextEncoder().encode(payload) as BufferSource,
    );
  } catch {
    return false;
  }
}
