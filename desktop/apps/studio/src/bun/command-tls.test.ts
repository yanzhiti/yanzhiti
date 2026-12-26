/**
 * 局域网 TLS 测试。
 *
 * 只做"能证明它真的在跑 TLS"的部分：
 * - 证书生成（openssl 可用时）→ 指纹可解析 → Bun.serve 真的能用它接 HTTPS；
 * - 设置关闭 / 证书缺失时一律退回 HTTP，且给出原因（不允许半开）。
 *
 * **不碰系统信任库**：那是用户的机器状态，测试里绝不该改。
 */
import { afterAll, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { rmTree } from "./test-support/rm-tree";
import {
  buildSubjectAltName,
  certFingerprint,
  collectLocalIpv4,
  findOpenssl,
  generateSelfSignedCert,
  getTlsPaths,
  resolveTlsForServe,
  TLS_SETTING_KEY,
} from "./command-tls";
import { getSetting, updateSettings } from "./db/settings";

const originalSetting = getSetting(TLS_SETTING_KEY);
const tmpDirs: string[] = [];

afterAll(async () => {
  updateSettings({ [TLS_SETTING_KEY]: originalSetting || "0" });
  for (const dir of tmpDirs) {
    try {
      await rmTree(dir);
    } catch {
      // 清理失败不影响结论。
    }
  }
});

describe("TLS：配置解析", () => {
  test("设置关闭时明确返回未启用，不读证书", () => {
    updateSettings({ [TLS_SETTING_KEY]: "0" });
    expect(resolveTlsForServe()).toEqual({ enabled: false });
  });

  test("设置开启但证书缺失：退回 HTTP 并给出原因", () => {
    updateSettings({ [TLS_SETTING_KEY]: "1" });
    const { certPath } = getTlsPaths();
    if (!existsSync(certPath)) {
      const r = resolveTlsForServe();
      expect(r.enabled).toBe(false);
      expect(String(r.error)).toContain("证书");
    }
    updateSettings({ [TLS_SETTING_KEY]: "0" });
  });

  test("SAN 覆盖回环、主机名与网卡地址", () => {
    const san = buildSubjectAltName(["192.168.1.7", "10.0.0.2"], "dev-machine");
    expect(san).toContain("IP:127.0.0.1");
    expect(san).toContain("DNS:localhost");
    expect(san).toContain("IP:192.168.1.7");
    expect(san).toContain("DNS:dev-machine");
    expect(collectLocalIpv4().every((ip) => /^\d+\.\d+\.\d+\.\d+$/.test(ip))).toBe(true);
  });
});

describe("TLS：真起一个 HTTPS 服务", () => {
  const openssl = findOpenssl();
  test.if(Boolean(openssl))("自签证书能被 Bun.serve 使用并完成一次 HTTPS 请求", async () => {
    const dir = mkdtempSync(join(tmpdir(), "yanzhiti-tls-"));
    tmpDirs.push(dir);
    const gen = await generateSelfSignedCert({ dir });
    expect(gen.ok).toBe(true);
    if (!gen.ok) return;

    const certPem = readFileSync(join(dir, "server.crt"), "utf8");
    expect(certFingerprint(certPem)).toMatch(/^([0-9A-F]{2}:){31}[0-9A-F]{2}$/);

    const srv = Bun.serve({
      port: 0,
      hostname: "127.0.0.1",
      tls: { cert: readFileSync(join(dir, "server.crt"), "utf8"), key: readFileSync(join(dir, "server.key"), "utf8") },
      fetch: () => Response.json({ ok: true, secure: true }),
    });
    try {
      const res = await fetch(`https://127.0.0.1:${srv.port}/health`, {
        // 自签证书在客户端侧要靠系统信任库；测试里显式放行，只验证 TLS 链路本身。
        tls: { rejectUnauthorized: false },
      } as RequestInit);
      expect(res.status).toBe(200);
      expect((await res.json()).secure).toBe(true);
    } finally {
      srv.stop(true);
    }
  });
});
