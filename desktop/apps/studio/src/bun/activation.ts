/**
 * 网络激活系统（主进程侧）—— 开发者模式的唯一入口。
 *
 * 两档模式里的「开发者」不再靠聊天框口令 / 机器白名单硬编码（旧 admin.ts 已删），
 * 而是走激活服务器申请 + 审批：
 *   1. 用户在顶栏「升级权益」提交申请（必带申请人 = 站点「用户备注」note，
 *      可带激活码）；
 *   2. 主进程 POST /api/activate/request，pending 时每 8s 轮询 /status
 *      （服务器限流 60/min/IP，8s 足够安全）；
 *   3. approved 时服务端返回激活码（服务端 V1.2.4 起为 6 段版本化格式）
 *      `YZT1-{product}-{hwfp}-{nonce}-{expires_hex}-{sig_b64}`，
 *      客户端用内嵌 Ed25519 公钥**离线验签**（签名消息 = 前 5 段完整字符串，
 *      含前缀与全部分隔符），通过才落盘解锁；expires_hex 解码出到期时间
 *      （0 = 永久），过期由客户端本地判定；
 *   4. 已激活机器启动时 + 每 24h 调 /check-revoked，被撤销即降级普通用户。
 *
 * 持久化遵循《激活与状态持久化编写规范》：
 *   - 状态文件 `<userData>/activation_state.json`（每频道独立，YANZHITI_DATA_DIR
 *     可覆盖便于测试）；
 *   - 信封 `{signature, payload}`：HMAC-SHA256(payload) hex 小写，密钥为内嵌常量
 *     （防手改文件，不防逆向 —— 真正的防伪在激活码验签）；
 *   - 原子写：先写 `.tmp` 再 rename；
 *   - 读取三重校验（签名 → JSON 解析 → hwfp 与本机匹配），任何失败降级为全新
 *     状态并保存，不抛异常；
 *   - 时间一律 UTC ISO；写失败仅 logEvent 不中断。
 *
 * 激活码可记前缀（前 12 字符）进日志；完整码不落日志。
 */
import { createHmac, createHash } from "node:crypto";
import { hostname, platform } from "node:os";
import { renameSync, writeFileSync, existsSync, readFileSync, unlinkSync } from "node:fs";

import { logEvent } from "./app-log";
import { getDataDir } from "./paths";
import { getMachineId, getMachineName } from "./vip";
import { base64ToBytes } from "../shared/vip";

/**
 * 旧版 `getFallbackMachineId` 的等值实现（a1f7cb3 从 vip.ts 移除导出）：
 * MachineGuid 读取失败时旧逻辑静默退化为 `hostname|platform` 的 SHA-256，
 * 部分存量激活记录的 hwfp 就是这个值，比对时必须保持可识别。
 */
function legacyFallbackMachineId(): string {
  return createHash("sha256").update(`${hostname()}|${platform()}`, "utf8").digest("hex");
}

/** 激活服务器地址（去尾斜杠）。 */
export const ACTIVATION_BASE_URL = "http://xingzier.com:9090";
/** 产品标识（服务端按它隔离申请与撤销名单）。 */
export const ACTIVATION_PRODUCT = "YANZHITI";
/** 内嵌 Ed25519 公钥（urlsafe base64 无填充，32 字节）。私钥只在签发端。 */
export const ACTIVATION_PUB_B64URL = "Yw4DwCWsf6-otDKiMlLASggaukPWK72fMj0LfECnTB4";
/** 状态文件名（相对数据目录）。 */
const STATE_FILE = "activation_state.json";
/** 信封 HMAC 密钥（内嵌常量：防手改，不防逆向 —— 防伪靠激活码验签）。 */
const STATE_HMAC_KEY = "yanzhiti-activation-state-v1::hmac";
/**
 * 激活码版本前缀（服务端 V1.2.4+）。服务端约定：格式或签名规则变更时升版本号，
 * 客户端按版本分发验签逻辑。旧 5 段格式 `YZT-…` 已被服务端淘汰，不再支持。
 */
const CODE_PREFIX = "YZT1";
/** expires_hex 混淆魔数（"YANZ" ASCII，与服务端 _EXPIRES_XOR_MAGIC 一致）。 */
const EXPIRES_XOR_MAGIC = 0x59414e5a;
/** pending 轮询间隔：服务器限流 60/min/IP，8s 稳妥。 */
const POLL_INTERVAL_MS = 8_000;
/** 轮询连续失败上限（约 8 分钟）：超过即停，用户可重新提交（服务端会去重）。 */
const POLL_MAX_FAILURES = 60;
/** 已激活机器的撤销复查间隔。 */
const REVOCATION_CHECK_INTERVAL_MS = 24 * 60 * 60 * 1000;
/** 单次 HTTP 超时。 */
const HTTP_TIMEOUT_MS = 15_000;

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

/** 面向 webview 的激活状态（会话级 pending/denied 不落盘，重启后重新提交即可）。 */
export type ActivationStatus =
  | "none" // 从未申请
  | "pending" // 已提交待审批
  | "approved" // 已激活
  | "denied" // 被拒绝（可改后重交）
  | "expired" // 时限激活码已到期（persisted 仍是 approved，续期后自动恢复）
  | "revoked" // 曾激活后被撤销
  | "error"; // 与服务器通信失败

export type ActivationSnapshot = {
  /** 当前是否解锁开发者功能（持久化 approved 且未撤销）。 */
  activated: boolean;
  status: ActivationStatus;
  /** 人类可读的最近一次结果（拒绝原因 / 网络错误等），无则 null。 */
  message: string | null;
  /** 本会话的申请单号（pending 轮询用）。 */
  requestId: string | null;
  /** 本机计算机名。 */
  machineName: string;
  /** 本机硬件指纹（SHA-256 hex，展示 + 申请用）。 */
  hwfp: string;
};

/** 落盘的状态（status 只有三种；pending/denied 是会话态，不持久化）。 */
export type PersistedActivation = {
  product: string;
  hwfp: string;
  machineName: string;
  requestId: string | null;
  activationCode: string | null;
  status: "none" | "approved" | "revoked";
  /** UTC ISO。 */
  approvedAt: string | null;
  /** UTC ISO。 */
  lastRevokedCheckAt: string | null;
  revokedReason: string | null;
  /** 激活码到期时间（Unix 秒，从 expires_hex 解码）；null = 永久。 */
  expiresAt: number | null;
  /** 见过的最大服务器时间（Unix 秒）：防系统时钟回拨延长有效期。 */
  maxServerTime: number | null;
};

// ---------------------------------------------------------------------------
// 信封持久化（HMAC + 原子写 + 三重校验）
// ---------------------------------------------------------------------------

function statePath(): string {
  return getDataDir(STATE_FILE);
}

function hmacHex(payload: string): string {
  return createHmac("sha256", STATE_HMAC_KEY).update(payload, "utf8").digest("hex");
}

function freshState(): PersistedActivation {
  return {
    product: ACTIVATION_PRODUCT,
    hwfp: getMachineId(),
    machineName: getMachineName(),
    requestId: null,
    activationCode: null,
    status: "none",
    approvedAt: null,
    lastRevokedCheckAt: null,
    revokedReason: null,
    expiresAt: null,
    maxServerTime: null,
  };
}

/**
 * 判定"现在"的防回拨时钟：取系统时间与见过的最大服务器时间的较大者。
 * 系统时钟被回拨时，时限激活码的过期判断不会被绕过（服务端规范建议的做法）。
 */
function effectiveNow(): number {
  return Math.max(Math.floor(Date.now() / 1000), persisted.maxServerTime ?? 0);
}

/** 时限激活码是否已到期（仅 approved 状态有意义；永久码恒为 false）。 */
function isActivationExpired(): boolean {
  if (persisted.status !== "approved") return false;
  const expiresAt = persisted.expiresAt;
  return expiresAt !== null && effectiveNow() >= expiresAt;
}

/**
 * 原子写：先写 `.tmp` 再 rename 覆盖目标。写失败仅记日志。
 * （导出为公开 API：状态文件格式稳定，CLI / 诊断脚本可直接复用。）
 */
export function writePersistedActivation(state: PersistedActivation): void {
  const envelope = JSON.stringify({
    signature: hmacHex(JSON.stringify(state)),
    payload: JSON.stringify(state),
  });
  try {
    const tmp = `${statePath()}.tmp`;
    writeFileSync(tmp, envelope, "utf8");
    try {
      renameSync(tmp, statePath());
    } finally {
      if (existsSync(tmp)) unlinkSync(tmp);
    }
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "activation.state.save_failed",
      message: "激活状态文件写入失败",
      detail: { error: e instanceof Error ? e.message : String(e) },
    });
  }
}

const saveState = writePersistedActivation;

/**
 * 读取 + 三重校验（信封签名 → JSON 解析 → hwfp 与本机匹配）。
 * 任何失败：记日志、降级为全新状态并保存，绝不抛异常。
 */
export function readPersistedActivation(): PersistedActivation {
  try {
    if (!existsSync(statePath())) return freshState();
    const envelope = JSON.parse(readFileSync(statePath(), "utf8")) as {
      signature?: unknown;
      payload?: unknown;
    };
    if (typeof envelope.signature !== "string" || typeof envelope.payload !== "string") {
      throw new Error("信封结构不完整");
    }
    if (hmacHex(envelope.payload) !== envelope.signature) {
      throw new Error("HMAC 校验失败（文件被篡改或损坏）");
    }
    const parsed = JSON.parse(envelope.payload) as PersistedActivation;
    if (parsed.product !== ACTIVATION_PRODUCT) throw new Error("product 不匹配");
    // hwfp 接受两种本机指纹：MachineGuid（标准）与 hostname+platform 兜底 —— 旧版
    // getMachineId 在 reg 查询失败时静默用后者激活/落盘，两者任一匹配都视为本机，
    // 存量记录平滑迁移（激活码与落盘 hwfp 绑定，不能只改文件的 hwfp 字段）。
    // hwfp 必须非空：用 || getMachineId() 兜底会让空 hwfp 的包绕过本机校验。
    const hwfp = parsed.hwfp;
    if (!hwfp || (hwfp !== getMachineId() && hwfp !== legacyFallbackMachineId())) {
      throw new Error("hwfp 与本机不匹配");
    }
    return parsed;
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "activation.state.corrupt",
      message: "激活状态文件校验失败，已重置为全新状态",
      detail: { error: e instanceof Error ? e.message : String(e) },
    });
    const fresh = freshState();
    saveState(fresh);
    return fresh;
  }
}

const loadState = readPersistedActivation;

// ---------------------------------------------------------------------------
// 激活码 Ed25519 验签
// ---------------------------------------------------------------------------

/** 提取激活码里可进日志的前缀（不含签名段，避免完整码扩散）。 */
export function activationCodeLogPrefix(code: string): string {
  // YZT1 格式：sig 是第 6 段且 urlsafe base64 可能含 '-'，取定长前 5 段。
  if (code.startsWith(`${CODE_PREFIX}-`)) {
    return `${code.split("-", 5).join("-")}-…`;
  }
  const idx = code.lastIndexOf("-");
  return idx > 0 ? `${code.slice(0, idx)}-…` : code.slice(0, 12);
}

/** 解码 expires_hex 段：`salt(4B) || (expires_at ^ MAGIC ^ salt)`。
 *  ok=false 表示格式非法；expiresAt 为 null 表示永久（解码结果为 0），区分开以免永久码被当坏格式拒掉。 */
function decodeExpiresHex(hex: string): { ok: true; expiresAt: number | null } | { ok: false } {
  if (!/^[0-9a-f]{16}$/i.test(hex)) return { ok: false };
  const value = BigInt(`0x${hex}`);
  const salt = value >> 32n;
  const expiresAt = Number((value & 0xffffffffn) ^ salt ^ BigInt(EXPIRES_XOR_MAGIC));
  return { ok: true, expiresAt: expiresAt > 0 ? expiresAt : null };
}

/** 激活码离线验签结果。 */
export type ActivationCodeVerification = {
  valid: boolean;
  /** 从 expires_hex 解码的到期时间（Unix 秒）；null = 永久。仅 valid 时可信。 */
  expiresAt: number | null;
};

/**
 * 用指定公钥验激活码（公钥参数化便于单测注入测试密钥对）。
 * 格式（服务端 V1.2.4+）`YZT1-{product}-{hwfp}-{nonce}-{expires_hex}-{sig_b64}`：
 *   - sig_b64 是 urlsafe base64，可能含 '-'，因此按定长 5 段切出元数据、其余归签名；
 *   - 签名消息 = 前 5 段完整字符串（含前缀与全部分隔符，服务端 `private_key.sign(prefix)`）；
 *   - expires_hex 解码出的到期时间随签名覆盖，无法单独篡改。
 */
export async function verifyActivationCodeWithKey(
  pubB64Url: string,
  code: string,
  expected: { product: string; hwfp: string },
): Promise<ActivationCodeVerification> {
  try {
    const parts = code.split("-", 5);
    if (parts.length !== 5) return { valid: false, expiresAt: null };
    const [prefix, product, hwfp, nonce, expiresHex] = parts as [
      string,
      string,
      string,
      string,
      string,
    ];
    if (prefix !== CODE_PREFIX) return { valid: false, expiresAt: null };
    if (product !== expected.product || hwfp !== expected.hwfp) {
      return { valid: false, expiresAt: null };
    }
    if (!nonce || !expiresHex) return { valid: false, expiresAt: null };
    const sig = code.slice(parts.join("-").length + 1);
    if (!sig) return { valid: false, expiresAt: null };
    const decoded = decodeExpiresHex(expiresHex);
    if (!decoded.ok) return { valid: false, expiresAt: null };
    const key = await crypto.subtle.importKey(
      "raw",
      base64ToBytes(pubB64Url) as BufferSource,
      { name: "Ed25519" },
      false,
      ["verify"],
    );
    const message = new TextEncoder().encode(parts.join("-"));
    const valid = await crypto.subtle.verify(
      "Ed25519",
      key,
      base64ToBytes(sig) as BufferSource,
      message,
    );
    return { valid, expiresAt: valid ? decoded.expiresAt : null };
  } catch {
    return { valid: false, expiresAt: null };
  }
}

/** 用内嵌公钥验激活码。任何异常（格式 / 密钥 / 验签）都返回 valid=false。 */
export async function verifyActivationCode(
  code: string,
  expected: { product: string; hwfp: string },
): Promise<ActivationCodeVerification> {
  return verifyActivationCodeWithKey(pubKeyOverride ?? ACTIVATION_PUB_B64URL, code, expected);
}

// ---------------------------------------------------------------------------
// 激活服务器 API 客户端（走全局 fetch —— 自动遵循用户代理设置）
// ---------------------------------------------------------------------------

/** 验签公钥的测试覆盖（仅测试进程可改，见文件末尾 setActivationPublicKeyForTest）。 */
let pubKeyOverride: string | null = null;

type ApiResult<T> = { ok: true; data: T } | { ok: false; error: string; rateLimited?: boolean };

async function apiCall<T>(
  path: string,
  init?: { method?: string; body?: unknown },
): Promise<ApiResult<T>> {
  try {
    const resp = await fetch(`${ACTIVATION_BASE_URL}${path}`, {
      method: init?.method ?? "GET",
      headers: init?.body ? { "content-type": "application/json" } : undefined,
      body: init?.body ? JSON.stringify(init.body) : undefined,
      signal: AbortSignal.timeout(HTTP_TIMEOUT_MS),
    });
    if (resp.status === 429) {
      return { ok: false, error: "请求过于频繁，请稍后再试", rateLimited: true };
    }
    if (!resp.ok) {
      return { ok: false, error: `激活服务器返回 ${resp.status}` };
    }
    const data = (await resp.json()) as T;
    return { ok: true, data };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

// ---------------------------------------------------------------------------
// 会话状态机 + 轮询 + 撤销检查
// ---------------------------------------------------------------------------

let persisted: PersistedActivation = freshState();
let sessionStatus: ActivationStatus = "none";
let sessionMessage: string | null = null;
let sessionRequestId: string | null = null;
let pollTimer: ReturnType<typeof setInterval> | null = null;
let revocationTimer: ReturnType<typeof setInterval> | null = null;
let pollFailures = 0;
let initialized = false;

const listeners = new Set<(snapshot: ActivationSnapshot) => void>();

/** 订阅激活状态变化（RPC 层转发成 webview push）。返回退订函数。 */
export function subscribeActivation(cb: (snapshot: ActivationSnapshot) => void): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

/** 当前激活状态快照（RPC getActivationState 的返回值）。 */
export function getActivationSnapshot(): ActivationSnapshot {
  const approved = persisted.status === "approved";
  const expired = approved && isActivationExpired();
  return {
    activated: approved && !expired,
    status: approved ? (expired ? "expired" : "approved") : sessionStatus,
    message: sessionMessage,
    requestId: sessionRequestId,
    machineName: persisted.machineName || getMachineName(),
    hwfp: persisted.hwfp || getMachineId(),
  };
}

function notify(): void {
  const snapshot = getActivationSnapshot();
  for (const cb of listeners) {
    try {
      cb(snapshot);
    } catch {
      // 单个订阅者异常不影响其余通知。
    }
  }
}

function stopPolling(): void {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

/** 接受激活码的结果：ok=false 时 reason 区分失败原因（供 UI 文案）。 */
type AcceptResult = { ok: boolean; reason?: "invalid" | "expired" };

/** 验签通过后落盘 approved；格式无效或已过期只记日志并保持未激活。 */
async function acceptActivationCode(code: string): Promise<AcceptResult> {
  const { valid, expiresAt } = await verifyActivationCode(code, {
    product: ACTIVATION_PRODUCT,
    hwfp: persisted.hwfp || getMachineId(),
  });
  if (!valid) {
    logEvent({
      level: "warn",
      source: "app",
      event: "activation.code.invalid",
      message: "激活码验签失败，拒绝解锁",
      detail: { prefix: activationCodeLogPrefix(code) },
    });
    return { ok: false, reason: "invalid" };
  }
  if (expiresAt !== null && effectiveNow() >= expiresAt) {
    logEvent({
      level: "warn",
      source: "app",
      event: "activation.code.expired",
      message: "激活码已过期，拒绝解锁",
      detail: { prefix: activationCodeLogPrefix(code), expiresAt },
    });
    return { ok: false, reason: "expired" };
  }
  persisted = {
    ...persisted,
    activationCode: code,
    status: "approved",
    approvedAt: new Date().toISOString(),
    expiresAt,
    revokedReason: null,
  };
  saveState(persisted);
  sessionStatus = "approved";
  sessionMessage = null;
  sessionRequestId = null;
  logEvent({
    level: "info",
    source: "app",
    event: "activation.approved",
    message: "本机已激活开发者模式",
    detail: { prefix: activationCodeLogPrefix(code) },
  });
  notify();
  scheduleRevocationChecks();
  return { ok: true };
}

/** 轮询一轮 /status；approved 验签落盘，denied/revoked 终止并反馈。 */
export async function pollStatusOnce(): Promise<void> {
  const requestId = sessionRequestId;
  if (!requestId) return;
  const res = await apiCall<{
    ok: boolean;
    status: "pending" | "approved" | "denied" | "revoked";
    activation_code?: string | null;
    admin_note?: string | null;
  }>(`/api/activate/status?request_id=${encodeURIComponent(requestId)}`);
  if (!res.ok) {
    pollFailures += 1;
    sessionMessage = res.error;
    if (pollFailures >= POLL_MAX_FAILURES) {
      stopPolling();
      logEvent({
        level: "warn",
        source: "app",
        event: "activation.poll.gave_up",
        message: "激活状态轮询连续失败过多，已停止（可重新提交申请）",
        detail: { failures: pollFailures, error: res.error },
      });
      notify();
    }
    return;
  }
  pollFailures = 0;
  const { status, activation_code: code, admin_note: note } = res.data;
  if (status === "approved" && code) {
    stopPolling();
    const accepted = await acceptActivationCode(code);
    if (!accepted.ok) {
      sessionStatus = "error";
      sessionMessage =
        accepted.reason === "expired"
          ? "激活码已过期，请联系管理员重新签发"
          : "激活码验签失败，请联系管理员";
      notify();
    }
    return;
  }
  if (status === "denied" || status === "revoked") {
    stopPolling();
    sessionStatus = status;
    sessionMessage = note || null;
    sessionRequestId = null;
    logEvent({
      level: "info",
      source: "app",
      event: `activation.request.${status}`,
      message: status === "denied" ? "激活申请被拒绝" : "激活申请被撤销",
      detail: { note: note ?? null },
    });
    notify();
  }
  // pending：继续等下一轮。
}

function startPolling(): void {
  stopPolling();
  pollFailures = 0;
  pollTimer = setInterval(() => {
    void pollStatusOnce();
  }, POLL_INTERVAL_MS);
}

/** 启动时 + 每 24h 复查撤销状态（仅已激活机器）。 */
export async function checkRevocationOnce(): Promise<void> {
  if (persisted.status !== "approved") return;
  const hwfp = persisted.hwfp || getMachineId();
  const res = await apiCall<{
    ok: boolean;
    revoked: boolean;
    reason?: string | null;
    revoked_at?: string | null;
    server_time?: number;
  }>(
    `/api/activate/check-revoked?hwfp=${encodeURIComponent(hwfp)}&product=${encodeURIComponent(ACTIVATION_PRODUCT)}`,
  );
  if (!res.ok) {
    // 网络失败不打紧：下次复查再来。只更新检查时间戳。
    logEvent({
      level: "debug",
      source: "app",
      event: "activation.revocation.check_failed",
      message: "撤销状态复查失败（保留本地激活态）",
      detail: { error: res.error },
    });
    return;
  }
  // 记录见过的最大服务器时间（防时钟回拨），并顺带本地判定时限码是否到期。
  const serverTime = typeof res.data.server_time === "number" ? res.data.server_time : null;
  persisted = {
    ...persisted,
    lastRevokedCheckAt: new Date().toISOString(),
    maxServerTime:
      serverTime !== null
        ? Math.max(persisted.maxServerTime ?? 0, serverTime)
        : persisted.maxServerTime,
  };
  if (res.data.revoked) {
    persisted = {
      ...persisted,
      status: "revoked",
      revokedReason: res.data.reason ?? null,
    };
    saveState(persisted);
    sessionStatus = "revoked";
    sessionMessage = res.data.reason ?? null;
    logEvent({
      level: "warn",
      source: "app",
      event: "activation.revoked",
      message: "本机激活已被服务器撤销，开发者功能降级隐藏",
      detail: { reason: res.data.reason ?? null },
    });
    notify();
    return;
  }
  saveState(persisted);
  if (isActivationExpired()) {
    // 到期不落盘变更（persisted 仍是 approved，续期重签后自动恢复），只推快照
    // 让 UI 立刻显示 expired；不推的话下次 getActivationState 拉取也会看到。
    logEvent({
      level: "info",
      source: "app",
      event: "activation.expired",
      message: "时限激活码已到期，开发者功能降级隐藏",
      detail: { expiresAt: persisted.expiresAt },
    });
    notify();
  }
}

function scheduleRevocationChecks(): void {
  if (revocationTimer) clearInterval(revocationTimer);
  revocationTimer = setInterval(() => {
    void checkRevocationOnce();
  }, REVOCATION_CHECK_INTERVAL_MS);
  // 启动后先立即查一次（异步，不阻塞启动）。
  void checkRevocationOnce();
}

// ---------------------------------------------------------------------------
// 对外入口
// ---------------------------------------------------------------------------

/**
 * 应用启动时调用：加载并校验本地状态，恢复激活态；已激活则调度撤销复查。
 * 已落盘的激活码每次启动都重新验签（防状态文件被连同 HMAC 一起伪造）。
 */
export function initActivation(): void {
  persisted = loadState();
  if (persisted.status === "approved") {
    void verifyActivationCode(persisted.activationCode ?? "", {
      product: ACTIVATION_PRODUCT,
      hwfp: persisted.hwfp,
    }).then(({ valid }) => {
      if (valid) {
        // 时限码过期不在这里清盘：快照动态判 expired，续期重签后自动恢复。
        sessionStatus = "approved";
        scheduleRevocationChecks();
      } else {
        // 状态文件声称已激活但激活码验不过：降级并清掉，绝不放行。
        logEvent({
          level: "warn",
          source: "app",
          event: "activation.state.invalid_code",
          message: "本地激活态的激活码验签失败，已降级为未激活",
        });
        persisted = { ...freshState(), hwfp: persisted.hwfp, machineName: persisted.machineName };
        saveState(persisted);
        sessionStatus = "none";
      }
      logEvent({
        level: "info",
        source: "app",
        event: "activation.init",
        message: "激活状态已加载",
        detail: { status: getActivationSnapshot().status },
      });
      notify();
    });
  } else if (persisted.status === "revoked") {
    sessionStatus = "revoked";
    sessionMessage = persisted.revokedReason ?? null;
  } else {
    sessionStatus = "none";
  }
  initialized = true;
}

/**
 * 提交激活申请（顶栏按钮）。已激活时为空操作；
 * pending 时启动 8s 轮询；直接 approved 时立即验签落盘。
 *
 * note 是必填的「申请人」，原样提交到激活站点的「用户备注」note（后台直接显示）；
 * 没有申请人的申请一律不发请求（fail-closed），避免后台出现无法归属的申请单。
 */
export async function requestActivation(opts?: {
  licenseId?: string;
  note?: string;
}): Promise<ActivationSnapshot> {
  if (!initialized) initActivation();
  // 已激活且未到期才早退；时限码到期后允许重新申请（服务端 reuse_expired 会
  // 重置旧单重新审批，拿到新码即续期）。
  if (persisted.status === "approved" && !isActivationExpired()) return getActivationSnapshot();

  const applicant = opts?.note?.trim();
  if (!applicant) {
    sessionStatus = "error";
    sessionMessage = "申请人不能为空（将同步到激活站点的用户备注）";
    logEvent({
      level: "warn",
      source: "app",
      event: "activation.request.missing_applicant",
      message: "激活申请缺少申请人（用户备注），已拒绝发送",
    });
    notify();
    return getActivationSnapshot();
  }
  const hwfp = persisted.hwfp || getMachineId();
  const res = await apiCall<{
    ok: boolean;
    request_id?: string;
    status?: "pending" | "approved";
    message?: string | null;
    activation_code?: string | null;
  }>("/api/activate/request", {
    method: "POST",
    body: {
      product: ACTIVATION_PRODUCT,
      hwfp,
      machine_name: persisted.machineName || getMachineName(),
      note: applicant,
      license_id: opts?.licenseId?.trim() || undefined,
    },
  });

  if (!res.ok) {
    sessionMessage = res.error;
    logEvent({
      level: "warn",
      source: "app",
      event: "activation.request.failed",
      message: "提交激活申请失败",
      detail: { error: res.error, rateLimited: res.rateLimited === true },
    });
    if (sessionStatus === "none") sessionStatus = "error";
    notify();
    return getActivationSnapshot();
  }

  const { request_id: requestId, status, activation_code: code, message } = res.data;
  if (status === "approved" && code) {
    stopPolling();
    const accepted = await acceptActivationCode(code);
    if (!accepted.ok) {
      sessionStatus = "error";
      sessionMessage =
        accepted.reason === "expired"
          ? "激活码已过期，请联系管理员重新签发"
          : "激活码验签失败，请联系管理员";
    }
    notify();
    return getActivationSnapshot();
  }

  // pending（服务端对同 product+hwfp 的重复申请会去重返回原单）。
  sessionRequestId = requestId ?? null;
  sessionStatus = sessionRequestId ? "pending" : "error";
  sessionMessage = message ?? (sessionRequestId ? null : "服务器未返回申请单号");
  if (sessionRequestId) {
    logEvent({
      level: "info",
      source: "app",
      event: "activation.request.submitted",
      message: "激活申请已提交，等待审批",
      detail: { requestId: sessionRequestId },
    });
    startPolling();
  }
  notify();
  return getActivationSnapshot();
}

// ---------------------------------------------------------------------------
// 测试钩子（NODE_ENV=test 之外一律抛错）：
// 注入测试密钥对以跑通「真签名 → 验签 → 落盘 → 撤销」全链路，并复位模块状态。
// ---------------------------------------------------------------------------

/** 注入验签公钥（base64url）。仅测试进程。 */
export function setActivationPublicKeyForTest(pubB64Url: string): void {
  if (process.env.NODE_ENV !== "test") throw new Error("仅测试进程可注入公钥");
  pubKeyOverride = pubB64Url;
}

/** 复位内存状态与定时器（不删状态文件）。仅测试进程。 */
export function resetActivationForTest(): void {
  if (process.env.NODE_ENV !== "test") throw new Error("仅测试进程可复位状态");
  stopPolling();
  if (revocationTimer) {
    clearInterval(revocationTimer);
    revocationTimer = null;
  }
  persisted = freshState();
  sessionStatus = "none";
  sessionMessage = null;
  sessionRequestId = null;
  pollFailures = 0;
  pubKeyOverride = null;
  initialized = false;
}
