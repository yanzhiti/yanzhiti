import { afterAll, beforeAll, beforeEach, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { bytesToBase64url } from "../shared/vip";
import {
  ACTIVATION_PRODUCT,
  ACTIVATION_PUB_B64URL,
  getActivationSnapshot,
  initActivation,
  pollStatusOnce,
  readPersistedActivation,
  requestActivation,
  resetActivationForTest,
  setActivationPublicKeyForTest,
  verifyActivationCode,
  verifyActivationCodeWithKey,
  writePersistedActivation,
  type PersistedActivation,
} from "./activation";

/**
 * 网络激活模块测试。
 *
 * 覆盖四块：
 *   1. 状态信封（HMAC）的写读往返与防篡改（payload 被改 → 三重校验降级全新状态）；
 *   2. 激活码 Ed25519 验签：注入测试密钥对跑真签名（正确 / 篡改 / 错机 / 坏格式）；
 *   3. 申请全链路（mock fetch）：pending → 轮询 approved（真激活码）→ 解锁 + 落盘；
 *      denied 终止；伪造激活码拒绝解锁；
 *   4. 重启恢复（initActivation 复验激活码）与撤销降级。
 *
 * 数据目录沿用 llama-engine.test.ts 的「保存 → 覆盖 → 还原」隔离法。
 */

const savedDataDir = process.env.YANZHITI_DATA_DIR;
let dataDir = "";

beforeAll(() => {
  dataDir = mkdtempSync(join(tmpdir(), "yanzhiti-activation-test-"));
  process.env.YANZHITI_DATA_DIR = dataDir;
});

afterAll(() => {
  resetActivationForTest();
  globalThis.fetch = originalFetch;
  if (savedDataDir === undefined) delete process.env.YANZHITI_DATA_DIR;
  else process.env.YANZHITI_DATA_DIR = savedDataDir;
});

// ---------------------------------------------------------------------------
// fetch mock（激活服务器没有本地实例，全走替换）
// ---------------------------------------------------------------------------

const originalFetch = globalThis.fetch;
const fetchCalls: { url: string; init?: RequestInit }[] = [];
type FetchResponder = (url: string, init?: RequestInit) => Response;
let fetchResponder: FetchResponder = () => new Response("{}", { status: 200 });

beforeEach(() => {
  resetActivationForTest();
  // 上一个用例可能落盘了 approved 信封：不清掉的话，requestActivation 的自动
  // initActivation 会读到它并走「已激活」早退分支，用例间就串味了。
  const stateFile = join(dataDir, "activation_state.json");
  if (existsSync(stateFile)) unlinkSync(stateFile);
  fetchCalls.length = 0;
  fetchResponder = () => new Response("{}", { status: 200 });
  globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.href
          : String((input as { url?: string })?.url ?? input);
    fetchCalls.push({ url, init });
    return fetchResponder(url, init);
  }) as typeof fetch;
});

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

/** 与服务端 _encode_expires 一致：hex(salt(4B) || (expires_at ^ MAGIC ^ salt))，0 = 永久。 */
const EXPIRES_XOR_MAGIC = 0x59414e5a;
function encodeExpiresHex(expiresAt: number): string {
  const salt = BigInt(Math.floor(Math.random() * 0xffffffff));
  const value =
    (salt << 32n) | ((BigInt(expiresAt) ^ BigInt(EXPIRES_XOR_MAGIC) ^ salt) & 0xffffffffn);
  return value.toString(16).padStart(16, "0");
}

/** 生成测试 Ed25519 密钥对并注入验签公钥；返回签发函数与公钥（恢复测试复位后要重新注入）。 */
async function makeSigner(): Promise<{
  sign: (hwfp: string, nonce: string, expiresAt?: number | null) => Promise<string>;
  pubB64Url: string;
}> {
  const kp = (await crypto.subtle.generateKey({ name: "Ed25519" }, true, [
    "sign",
    "verify",
  ])) as CryptoKeyPair;
  const pubRaw = new Uint8Array(await crypto.subtle.exportKey("raw", kp.publicKey));
  const pubB64Url = bytesToBase64url(pubRaw);
  setActivationPublicKeyForTest(pubB64Url);
  // 按服务端 V1.2.4 格式签发：签名消息 = 前 5 段完整字符串（含 YZT1 前缀）。
  const sign = async (hwfp: string, nonce: string, expiresAt: number | null = null) => {
    if (nonce.includes("-"))
      throw new Error("nonce 含 '-' 会把激活码多切一段（服务端 nonce 是纯 hex）");
    const expiresHex = encodeExpiresHex(expiresAt ?? 0);
    const prefix = `YZT1-${ACTIVATION_PRODUCT}-${hwfp}-${nonce}-${expiresHex}`;
    const message = new TextEncoder().encode(prefix);
    const sig = new Uint8Array(await crypto.subtle.sign("Ed25519", kp.privateKey, message));
    return `${prefix}-${bytesToBase64url(sig)}`;
  };
  return { sign, pubB64Url };
}

/** mock 一条 request 提交（pending），后续 /status 轮询按序取响应。 */
function mockStatusSequence(responses: unknown[]): void {
  let statusCalls = 0;
  fetchResponder = (url) => {
    if (url.endsWith("/api/activate/request")) {
      return jsonResponse({ ok: true, request_id: "req-1", status: "pending", message: null });
    }
    if (url.includes("/api/activate/status")) {
      const next = responses[Math.min(statusCalls, responses.length - 1)]!;
      statusCalls += 1;
      return jsonResponse(next);
    }
    // check-revoked：默认未撤销。
    return jsonResponse({ ok: true, revoked: false });
  };
}

async function flushAsync(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 20));
}

// ---------------------------------------------------------------------------
// 1. 状态信封
// ---------------------------------------------------------------------------

function approvedState(overrides?: Partial<PersistedActivation>): PersistedActivation {
  return {
    product: ACTIVATION_PRODUCT,
    hwfp: getActivationSnapshot().hwfp,
    machineName: "TEST-MACHINE",
    requestId: "req-1",
    activationCode: `YZT1-YANZHITI-${"a".repeat(64)}-deadbeefdeadbeef-0000000000000000-sig`,
    status: "approved",
    approvedAt: new Date().toISOString(),
    lastRevokedCheckAt: null,
    revokedReason: null,
    expiresAt: null,
    maxServerTime: null,
    ...overrides,
  };
}

test("状态信封：写入后读取原样返回（HMAC 往返）", () => {
  const state = approvedState();
  writePersistedActivation(state);
  expect(readPersistedActivation()).toEqual(state);
});

test("状态信封：payload 被篡改 → 三重校验失败，降级为全新状态并覆盖落盘", () => {
  writePersistedActivation(approvedState());
  const file = join(dataDir, "activation_state.json");
  const envelope = JSON.parse(readFileSync(file, "utf8")) as { signature: string; payload: string };
  const payload = JSON.parse(envelope.payload) as Record<string, unknown>;
  // 模拟攻击者改码自抬：字段仍合法，但没重算签名 → HMAC 必不过。
  payload.activationCode = "YZT-YANZHITI-forged-code";
  envelope.payload = JSON.stringify(payload);
  writeFileSync(file, JSON.stringify(envelope), "utf8");

  const read = readPersistedActivation();
  expect(read.status).toBe("none");
  expect(read.activationCode).toBeNull();
  // 降级结果同时写回文件（下次读取直接是干净状态）。
  expect(readPersistedActivation().status).toBe("none");
});

// ---------------------------------------------------------------------------
// 2. 激活码验签
// ---------------------------------------------------------------------------

test("激活码验签：正确签名通过（永久 / 时限）；篡改 / 错机 / 过期段 / 坏格式 / 旧前缀拒绝", async () => {
  const { sign } = await makeSigner();
  const hwfp = "a".repeat(64);
  const future = Math.floor(Date.now() / 1000) + 3600;

  // 永久码（expiresAt 解码为 0 → null）。
  const perm = await sign(hwfp, "deadbeefdeadbeef");
  const permResult = await verifyActivationCode(perm, { product: ACTIVATION_PRODUCT, hwfp });
  expect(permResult.valid).toBe(true);
  expect(permResult.expiresAt).toBeNull();

  // 时限码：expiresAt 正确解码。
  const timed = await sign(hwfp, "deadbeefdeadbeef", future);
  const timedResult = await verifyActivationCode(timed, { product: ACTIVATION_PRODUCT, hwfp });
  expect(timedResult.valid).toBe(true);
  expect(timedResult.expiresAt).toBe(future);

  expect(
    (
      await verifyActivationCodeWithKey(ACTIVATION_PUB_B64URL, perm, {
        product: ACTIVATION_PRODUCT,
        hwfp,
      })
    ).valid,
  ).toBe(false); // 生产公钥验不了测试密钥签的码

  // 篡改 nonce（签名消息变化）。
  expect(
    (
      await verifyActivationCode(perm.replace("deadbeefdeadbeef", "deadbeefdeadbeee"), {
        product: ACTIVATION_PRODUCT,
        hwfp,
      })
    ).valid,
  ).toBe(false);
  // 错误机器。
  expect(
    (await verifyActivationCode(perm, { product: ACTIVATION_PRODUCT, hwfp: "b".repeat(64) })).valid,
  ).toBe(false);
  // 错误产品。
  expect((await verifyActivationCode(perm, { product: "OTHER", hwfp })).valid).toBe(false);
  // 坏格式。
  expect((await verifyActivationCode("garbage", { product: ACTIVATION_PRODUCT, hwfp })).valid).toBe(
    false,
  );
  expect(
    (
      await verifyActivationCode(`YZT1-${ACTIVATION_PRODUCT}-${hwfp}-deadbeefdeadbeef`, {
        product: ACTIVATION_PRODUCT,
        hwfp,
      })
    ).valid,
  ).toBe(false);
  // expires_hex 段不是 16 位 hex。
  expect(
    (
      await verifyActivationCode(`YZT1-${ACTIVATION_PRODUCT}-${hwfp}-deadbeefdeadbeef-zzzz-AAAA`, {
        product: ACTIVATION_PRODUCT,
        hwfp,
      })
    ).valid,
  ).toBe(false);
  // 旧 5 段格式（YZT- 前缀）已被服务端淘汰：按版本分发直接拒绝。
  expect(
    (
      await verifyActivationCode(`YZT-${ACTIVATION_PRODUCT}-${hwfp}-deadbeefdeadbeef-AAAA`, {
        product: ACTIVATION_PRODUCT,
        hwfp,
      })
    ).valid,
  ).toBe(false);
});

// ---------------------------------------------------------------------------
// 3. 申请全链路
// ---------------------------------------------------------------------------

test("申请流程：pending → 轮询 approved（真激活码）→ 解锁并落盘", async () => {
  const { sign } = await makeSigner();
  const hwfp = getActivationSnapshot().hwfp;
  const code = await sign(hwfp, "pollnonce01");
  mockStatusSequence([
    { ok: true, status: "pending", activation_code: null, admin_note: null },
    { ok: true, status: "approved", activation_code: code, admin_note: null },
  ]);

  // 提交：带授权编号与申请人；申请人前后空格会被 trim。
  const snap = await requestActivation({ licenseId: "LIC-1", note: "  测试申请  " });
  expect(snap.status).toBe("pending");
  expect(snap.activated).toBe(false);
  const req = fetchCalls.find((c) => c.url.endsWith("/api/activate/request"))!;
  const body = JSON.parse(String(req.init?.body)) as Record<string, unknown>;
  expect(body.product).toBe(ACTIVATION_PRODUCT);
  expect(body.hwfp).toBe(hwfp);
  expect(body.license_id).toBe("LIC-1");
  expect(body.note).toBe("测试申请");

  // 第一轮轮询：pending，未解锁。
  await pollStatusOnce();
  expect(getActivationSnapshot().status).toBe("pending");
  expect(getActivationSnapshot().activated).toBe(false);

  // 第二轮轮询：approved + 合法激活码 → 解锁 + 落盘。
  await pollStatusOnce();
  await flushAsync(); // 撤销复查是 fire-and-forget，让它落地
  expect(getActivationSnapshot().activated).toBe(true);
  expect(getActivationSnapshot().status).toBe("approved");
  expect(readPersistedActivation().status).toBe("approved");
  expect(readPersistedActivation().activationCode).toBe(code);

  // approved 后轮询已停止：sessionRequestId 清空，再调 pollStatusOnce 不发请求。
  const statusCallsAfter = fetchCalls.filter((c) => c.url.includes("/api/activate/status")).length;
  await pollStatusOnce();
  expect(fetchCalls.filter((c) => c.url.includes("/api/activate/status")).length).toBe(
    statusCallsAfter,
  );
});

test("申请流程：denied 终止并带出管理员备注", async () => {
  mockStatusSequence([
    { ok: true, status: "denied", activation_code: null, admin_note: "授权编号无效" },
  ]);
  await requestActivation({ note: "测试申请人" });
  await pollStatusOnce();
  const snap = getActivationSnapshot();
  expect(snap.status).toBe("denied");
  expect(snap.message).toBe("授权编号无效");
  expect(snap.activated).toBe(false);
  expect(readPersistedActivation().status).toBe("none");
});

test("伪造激活码：服务器声称 approved 但验签失败 → 拒绝解锁、不落盘", async () => {
  // 不注入公钥：用内嵌生产公钥验一份测试拼出来的假码，必失败。
  fetchResponder = (url) => {
    if (url.endsWith("/api/activate/request")) {
      return jsonResponse({
        ok: true,
        request_id: "req-2",
        status: "approved",
        activation_code: `YZT1-${ACTIVATION_PRODUCT}-${"c".repeat(64)}-deadbeefdeadbeef-0000000000000000-AAAA`,
      });
    }
    return jsonResponse({ ok: true, revoked: false });
  };
  const snap = await requestActivation({ note: "测试申请人" });
  expect(snap.activated).toBe(false);
  expect(snap.status).toBe("error");
  expect(readPersistedActivation().status).toBe("none");
});

test("缺少申请人（用户备注）：拒绝发送申请，不发请求且状态置 error", async () => {
  const snap = await requestActivation();
  expect(snap.status).toBe("error");
  expect(snap.activated).toBe(false);
  expect(snap.message).toContain("申请人");
  expect(fetchCalls.filter((c) => c.url.endsWith("/api/activate/request")).length).toBe(0);
});

// ---------------------------------------------------------------------------
// 4. 重启恢复与撤销
// ---------------------------------------------------------------------------

test("重启恢复：内存复位（保留状态文件）后 initActivation 重新加载并复验激活码", async () => {
  const { sign, pubB64Url } = await makeSigner();
  const hwfp = getActivationSnapshot().hwfp;
  const code = await sign(hwfp, "restartnc01");
  mockStatusSequence([{ ok: true, status: "approved", activation_code: code, admin_note: null }]);
  await requestActivation({ note: "测试申请人" });
  await pollStatusOnce();
  await flushAsync();
  expect(getActivationSnapshot().activated).toBe(true);

  // 模拟重启：清内存（不删文件）→ initActivation 走三重校验 + 激活码复验。
  // 复位会把测试公钥也清掉，复验前得重新注入（等价于真实进程里内嵌的那把）。
  resetActivationForTest();
  setActivationPublicKeyForTest(pubB64Url);
  initActivation();
  await flushAsync();
  expect(getActivationSnapshot().activated).toBe(true);
  expect(getActivationSnapshot().status).toBe("approved");
});

test("撤销复查：服务器撤销 → 本地降级 revoked 并落盘", async () => {
  const { sign } = await makeSigner();
  const hwfp = getActivationSnapshot().hwfp;
  const code = await sign(hwfp, "revokenonc01");
  fetchResponder = (url) => {
    if (url.endsWith("/api/activate/request")) {
      return jsonResponse({ ok: true, request_id: "req-3", status: "approved" });
    }
    if (url.includes("/api/activate/status")) {
      return jsonResponse({ ok: true, status: "approved", activation_code: code });
    }
    // 提交即 approved（先回 pending 单）→ 轮询拿到码落盘 → 立即触发的撤销复查返回已撤销。
    return jsonResponse({ ok: true, revoked: true, reason: "授权转让" });
  };
  await requestActivation({ note: "测试申请人" });
  await pollStatusOnce();
  await flushAsync(); // 等 approved 落盘 + 撤销复查回包
  const snap = getActivationSnapshot();
  expect(snap.activated).toBe(false);
  expect(snap.status).toBe("revoked");
  expect(snap.message).toBe("授权转让");
  expect(readPersistedActivation().status).toBe("revoked");
  expect(readPersistedActivation().revokedReason).toBe("授权转让");
});

// ---------------------------------------------------------------------------
// 5. 时限激活码与防时钟回拨（服务端 V1.2.4 expires_hex 语义）
// ---------------------------------------------------------------------------

test("时限激活码：已过期的码拒绝解锁并提示续期，不落盘", async () => {
  const { sign } = await makeSigner();
  const hwfp = getActivationSnapshot().hwfp;
  const past = Math.floor(Date.now() / 1000) - 60;
  const expiredCode = await sign(hwfp, "expirednon00", past);
  mockStatusSequence([
    { ok: true, status: "approved", activation_code: expiredCode, admin_note: null },
  ]);
  await requestActivation({ note: "测试申请人" });
  await pollStatusOnce();
  const snap = getActivationSnapshot();
  expect(snap.activated).toBe(false);
  expect(snap.status).toBe("error");
  expect(snap.message).toBe("激活码已过期，请联系管理员重新签发");
  expect(readPersistedActivation().status).toBe("none");
});

test("到期动态降级：未到期正常；越过 expiresAt 后快照变 expired，重新申请可续期", async () => {
  const { sign, pubB64Url } = await makeSigner();
  const hwfp = getActivationSnapshot().hwfp;
  const future = Math.floor(Date.now() / 1000) + 60;
  const code = await sign(hwfp, "timednonce0000", future);
  mockStatusSequence([{ ok: true, status: "approved", activation_code: code, admin_note: null }]);
  await requestActivation({ note: "测试申请人" });
  await pollStatusOnce();
  await flushAsync();
  expect(getActivationSnapshot().activated).toBe(true);
  expect(getActivationSnapshot().status).toBe("approved");
  expect(readPersistedActivation().expiresAt).toBe(future);

  // 模拟时间流逝：把落盘的 expiresAt 改到过去（信封 HMAC 重算，合法覆盖）。
  writePersistedActivation({ ...readPersistedActivation(), expiresAt: future - 120 });

  // 模拟重启：复验能过（码本身合法），但快照动态判定为 expired。
  resetActivationForTest();
  setActivationPublicKeyForTest(pubB64Url);
  initActivation();
  await flushAsync();
  expect(getActivationSnapshot().activated).toBe(false);
  expect(getActivationSnapshot().status).toBe("expired");

  // 过期后重新申请不被"已激活"早退拦截：新码签发后即续期。
  const renewed = await sign(hwfp, "renewnonce0000", Math.floor(Date.now() / 1000) + 3600);
  mockStatusSequence([
    { ok: true, status: "approved", activation_code: renewed, admin_note: null },
  ]);
  await requestActivation({ note: "测试申请人" });
  await pollStatusOnce();
  await flushAsync();
  expect(getActivationSnapshot().activated).toBe(true);
  expect(getActivationSnapshot().status).toBe("approved");
  expect(readPersistedActivation().expiresAt).toBeGreaterThan(Math.floor(Date.now() / 1000));
});

test("防时钟回拨：check-revoked 的 server_time 参与过期判定，回拨系统时钟绕不过到期", async () => {
  const { sign } = await makeSigner();
  const hwfp = getActivationSnapshot().hwfp;
  const expires = Math.floor(Date.now() / 1000) + 300; // 系统时间上还没到期
  const code = await sign(hwfp, "clocknonce0000", expires);
  fetchResponder = (url) => {
    if (url.endsWith("/api/activate/request")) {
      return jsonResponse({ ok: true, request_id: "req-4", status: "approved" });
    }
    if (url.includes("/api/activate/status")) {
      return jsonResponse({ ok: true, status: "approved", activation_code: code });
    }
    // 撤销复查：未撤销，但服务器时间已越过到期点。
    return jsonResponse({ ok: true, revoked: false, server_time: expires + 10 });
  };
  await requestActivation({ note: "测试申请人" });
  await pollStatusOnce();
  await flushAsync();
  const snap = getActivationSnapshot();
  expect(snap.activated).toBe(false);
  expect(snap.status).toBe("expired");
  expect(readPersistedActivation().maxServerTime).toBe(expires + 10);
});
