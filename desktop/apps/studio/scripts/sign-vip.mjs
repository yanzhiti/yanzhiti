/**
 * VIP 名单签名工具（Ed25519）。
 *
 * 私钥只在**这台签名机**本地（`.vip-key.json`），**绝不**进仓库、绝不进打包产物。
 * App 只内嵌公钥（见 src/shared/vip.ts 的 VIP_PUBLIC_JWK），验签名单、拒绝任何篡改。
 *
 * 用法（在 apps/studio 下用 node 或 bun 跑）：
 *   node scripts/sign-vip.mjs genkey              # 生成 keypair（首次）
 *   node scripts/sign-vip.mjs sign                 # 签 machines.source.json -> machines.json
 *   node scripts/sign-vip.mjs sign in.json out.json
 *
 * 部署：把生成的 machines.json 放到 https://xingzier.com/vip/machines.json
 *       （标准 443 静态托管，零后端）。App 启动 / 输入 /vip / 设置页「检查授权」时拉取。
 */
import { generateKeyPairSync, createPrivateKey, sign as edSign } from "node:crypto";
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

function genkey() {
  const { privateKey, publicKey } = generateKeyPairSync("ed25519");
  const privJwk = privateKey.export({ format: "jwk" });
  const pubJwk = publicKey.export({ format: "jwk" });
  writeFileSync(
    KEY_FILE,
    JSON.stringify({ privateJwk: privJwk, publicJwk: pubJwk }, null, 2) + "\n",
  );
  console.log("Wrote", KEY_FILE);
  console.log("Public x =", pubJwk.x);
  console.log(">> 把上面的 x 填进 src/shared/vip.ts 的 VIP_PUBLIC_JWK.x（首次生成后要做一次）");
}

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

  // 待签名负载 = 名单里除 sign 外的部分，确定性序列化。
  const payload = canonicalize({
    schema: source.schema,
    updatedAt: source.updatedAt,
    machines: source.machines,
  });
  const sig = edSign(null, Buffer.from(payload, "utf8"), privateKey);
  const signed = { ...source, sign: bytesToBase64(sig) };
  writeFileSync(outPath, JSON.stringify(signed, null, 2) + "\n");
  console.log("Signed", source.machines.length, "machine(s) ->", outPath);
  console.log("updatedAt =", signed.updatedAt);
}

const cmd = process.argv[2];
if (cmd === "genkey") {
  genkey();
} else if (cmd === "sign") {
  await sign(process.argv[3], process.argv[4] || OUT_FILE);
} else {
  console.log("用法:");
  console.log("  node scripts/sign-vip.mjs genkey");
  console.log("  node scripts/sign-vip.mjs sign [in.json] [out.json]");
}
