/**
 * VIP 自助申请 —— 开发者端签发工具（Ed25519）。
 *
 * 私钥只在**这台签名机**本地（`.vip-key.json`），**绝不**进仓库、绝不进打包产物。
 * 用户端 App 生成的「申请码」= 本机设备私钥对「计算机名 + 硬件指纹 + 档位 + 联系方式」的签名。
 * 本脚本用申请码里的**设备公钥**验签，确认申请方确实控制那台机器，再把记录写进
 * `machines.source.json`、重签 `machines.json`，开发者拿去重新部署即可。
 *
 * 用法（在 apps/studio 下用 node 或 bun 跑）：
 *   node scripts/approve-vip.mjs verify <申请码或文件路径>          # 只看申请内容 + 验签结果，不签发
 *   node scripts/approve-vip.mjs approve <申请码或文件路径> [--tier vip|trial|owner] [--days 365] [--note "微信 xxx"]
 *
 * 例：
 *   node scripts/approve-vip.mjs approve code.txt --tier vip --days 365 --note "微信 lml"
 *   → 写 machines.source.json、重签 machines.json，输出「现在把 machines.json 传到 xingzier.com/vip/」
 */
import { createPublicKey, verify as edVerify, createPrivateKey, sign as edSign } from "node:crypto";
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const __dirname = dirname(fileURLToPath(import.meta.url));
const KEY_FILE = join(__dirname, ".vip-key.json");
const SOURCE_FILE = join(__dirname, "machines.source.json");
const OUT_FILE = join(__dirname, "machines.json");

/** 与 src/shared/vip.ts 的 canonicalize 完全一致：递归按 key 排序、无空格。 */
function canonicalize(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonicalize).join(",") + "]";
  const keys = Object.keys(value).sort();
  const parts = keys.map((k) => JSON.stringify(k) + ":" + canonicalize(value[k]));
  return "{" + parts.join(",") + "}";
}

function bytesToBase64(bytes) {
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}

/** 解码申请码：可能是文件（内含码）或直接粘贴的码。 */
function parseCode(input) {
  if (!input) {
    console.error("缺少申请码（或文件路径）");
    process.exit(1);
  }
  let code = input;
  if (existsSync(input)) code = readFileSync(input, "utf8");
  code = code.trim();
  // 兼容用户从聊天里整段复制：抓取其中的 base64url 串（至少含一个 - 或 _ 或长度够长）。
  const m = code.match(/[A-Za-z0-9_-]{40,}={0,2}/);
  if (m) code = m[0];
  let buf;
  try {
    buf = Buffer.from(code, "base64url");
    if (!buf.length || buf[0] !== 0x7b /* { */) buf = Buffer.from(code, "base64");
  } catch {
    buf = Buffer.from(code, "base64");
  }
  try {
    return JSON.parse(buf.toString("utf8"));
  } catch (e) {
    console.error("申请码无法解析（不是合法的 JSON）：", e.message);
    process.exit(1);
  }
}

/** 重建待验签字节：与 src/shared/vip.ts 的 applicationPayload 完全一致。 */
function appPayload(env) {
  const obj = {
    schema: env.schema,
    machineName: env.machineName,
    machineId: env.machineId,
    tier: env.tier,
    contact: env.contact,
    requestedAt: env.requestedAt,
    nonce: env.nonce,
  };
  if (env.note != null) obj.note = env.note;
  return canonicalize(obj);
}

/** 用申请码里的设备公钥验签。 */
function verifyEnv(env) {
  if (env.schema !== 1 || !env.devicePub || !env.sig) return false;
  try {
    const pub = createPublicKey({
      key: { kty: "OKP", crv: "Ed25519", x: env.devicePub },
      format: "jwk",
    });
    return edVerify(
      null,
      Buffer.from(appPayload(env), "utf8"),
      pub,
      Buffer.from(env.sig, "base64url"),
    );
  } catch {
    return false;
  }
}

/** 重签名单（与 sign-vip.mjs 同 logic）。 */
function sign(sourcePath = SOURCE_FILE, outPath = OUT_FILE) {
  if (!existsSync(KEY_FILE)) {
    console.error("缺少私钥", KEY_FILE, "—— 先跑 `sign-vip.mjs genkey`");
    process.exit(1);
  }
  if (!existsSync(sourcePath)) {
    console.error("缺少名单源文件", sourcePath);
    process.exit(1);
  }
  const key = JSON.parse(readFileSync(KEY_FILE, "utf8"));
  const privateKey = createPrivateKey({ key: key.privateJwk, format: "jwk" });
  const source = JSON.parse(readFileSync(sourcePath, "utf8"));
  if (source.sign) delete source.sign;
  source.schema = 2;
  if (!source.updatedAt) source.updatedAt = new Date().toISOString();
  const payload = canonicalize({
    schema: source.schema,
    updatedAt: source.updatedAt,
    machines: source.machines,
  });
  const sig = edSign(null, Buffer.from(payload, "utf8"), privateKey);
  const signed = { ...source, sign: bytesToBase64(sig) };
  writeFileSync(outPath, JSON.stringify(signed, null, 2) + "\n");
  return signed;
}

function parseOpts(args) {
  const opts = { tier: undefined, days: undefined, note: undefined };
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "--tier") opts.tier = args[++i];
    else if (args[i] === "--days") opts.days = Number(args[++i]);
    else if (args[i] === "--note") opts.note = args[++i];
  }
  return opts;
}

const [cmd, arg, ...rest] = process.argv.slice(2);

if (cmd === "verify") {
  const env = parseCode(arg);
  const ok = verifyEnv(env);
  console.log("签名有效:", ok);
  console.log("计算机名:", env.machineName);
  console.log("硬件指纹:", env.machineId);
  console.log("期望档位:", env.tier);
  console.log("联系方式:", env.contact);
  if (env.note != null) console.log("备注:", env.note);
  console.log("申请时间:", new Date(env.requestedAt).toISOString());
  process.exit(ok ? 0 : 1);
} else if (cmd === "approve") {
  const env = parseCode(arg);
  if (!verifyEnv(env)) {
    console.error("✗ 申请码签名无效 —— 拒绝签发（可能是伪造或复制损坏）");
    process.exit(1);
  }
  const opts = parseOpts(rest);
  const tier = opts.tier ?? env.tier;
  if (!["owner", "vip", "trial"].includes(tier)) {
    console.error("非法档位 --tier", tier);
    process.exit(1);
  }
  const source = JSON.parse(readFileSync(SOURCE_FILE, "utf8"));
  const dup = source.machines.find(
    (m) => m.machineId && m.machineId.toLowerCase() === String(env.machineId).toLowerCase(),
  );
  if (dup) {
    console.log("⚠ 该硬件指纹已在名单中（", dup.tier, dup.name ?? "", "），跳过重复添加。");
  } else {
    source.machines.push({
      name: env.machineName,
      machineId: env.machineId,
      tier,
      expiresAt: opts.days ? Date.now() + opts.days * 86400000 : null,
      note: opts.note ?? env.contact,
    });
    writeFileSync(SOURCE_FILE, JSON.stringify(source, null, 2) + "\n");
    console.log("✓ 已写入 machines.source.json：", env.machineName, "/", tier);
  }
  const signed = sign();
  console.log("✓ 已重签 machines.json（", signed.machines.length, "台 ）");
  console.log("→ 现在把 machines.json 传到 https://xingzier.com/vip/machines.json 即可生效。");
} else {
  console.log("用法:");
  console.log("  node scripts/approve-vip.mjs verify <申请码或文件路径>");
  console.log(
    '  node scripts/approve-vip.mjs approve <申请码或文件路径> [--tier vip|trial|owner] [--days 365] [--note "微信 xxx"]',
  );
}
