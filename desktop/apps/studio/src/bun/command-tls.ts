/**
 * 局域网 TLS：自签证书 + 本机信任 + 指纹固定。
 *
 * 为什么不是"随便找个证书"：
 * - WebView2（Chromium）不认自签证书，会直接拒绝连接，界面上就是一片空白；
 * - 给它开后门（`--ignore-certificate-errors`）等于对所有站点关掉证书校验，比不加密更糟。
 *
 * 所以这里的做法是标准的"私有 CA 思路"，但只签一张叶子证书：
 * 1. 首次启用时用 openssl 生成 2048 位 RSA 自签证书，SAN 覆盖 127.0.0.1、localhost、
 *    主机名和当前所有网卡 IPv4（换 IP 后会自动重签）；
 * 2. 把证书装进**当前用户**的「受信任的根证书颁发机构」（不需要管理员）；
 *    装完 WebView2 按 Windows 证书链校验就能通过；
 * 3. 同时把证书的 SHA-256 指纹写进配置，便于以后做指纹固定/换证检测。
 *
 * 私钥只留在本机数据目录，权限 0600（POSIX）；不经过任何网络。
 */
import { X509Certificate } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import os from "node:os";
import { join } from "node:path";
import { spawnSync } from "./proc";
import { logEvent } from "./app-log";
import { getDataDir } from "./paths";
import { getSetting, updateSettings } from "./db/settings";
import { spawn } from "./proc";

export const TLS_SETTING_KEY = "COMMAND_SERVER_TLS";

/** 证书目录：<userData>/command-tls/。 */
export function getTlsDir(): string {
  return getDataDir("command-tls");
}

export function getTlsPaths(): { dir: string; certPath: string; keyPath: string; metaPath: string } {
  const dir = getTlsDir();
  return {
    dir,
    certPath: join(dir, "server.crt"),
    keyPath: join(dir, "server.key"),
    metaPath: join(dir, "server.json"),
  };
}

type TlsMeta = { ips: string[]; generatedAt: number; fingerprint: string };

function readMeta(): TlsMeta | null {
  const { metaPath } = getTlsPaths();
  try {
    if (!existsSync(metaPath)) return null;
    const raw = JSON.parse(readFileSync(metaPath, "utf8")) as TlsMeta;
    if (!raw || !Array.isArray(raw.ips)) return null;
    return raw;
  } catch {
    return null;
  }
}

/** 本机所有非回环 IPv4（用于 SAN；换网后少了当前地址就要重签）。 */
export function collectLocalIpv4(): string[] {
  const ips: string[] = [];
  try {
    for (const list of Object.values(os.networkInterfaces())) {
      for (const info of list ?? []) {
        const fam = info.family === "IPv4" || (info.family as unknown) === 4;
        if (fam && !info.internal) ips.push(info.address);
      }
    }
  } catch {
    // 拿不到网卡就只签回环地址，用户仍可手动换证书。
  }
  return [...new Set(ips)];
}

export function buildSubjectAltName(ips: string[], hostname: string): string {
  const entries = ["IP:127.0.0.1", "DNS:localhost"];
  for (const ip of ips) entries.push(`IP:${ip}`);
  if (hostname) entries.push(`DNS:${hostname}`);
  return entries.join(",");
}

/** 找 openssl：环境变量优先，其次 PATH，最后几个常见安装位置。 */
export function findOpenssl(): string | null {
  const env = process.env.YANZHITI_OPENSSL;
  if (env && existsSync(env)) return env;
  const candidates = [
    "C:\\Program Files\\Git\\usr\\bin\\openssl.exe",
    "C:\\Program Files\\OpenSSL-Win64\\bin\\openssl.exe",
    "/usr/bin/openssl",
    "/usr/local/bin/openssl",
  ];
  for (const c of candidates) if (existsSync(c)) return c;
  // PATH 里找：用同步 spawn，免得为了拿一行路径把调用链改成 async。
  try {
    const finder = process.platform === "win32" ? "where" : "which";
    const res = spawnSync([finder, "openssl"], { stdout: "pipe", stderr: "ignore", stdin: "ignore" });
    if (res.exitCode === 0) {
      const text = new TextDecoder().decode(res.stdout).trim();
      if (text) return text.split(/\r?\n/)[0]!;
    }
  } catch {
    // 忽略：交给调用方给出"没装 openssl"的错误。
  }
  return null;
}

/** 证书 SHA-256 指纹（colon 分隔的大写十六进制，与 Windows 证书界面一致）。 */
export function certFingerprint(certPem: string): string {
  const cert = new X509Certificate(certPem);
  return cert.fingerprint256;
}

export function isTlsEnabledBySetting(): boolean {
  return getSetting(TLS_SETTING_KEY) === "1";
}

/**
 * 启动服务时解析 TLS 材质。
 * 只有"设置开启 + 证书和私钥都在"才算启用；缺任何一样都退回 HTTP 并留下原因，
 * 绝不半开（半开等于界面报证书错误、用户以为功能坏了）。
 */
export function resolveTlsForServe(): {
  enabled: boolean;
  cert?: string;
  key?: string;
  error?: string;
} {
  if (!isTlsEnabledBySetting()) return { enabled: false };
  const { certPath, keyPath } = getTlsPaths();
  if (!existsSync(certPath) || !existsSync(keyPath)) {
    return { enabled: false, error: "TLS 已开启但证书文件缺失，已退回 HTTP" };
  }
  try {
    return {
      enabled: true,
      cert: readFileSync(certPath, "utf8"),
      key: readFileSync(keyPath, "utf8"),
    };
  } catch (e) {
    return {
      enabled: false,
      error: `读取证书失败：${e instanceof Error ? e.message : String(e)}`,
    };
  }
}

type GenerateResult =
  | { ok: true; cert: string; key: string; fingerprint: string }
  | { ok: false; error: string };

function runCommand(
  bin: string,
  args: string[],
  options: { env?: Record<string, string> } = {},
): Promise<{ code: number; stdout: string; stderr: string }> {
  return new Promise((resolve) => {
    try {
      const proc = spawn([bin, ...args], {
        stdout: "pipe",
        stderr: "pipe",
        stdin: "ignore",
        ...(options.env ? { env: { ...process.env, ...options.env } } : {}),
      });
      void Promise.all([new Response(proc.stdout).text(), new Response(proc.stderr).text(), proc.exited]).then(
        ([stdout, stderr, code]) => resolve({ code: typeof code === "number" ? code : (proc.exitCode ?? 0), stdout, stderr }),
        () => resolve({ code: -1, stdout: "", stderr: "读取命令输出失败" }),
      );
    } catch (e) {
      resolve({ code: -1, stdout: "", stderr: e instanceof Error ? e.message : String(e) });
    }
  });
}

/** 用 openssl 生成自签证书（覆盖当前所有网卡 IP）。 */
export async function generateSelfSignedCert(options: { dir?: string } = {}): Promise<GenerateResult> {
  const openssl = findOpenssl();
  if (!openssl) {
    return {
      ok: false,
      error: "未找到 openssl（可安装 Git for Windows / OpenSSL，或设置 YANZHITI_OPENSSL 指向可执行文件）",
    };
  }
  const paths = getTlsPaths();
  const dir = options.dir ?? paths.dir;
  const certPath = options.dir ? join(dir, "server.crt") : paths.certPath;
  const keyPath = options.dir ? join(dir, "server.key") : paths.keyPath;
  const metaPath = options.dir ? join(dir, "server.json") : paths.metaPath;
  try {
    mkdirSync(dir, { recursive: true });
  } catch (e) {
    return { ok: false, error: `无法创建证书目录：${e instanceof Error ? e.message : String(e)}` };
  }

  const hostname = os.hostname();
  const ips = collectLocalIpv4();
  const san = buildSubjectAltName(ips, hostname);
  // 不同发行版的 openssl 对默认配置路径的假设不一样（例如 conda 的 openssl 会去找
  // "C:\Program Files\Common Files\ssl/openssl.cnf" 然后直接失败）。这里自带一份最小配置，
  // 同时用 OPENSSL_CONF 指过去，确保任何 openssl 都能跑。
  const confPath = join(dir, "openssl.cnf");
  try {
    writeFileSync(
      confPath,
      [
        "[req]",
        "distinguished_name = dn",
        "prompt = no",
        "[dn]",
        "CN = YANZHITI Command Server",
        "",
      ].join("\n"),
      "utf8",
    );
  } catch (e) {
    return { ok: false, error: `无法写入 openssl 配置：${e instanceof Error ? e.message : String(e)}` };
  }

  const result = await runCommand(
    openssl,
    [
      "req",
      "-x509",
      "-config",
      confPath,
      "-newkey",
      "rsa:2048",
      "-sha256",
      "-nodes",
      "-days",
      "825",
      "-keyout",
      keyPath,
      "-out",
      certPath,
      "-subj",
      "/CN=YANZHITI Command Server",
      "-addext",
      `subjectAltName=${san}`,
    ],
    { env: { OPENSSL_CONF: confPath } },
  );
  if (result.code !== 0 || !existsSync(certPath) || !existsSync(keyPath)) {
    return { ok: false, error: `openssl 生成失败：${result.stderr.trim() || `退出码 ${result.code}`}` };
  }

  let fingerprint = "";
  try {
    fingerprint = certFingerprint(readFileSync(certPath, "utf8"));
  } catch (e) {
    return { ok: false, error: `证书无法解析：${e instanceof Error ? e.message : String(e)}` };
  }

  const meta: TlsMeta = { ips, generatedAt: Date.now(), fingerprint };
  try {
    writeFileSync(metaPath, JSON.stringify(meta, null, 2), "utf8");
  } catch {
    // 元数据写不进去不影响服务，只是换 IP 检测会失效。
  }
  return { ok: true, cert: certPath, key: keyPath, fingerprint };
}

/** 装进当前用户的根证书存储（不需要管理员；WebView2 走 Windows 证书链）。 */
export async function trustCertInCurrentUser(certPath: string, fingerprint: string): Promise<{ ok: boolean; error?: string }> {
  if (process.platform !== "win32") {
    // POSIX 下需要各发行版自己的 trust 命令，这里不猜测：交给用户手动安装。
    return { ok: false, error: "当前系统不支持自动信任证书，请手动把 server.crt 加入系统信任库" };
  }
  const short = fingerprint.replace(/:/g, "").toLowerCase();
  // 已在信任库里就不重复装（certutil 会加重复条目）。
  const check = await runCommand("certutil", ["-user", "-verifystore", "Root", short]);
  if (check.code === 0) return { ok: true };

  // certutil 对 PEM 的支持因版本而异，统一转成 DER 再导入。
  let derPath = certPath;
  try {
    const der = new X509Certificate(readFileSync(certPath, "utf8")).raw;
    derPath = join(getTlsDir(), `${short.slice(0, 16)}.cer`);
    writeFileSync(derPath, der);
  } catch (e) {
    return { ok: false, error: `证书解析失败：${e instanceof Error ? e.message : String(e)}` };
  }

  const added = await runCommand("certutil", ["-user", "-addstore", "Root", derPath]);
  if (added.code !== 0) {
    return { ok: false, error: `证书信任失败：${added.stderr.trim() || added.stdout.trim()}` };
  }
  logEvent({
    source: "command-center",
    event: "tls.cert.trusted",
    message: `已把命令服务证书加入当前用户根证书存储（指纹 ${fingerprint}）`,
  });
  return { ok: true };
}

export async function untrustCertInCurrentUser(fingerprint: string): Promise<void> {
  if (process.platform !== "win32") return;
  const short = fingerprint.replace(/:/g, "").toLowerCase();
  await runCommand("certutil", ["-user", "-delstore", "Root", short]);
}

/**
 * 启用 TLS：生成（必要时）→ 信任 → 开关写入设置。
 * 调用方负责重启命令服务让新材质生效。
 */
export async function enableTls(): Promise<{
  ok: boolean;
  error?: string;
  fingerprint?: string;
  regenerated?: boolean;
}> {
  const { certPath } = getTlsPaths();
  const meta = readMeta();
  const ips = collectLocalIpv4();
  const covered = Boolean(meta) && existsSync(certPath) && ips.every((ip) => meta!.ips.includes(ip)) && meta!.ips.every((ip) => ips.includes(ip));

  let regenerated = false;
  let fingerprint = meta?.fingerprint ?? "";
  if (!covered) {
    const gen = await generateSelfSignedCert();
    if (!gen.ok) return { ok: false, error: gen.error };
    fingerprint = gen.fingerprint;
    regenerated = true;
  }
  const trusted = await trustCertInCurrentUser(certPath, fingerprint);
  if (!trusted.ok) return { ok: false, error: trusted.error };

  updateSettings({ [TLS_SETTING_KEY]: "1" });
  return { ok: true, fingerprint, regenerated };
}

export async function disableTls(): Promise<{ ok: boolean }> {
  updateSettings({ [TLS_SETTING_KEY]: "0" });
  const meta = readMeta();
  if (meta?.fingerprint) await untrustCertInCurrentUser(meta.fingerprint);
  return { ok: true };
}

/** 当前 TLS 状态（界面与 health 用）。 */
export function getTlsStatus(): {
  enabled: boolean;
  serving: boolean;
  fingerprint?: string;
  expiresAt?: number;
  error?: string;
} {
  const settingOn = isTlsEnabledBySetting();
  const { certPath } = getTlsPaths();
  const material = resolveTlsForServe();
  let fingerprint: string | undefined;
  let expiresAt: number | undefined;
  if (existsSync(certPath)) {
    try {
      const pem = readFileSync(certPath, "utf8");
      const cert = new X509Certificate(pem);
      fingerprint = cert.fingerprint256;
      expiresAt = new Date(cert.validTo).getTime();
    } catch {
      // 证书坏了：resolveTlsForServe 也会退回 HTTP。
    }
  }
  return {
    enabled: settingOn,
    serving: material.enabled,
    fingerprint,
    expiresAt,
    error: material.error,
  };
}
