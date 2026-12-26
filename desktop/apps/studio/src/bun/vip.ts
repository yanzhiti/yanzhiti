/**
 * VIP 机器授权（主进程侧）。
 *
 * 启动 / 输入 `/vip` / 设置页点「检查授权」时调用 `checkVip()`：
 *   1. 取本机标识（计算机名 + 硬件指纹 machineId）；
 *   2. 拉取服务端签名名单 `machines.json`，用内嵌公钥验 Ed25519 签名；
 *   3. 在名单里按 计算机名 / machineId 匹配本机，看档位与到期时间；
 *   4. 结果写本地缓存（24h 有效），下次直接命中，离线也能放行。
 *
 * 验签失败 / 不在名单 / 已过期 → `isVip=false`，左侧高级功能栏保持隐藏。
 */
import { dlopen, FFIType, ptr } from "bun:ffi";
import {
  createHash,
  randomBytes,
  generateKeyPairSync,
  createPrivateKey,
  sign as edSign,
} from "node:crypto";
import { hostname, platform } from "node:os";
import { readFileSync, writeFileSync, existsSync } from "node:fs";

import { getDataDir } from "./paths";
import {
  VIP_LIST_URL,
  VIP_CACHE_TTL_MS,
  verifyVipList,
  canonicalize,
  encodeApplication,
  bytesToBase64url,
  VIP_APP_SCHEMA,
  type VipList,
  type VipMachine,
  type VipApplication,
  type VipApplicationEnvelope,
  type VipStatus,
  type VipTier,
} from "../shared/vip";

const TIER_RANK: Record<VipTier, number> = { owner: 3, vip: 2, trial: 1 };

/** 本机计算机名（Windows `hostname`，大小写不敏感匹配）。 */
export function getMachineName(): string {
  return hostname();
}

/**
 * 本机硬件指纹：优先用 Windows `MachineGuid`（重装系统不变、重装应用不变），
 * 取不到时退化为 Linux `/etc/machine-id`，再退化为「hostname+platform」的稳定哈希。
 * 输出 SHA-256 十六进制，便于写进白名单时直接抄。
 */
/**
 * 用 advapi32 的 RegGetValueW 直读注册表，而不是拉 `reg.exe` 子进程：
 *   - 省一次 spawn（模块加载/同步路径里几百毫秒）；
 *   - 关键原因：宿主安全沙箱的**程序黑名单**会拦截 reg.exe 的创建，
 *     且拦截是进程级的 —— 主进程会被整体杀死（2026-11-11 实测：
 *     应用启动 2 分钟后随机「自杀」，根因就是这里）。
 * 同款手法 windows-identity.ts 已在用（RegSetKeyValueW 写 AUMID）。
 */
const advapi32 =
  platform() === "win32"
    ? dlopen("advapi32.dll", {
        // LSTATUS RegGetValueW(HKEY hKey, LPCWSTR lpSubKey, LPCWSTR lpValue,
        //                      DWORD dwFlags, LPDWORD pdwType, void *pvData,
        //                      LPDWORD pcbData)
        RegGetValueW: {
          args: [
            FFIType.ptr, // hKey
            FFIType.ptr, // lpSubKey
            FFIType.ptr, // lpValue
            FFIType.u32, // dwFlags (RRF_RT_REG_SZ = 0x02)
            FFIType.ptr, // pdwType (可空，传缓冲)
            FFIType.ptr, // pvData
            FFIType.ptr, // pcbData
          ],
          returns: FFIType.i32,
        },
      })
    : null;

const HKEY_LOCAL_MACHINE = 0x80000002;
const RRF_RT_REG_SZ = 0x02;

/** 直读 HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid，失败返回 null。 */
function readMachineGuid(): string | null {
  const adv = advapi32;
  if (!adv) return null;
  try {
    const data = Buffer.alloc(256); // GUID 字符串远小于 256 字节（UTF-16）
    const len = Buffer.alloc(4);
    len.writeUInt32LE(data.length);
    const type = Buffer.alloc(4);
    const hr = adv.symbols.RegGetValueW(
      HKEY_LOCAL_MACHINE as never,
      ptr(Buffer.from("SOFTWARE\\Microsoft\\Cryptography\0", "utf16le")),
      ptr(Buffer.from("MachineGuid\0", "utf16le")),
      RRF_RT_REG_SZ,
      ptr(type),
      ptr(data),
      ptr(len),
    );
    if (hr !== 0) return null;
    const n = Math.max(0, Math.floor((len.readUInt32LE() - 2) / 2)); // 去掉结尾 \0
    const guid = data.toString("utf16le", 0, n * 2).trim();
    return /^[0-9a-fA-F-]{36}$/.test(guid) ? guid.toUpperCase().replace(/[{}]/g, "") : null;
  } catch {
    return null;
  }
}

export function getMachineId(): string {
  let raw = "";
  if (platform() === "win32") {
    const guid = readMachineGuid();
    if (guid) raw = guid;
    // 取不到（非 Windows FFI 环境 / 权限异常）时落到下面兜底，
    // 不再调用 reg.exe 子进程（会被沙箱程序黑名单进程级拦截杀死主进程）。
  } else {
    try {
      const p = "/etc/machine-id";
      if (existsSync(p)) raw = readFileSync(p, "utf8").trim();
    } catch {
      // 忽略。
    }
  }
  if (!raw) raw = `${hostname()}|${platform()}`;
  return sha256HexSync(raw);
}

/** 同步 SHA-256（machineId 在模块加载 / 同步路径里也要用）。 */
function sha256HexSync(input: string): string {
  return createHash("sha256").update(input, "utf8").digest("hex");
}

function cachePath(): string {
  return getDataDir("vip-cache.json");
}

function readCache(): VipStatus | null {
  try {
    const raw = readFileSync(cachePath(), "utf8");
    return JSON.parse(raw) as VipStatus;
  } catch {
    return null;
  }
}

function writeCache(status: VipStatus): void {
  try {
    writeFileSync(cachePath(), JSON.stringify(status), "utf8");
  } catch {
    // 缓存写失败不影响本次判定（下次启动重新联网）。
  }
}

/** 在名单里匹配本机，返回命中的机器记录（按档位取最高；过期跳过）。 */
function matchMachine(list: VipList, machineName: string, machineId: string): VipMachine | null {
  const lowerName = machineName.toLowerCase();
  const lowerId = machineId.toLowerCase();
  let best: VipMachine | null = null;
  for (const m of list.machines) {
    const byName = m.name != null && m.name.toLowerCase() === lowerName;
    const byId = m.machineId != null && m.machineId.toLowerCase() === lowerId;
    if (!byName && !byId) continue;
    const expired = m.expiresAt != null && m.expiresAt < Date.now();
    if (expired) continue;
    if (!best || TIER_RANK[m.tier] > TIER_RANK[best.tier]) best = m;
  }
  return best;
}

async function fetchVipList(): Promise<VipList | { error: string }> {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15_000);
    try {
      const res = await fetch(VIP_LIST_URL, {
        headers: { accept: "application/json" },
        signal: controller.signal,
      });
      if (!res.ok) return { error: `HTTP ${res.status}` };
      const json = (await res.json()) as VipList;
      return json;
    } finally {
      clearTimeout(timer);
    }
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 检查本机 VIP 状态。
 * @param force 为 true 时忽略缓存、强制联网；否则缓存未过期直接返回缓存。
 */
export async function checkVip(force = false): Promise<VipStatus> {
  const machineName = getMachineName();
  const machineId = getMachineId();
  const base = { machineName, machineId, checkedAt: Date.now() };

  const cached = readCache();
  if (!force && cached && Date.now() - cached.checkedAt < VIP_CACHE_TTL_MS) {
    return { ...cached, source: "cache" };
  }

  const fetched = await fetchVipList();
  if ("error" in fetched) {
    // 联网失败：有缓存就退回去（标 offline + 原因），没有就判非 VIP。
    if (cached) {
      return { ...cached, source: "offline", error: fetched.error, checkedAt: Date.now() };
    }
    return {
      ...base,
      isVip: false,
      tier: null,
      expiresAt: null,
      source: "offline",
      error: fetched.error,
      note: "无法连接授权服务器，且本机无缓存",
    };
  }

  const ok = await verifyVipList(fetched);
  if (!ok) {
    // 签名不对：一律按非 VIP（防止篡改名单白嫖）。保留旧缓存兜底。
    const status: VipStatus = {
      ...base,
      isVip: false,
      tier: null,
      expiresAt: null,
      source: "server",
      error: "签名校验失败",
      note: "授权名单签名无效，已拒绝",
    };
    if (cached) return { ...cached, source: "offline", error: status.error, checkedAt: Date.now() };
    return status;
  }

  const hit = matchMachine(fetched, machineName, machineId);
  const status: VipStatus = hit
    ? {
        ...base,
        isVip: true,
        tier: hit.tier,
        expiresAt: hit.expiresAt ?? null,
        source: "server",
        note: hit.note,
      }
    : {
        ...base,
        isVip: false,
        tier: null,
        expiresAt: null,
        source: "server",
        note: "本机不在授权名单中",
      };
  writeCache(status);
  return status;
}

/** 启动时只回缓存（不联网、不阻塞）——UI 先按已知状态渲染，随后再 refresh。 */
export function getVipStatusSync(): VipStatus | null {
  return readCache();
}

// ---------------------------------------------------------------------------
// 设备密钥 + VIP 自助申请（用户端）
// ---------------------------------------------------------------------------

/**
 * 每台机器一把 Ed25519 设备密钥，用于给「VIP 申请」签名。
 * 私钥只在本机数据目录（getDataDir），绝不下发、绝不在申请码里出现。
 * 开发者端用申请码里的设备公钥验签，即可确认申请方确实控制这台机器。
 */
const DEVICE_KEY_FILE = getDataDir("vip-device-key.json");
type DeviceKeyPair = { publicRaw: string; privateKey: import("node:crypto").KeyObject };
let deviceKeyPairCache: DeviceKeyPair | null = null;

export function getDeviceKeyPair(): DeviceKeyPair {
  if (deviceKeyPairCache) return deviceKeyPairCache;
  let jwk: { x: string; d: string };
  if (existsSync(DEVICE_KEY_FILE)) {
    jwk = JSON.parse(readFileSync(DEVICE_KEY_FILE, "utf8"));
  } else {
    const { privateKey, publicKey } = generateKeyPairSync("ed25519");
    const priv = privateKey.export({ format: "jwk" }) as { x: string; d: string };
    const pub = publicKey.export({ format: "jwk" }) as { x: string };
    jwk = { x: pub.x, d: priv.d };
    writeFileSync(DEVICE_KEY_FILE, JSON.stringify(jwk), "utf8");
  }
  const privateKey = createPrivateKey({
    key: { kty: "OKP", crv: "Ed25519", x: jwk.x, d: jwk.d },
    format: "jwk",
  });
  deviceKeyPairCache = { publicRaw: jwk.x, privateKey };
  return deviceKeyPairCache;
}

/** 本机标识 + 设备公钥（申请弹窗展示用，公钥可公开）。 */
export function getMachineInfo(): {
  machineName: string;
  machineId: string;
  devicePublicKey: string;
} {
  const kp = getDeviceKeyPair();
  return {
    machineName: getMachineName(),
    machineId: getMachineId(),
    devicePublicKey: kp.publicRaw,
  };
}

/**
 * 生成 VIP 自助申请码：用本机设备私钥对申请内容签名，开发者端验签后签发。
 * 返回一行紧凑码（`encodeApplication`）与结构化申请（展示用）。
 */
export async function createVipApplication(input: {
  tier: VipTier;
  contact: string;
  note?: string;
}): Promise<{ code: string; application: VipApplication }> {
  const machineName = getMachineName();
  const machineId = getMachineId();
  const kp = getDeviceKeyPair();
  const application: VipApplication = {
    schema: VIP_APP_SCHEMA,
    machineName,
    machineId,
    tier: input.tier,
    contact: input.contact,
    requestedAt: Date.now(),
    nonce: randomBytes(12).toString("hex"),
  };
  // 可选 note：明确省略 undefined 字段，保证 canonicalize 字节在「签名」与「验签」两侧一致。
  if (input.note) application.note = input.note;
  const payload = canonicalize(application);
  const sig = edSign(null, Buffer.from(payload, "utf8"), kp.privateKey);
  const envelope: VipApplicationEnvelope = {
    ...application,
    devicePub: kp.publicRaw,
    sig: bytesToBase64url(new Uint8Array(sig)),
  };
  return { code: encodeApplication(envelope), application };
}
