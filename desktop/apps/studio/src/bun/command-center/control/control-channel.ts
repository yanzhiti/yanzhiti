/**
 * CommandCenter: 被控端输入执行器（闸1 之后的最后一公里）。
 *
 * 授权（auth-gate）只解决"被控端点了同意"，这里解决"同意之后谁的话算数"：
 * - 只有**被控端本机**持有的房间授权（roomId + 指挥端账号 + 被控端账号 + 有效期）能驱动输入；
 * - 指挥端账号必须与授权记录一致（换个人接同一房间不算数）；
 * - 授权过期自动失效；撤销后立刻拒绝；
 * - 每秒注入次数有上限，且同一房间串行执行——Windows 上每次注入要起一个
 *   PowerShell 进程，并发放任会瞬间把机器拖死；
 * - 点击 / 按键 / 键入每次都留审计，鼠标移动 / 滚轮每 20 次汇总一条（否则审计表被移动事件刷爆）。
 *
 * 拓扑约定（与屏幕推流一致）：**被控端开房间**，指挥端连进来。
 * 因此输入帧总是落到被控端的 command-server 上，执行器只需要在本机查授权。
 */
import { logEvent } from "../../app-log";
import { simulateInput, type InputEvent } from "../input/simulator";
import { RateLimiter } from "../security/rate-limit";
import { auditInputEvent, writeAuditLog } from "../security/auth-gate";
import { spawn } from "../../proc";

/** 一次授权的有效期：默认 30 分钟，指挥端要续期就重新走授权流程。 */
export const CONTROL_GRANT_TTL_MS = 30 * 60 * 1000;

/** 每秒允许注入的次数。远高于人手操作，低于脚本刷屏。 */
const INPUT_EVENTS_PER_SECOND = 120;
const INPUT_BURST = 240;

/** 鼠标移动 / 滚轮这类高频事件的审计抽样间隔。 */
const MOVE_AUDIT_EVERY = 20;

export type ControlGrant = {
  roomId: string;
  /** 所属会话 id：审计写在会话下，界面"审计日志"才查得到。 */
  sessionId?: string;
  /** 指挥端账号（不是 peerId：重连换 peerId 不该换人）。 */
  controllerAccountId: string;
  /** 被控端账号（本机）。 */
  controlleeAccountId: string;
  grantedAt: number;
  expiresAt: number;
  inputs: number;
  lastInputAt: number | null;
};

export type ApplyInputResult =
  | { ok: true; applied: number }
  | { ok: false; code: "not_granted" | "expired" | "not_controller" | "bad_event" | "too_fast" | "failed"; error: string };

const grants = new Map<string, ControlGrant>();
const inputLimiter = new RateLimiter({
  capacity: INPUT_BURST,
  refillPerSecond: INPUT_EVENTS_PER_SECOND,
});
/** 每个房间一条串行队列：注入必须顺序执行，且不能并发 spawn 一堆进程。 */
const queues = new Map<string, Promise<void>>();
/** 迁移/开关原因的审计计数。 */
const auditCounters = new Map<string, number>();

export function grantRoomControl(input: {
  roomId: string;
  sessionId?: string;
  controllerAccountId: string;
  controlleeAccountId: string;
  ttlMs?: number;
  now?: number;
}): ControlGrant {
  const now = input.now ?? Date.now();
  const grant: ControlGrant = {
    roomId: input.roomId,
    sessionId: input.sessionId,
    controllerAccountId: input.controllerAccountId,
    controlleeAccountId: input.controlleeAccountId,
    grantedAt: now,
    expiresAt: now + (input.ttlMs ?? CONTROL_GRANT_TTL_MS),
    inputs: 0,
    lastInputAt: null,
  };
  grants.set(input.roomId, grant);
  auditCounters.set(input.roomId, 0);
  logEvent({
    source: "command-center",
    event: "control.channel.granted",
    message: `房间 ${input.roomId} 的控制授权：${input.controllerAccountId} → ${input.controlleeAccountId}`,
    detail: { expiresAt: grant.expiresAt },
  });
  return grant;
}

export function revokeRoomControl(roomId: string, reason = "revoked"): boolean {
  const grant = grants.get(roomId);
  if (!grant) return false;
  const counters = auditCounters.get(roomId) ?? 0;
  if (counters > 0) {
    writeAuditLog(
      grant.sessionId ?? roomId,
      grant.controllerAccountId,
      grant.controlleeAccountId,
      "control.input.summary",
      `本次控制共注入 ${grant.inputs} 个输入事件（${reason}）`,
    );
  }
  grants.delete(roomId);
  auditCounters.delete(roomId);
  queues.delete(roomId);
  logEvent({
    source: "command-center",
    event: "control.channel.revoked",
    message: `房间 ${roomId} 的控制授权撤销（${reason}），共注入 ${grant.inputs} 个事件`,
  });
  return true;
}

export function getRoomControlGrant(roomId: string, now = Date.now()): ControlGrant | null {
  const grant = grants.get(roomId);
  if (!grant) return null;
  if (now > grant.expiresAt) {
    revokeRoomControl(roomId, "expired");
    return null;
  }
  return grant;
}

/** 是否本机正在被某个账号控制（状态栏、RPC 查询用）。 */
export function getActiveControlForRoom(roomId: string): ControlGrant | null {
  return getRoomControlGrant(roomId);
}

export function resetControlChannel(): void {
  grants.clear();
  queues.clear();
  auditCounters.clear();
  inputLimiter.reset();
}

/** 供测试注入屏幕尺寸；默认走 PowerShell 查主屏分辨率并缓存 10 分钟。 */
let screenBoundsProvider: (() => Promise<{ width: number; height: number }>) | null = null;
let cachedBounds: { width: number; height: number; at: number } | null = null;
const BOUNDS_TTL_MS = 10 * 60 * 1000;

/**
 * 真正的注入动作。默认是模拟器（Windows 下会起 PowerShell 注入到系统），
 * 测试里替换掉：单测绝不能真的去点用户的鼠标。
 */
let inputSink: (event: InputEvent) => Promise<{ ok: boolean; error?: string }> = simulateInput;

export function setInputSinkForTest(
  sink: ((event: InputEvent) => Promise<{ ok: boolean; error?: string }>) | null,
): void {
  inputSink = sink ?? simulateInput;
}

export function setInputRateLimitForTest(policy: { capacity: number; refillPerSecond: number }): void {
  inputLimiter.configure(policy);
}

export function setScreenBoundsProviderForTest(
  provider: (() => Promise<{ width: number; height: number }>) | null,
): void {
  screenBoundsProvider = provider;
  cachedBounds = null;
}

async function defaultScreenBounds(): Promise<{ width: number; height: number }> {
  if (cachedBounds && Date.now() - cachedBounds.at < BOUNDS_TTL_MS) {
    return { width: cachedBounds.width, height: cachedBounds.height };
  }
  const script =
    "Add-Type -AssemblyName System.Windows.Forms; " +
    "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; \"$($b.Width)x$($b.Height)\"";
  const encoded = Buffer.from(script, "utf16le").toString("base64");
  try {
    const proc = spawn(
      ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
      { stdout: "pipe", stderr: "ignore", stdin: "ignore" },
    );
    const text = await new Response(proc.stdout).text();
    await proc.exited;
    const m = /(\d+)x(\d+)/.exec(text.trim());
    if (m) {
      cachedBounds = { width: Number(m[1]), height: Number(m[2]), at: Date.now() };
      return { width: cachedBounds.width, height: cachedBounds.height };
    }
  } catch {
    // 查不到就退回常见分辨率：坐标换算仍可用，只是不精确。
  }
  return { width: 1920, height: 1080 };
}

async function screenBounds(): Promise<{ width: number; height: number }> {
  return screenBoundsProvider ? screenBoundsProvider() : defaultScreenBounds();
}

const BUTTONS = new Set(["left", "right", "middle"]);
const MODIFIERS = new Set(["ctrl", "control", "alt", "shift", "meta", "win", "cmd", "command"]);

function finiteNumber(v: unknown): number | null {
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/**
 * 把线上来的原始事件校验、换算成模拟器认识的事件。
 *
 * 坐标支持两种写法：归一化 `nx/ny`（0..1，界面用这个，不依赖被控端分辨率）
 * 或绝对像素 `x/y`。两者都会被夹到屏幕范围内，越界不是错误（拖到边缘外很常见），
 * 但不合法的类型 / 按钮 / 超长文本一律拒掉。
 */
export async function parseRemoteInput(
  raw: unknown,
): Promise<{ ok: true; event: InputEvent } | { ok: false; error: string }> {
  if (!raw || typeof raw !== "object") return { ok: false, error: "输入事件格式不正确" };
  const e = raw as Record<string, unknown>;
  const type = String(e.type ?? "");
  const bounds = type.startsWith("mouse") ? await screenBounds() : { width: 0, height: 0 };
  const clampX = (v: number) => Math.max(0, Math.min(bounds.width - 1, Math.round(v)));
  const clampY = (v: number) => Math.max(0, Math.min(bounds.height - 1, Math.round(v)));

  const point = (): { x: number; y: number } | null => {
    const nx = finiteNumber(e.nx);
    const ny = finiteNumber(e.ny);
    if (nx !== null && ny !== null && nx >= 0 && nx <= 1 && ny >= 0 && ny <= 1) {
      return { x: clampX(nx * bounds.width), y: clampY(ny * bounds.height) };
    }
    const x = finiteNumber(e.x);
    const y = finiteNumber(e.y);
    if (x === null || y === null) return null;
    return { x: clampX(x), y: clampY(y) };
  };

  switch (type) {
    case "mouse-move": {
      const p = point();
      if (!p) return { ok: false, error: "鼠标移动缺少坐标" };
      return { ok: true, event: { type: "mouse-move", x: p.x, y: p.y } };
    }
    case "mouse-click": {
      const p = point();
      if (!p) return { ok: false, error: "鼠标点击缺少坐标" };
      const button = String(e.button ?? "left") as "left" | "right" | "middle";
      if (!BUTTONS.has(button)) return { ok: false, error: `不支持的鼠标键：${button}` };
      return {
        ok: true,
        event: { type: "mouse-click", x: p.x, y: p.y, button, doubleClick: e.doubleClick === true },
      };
    }
    case "mouse-scroll": {
      const p = point();
      if (!p) return { ok: false, error: "滚轮缺少坐标" };
      const rawDelta = finiteNumber(e.deltaY);
      if (rawDelta === null || rawDelta === 0) return { ok: false, error: "滚轮增量为空" };
      const deltaY = Math.max(-50, Math.min(50, Math.trunc(rawDelta)));
      return {
        ok: true,
        event: { type: "mouse-scroll", x: p.x, y: p.y, deltaX: 0, deltaY },
      };
    }
    case "key-press": {
      const key = typeof e.key === "string" ? e.key.trim() : "";
      if (!key || key.length > 32) return { ok: false, error: "按键名不合法" };
      const mods = Array.isArray(e.modifiers)
        ? e.modifiers.map((m) => String(m).toLowerCase()).filter((m) => MODIFIERS.has(m))
        : [];
      return { ok: true, event: { type: "key-press", key, modifiers: mods } };
    }
    case "key-type": {
      const text = typeof e.text === "string" ? e.text : "";
      if (!text) return { ok: true, event: { type: "key-type", text: "" } };
      if (text.length > 2000) return { ok: false, error: "键入文本过长（上限 2000 字符）" };
      return { ok: true, event: { type: "key-type", text } };
    }
    default:
      return { ok: false, error: `不支持的输入类型：${type || "(空)"}` };
  }
}

function enqueue(roomId: string, task: () => Promise<void>): void {
  const prev = queues.get(roomId) ?? Promise.resolve();
  const next = prev.then(task).catch(() => {});
  queues.set(roomId, next);
}

/**
 * 执行一条来自指挥端的输入事件。
 *
 * `fromAccountId` 必须是授权记录里的指挥端账号；本机界面连接（没有组织身份）用本机账号。
 */
export async function applyRemoteInput(input: {
  roomId: string;
  fromAccountId: string;
  raw: unknown;
}): Promise<ApplyInputResult> {
  const grant = getRoomControlGrant(input.roomId);
  if (!grant) return { ok: false, code: "not_granted", error: "该房间没有未过期的控制授权" };
  // 空账号的授权视同无效：宁可拒掉，也不能让"没记下是谁"变成谁都能发。
  if (!grant.controllerAccountId || grant.controllerAccountId !== input.fromAccountId) {
    return { ok: false, code: "not_controller", error: "当前账号不是该房间被授权的控制方" };
  }

  const parsed = await parseRemoteInput(input.raw);
  if (!parsed.ok) return { ok: false, code: "bad_event", error: parsed.error };

  const rate = inputLimiter.take(input.roomId);
  if (!rate.ok) return { ok: false, code: "too_fast", error: "输入事件过于频繁" };

  // 先计数再排队：审计的数字要覆盖"已经接受"的事件，而不是只算执行完的。
  grant.inputs += 1;
  grant.lastInputAt = Date.now();
  const summary = auditInputEvent(parsed.event as unknown as { type: string });
  const counter = (auditCounters.get(input.roomId) ?? 0) + 1;
  auditCounters.set(input.roomId, counter);
  const highValue = parsed.event.type !== "mouse-move" && parsed.event.type !== "mouse-scroll";
  if (highValue || counter % MOVE_AUDIT_EVERY === 0) {
    writeAuditLog(
      grant.sessionId ?? input.roomId,
      grant.controllerAccountId,
      grant.controlleeAccountId,
      `control.input.${parsed.event.type}`,
      summary,
    );
  }

  enqueue(input.roomId, async () => {
    // 排队期间可能被撤销：执行前再确认一次，撤销后不再落任何输入。
    if (!getRoomControlGrant(input.roomId)) return;
    const result = await inputSink(parsed.event);
    if (!result.ok) {
      logEvent({
        source: "command-center",
        level: "warn",
        event: "control.input.failed",
        message: `输入注入失败（${parsed.event.type}）：${result.error ?? "未知错误"}`,
        detail: { roomId: input.roomId },
      });
    }
  });

  return { ok: true, applied: grant.inputs };
}

/** 状态查询：界面状态栏与 RPC 用。 */
export function controlChannelStatus(roomId: string): {
  active: boolean;
  controllerAccountId?: string;
  controlleeAccountId?: string;
  expiresAt?: number;
  inputs?: number;
  lastInputAt?: number | null;
} {
  const grant = getRoomControlGrant(roomId);
  if (!grant) return { active: false };
  return {
    active: true,
    controllerAccountId: grant.controllerAccountId,
    controlleeAccountId: grant.controlleeAccountId,
    expiresAt: grant.expiresAt,
    inputs: grant.inputs,
    lastInputAt: grant.lastInputAt,
  };
}
