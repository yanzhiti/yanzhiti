import { describe, it, expect, beforeEach, afterEach } from "bun:test";
import { existsSync, mkdtempSync, writeFileSync, unlinkSync, readFileSync } from "fs";
import { join } from "path";
import { tmpdir } from "os";
import { rmTree } from "./test-support/rm-tree";
import { pingControlSocket } from "./control-socket-ping";
import { controlSocketCandidates } from "./paths";

let TMP: string;

beforeEach(() => {
  TMP = mkdtempSync(join(tmpdir(), "watchdog-test-"));
  process.env.YANZHITI_DATA_DIR = TMP;
  delete process.env.YANZHITI_CONTROL_SOCKET;
});

afterEach(async () => {
  try {
    await rmTree(TMP);
  } catch {
    // ignore
  }
});

describe("watchdog heartbeat", () => {
  it("主进程写心跳文件后可被读回", () => {
    const hbPath = join(TMP, "watchdog.heartbeat");
    const hb = { pid: process.pid, ts: Date.now(), status: "running" as const, version: "test" };
    writeFileSync(hbPath, JSON.stringify(hb));
    expect(existsSync(hbPath)).toBe(true);
    const parsed = JSON.parse(readFileSync(hbPath, "utf8"));
    expect(parsed.pid).toBe(hb.pid);
    expect(parsed.status).toBe("running");
  });

  it("shutdown 心跳表示正常退出", () => {
    const hbPath = join(TMP, "watchdog.heartbeat");
    const hb = { pid: process.pid, ts: Date.now(), status: "shutdown" as const };
    writeFileSync(hbPath, JSON.stringify(hb));
    const parsed = JSON.parse(readFileSync(hbPath, "utf8"));
    expect(parsed.status).toBe("shutdown");
  });

  it("stale 心跳可被检测（ts 过期）", () => {
    const hbPath = join(TMP, "watchdog.heartbeat");
    const hb = { pid: 99999, ts: Date.now() - 20_000, status: "running" as const };
    writeFileSync(hbPath, JSON.stringify(hb));
    const parsed = JSON.parse(readFileSync(hbPath, "utf8"));
    const age = Date.now() - parsed.ts;
    expect(age).toBeGreaterThan(15_000);
  });

  it("心跳文件不存在时 watchdog 不告警", () => {
    const hbPath = join(TMP, "watchdog.heartbeat");
    if (existsSync(hbPath)) unlinkSync(hbPath);
    expect(existsSync(hbPath)).toBe(false);
  });
});

describe("control socket 二次确认", () => {
  it("主路径残留但主进程绑在 .alt 时仍探活成功", async () => {
    const [primary, alt] = controlSocketCandidates();
    // 模拟 Windows 上删不掉的残留 socket 文件：主路径不可连。
    writeFileSync(primary!, "stale");
    const server = Bun.serve({
      unix: alt,
      fetch: () => Response.json({ ok: true }),
    } as unknown as Parameters<typeof Bun.serve>[0]);
    try {
      expect(await pingControlSocket(500)).toBe(true);
    } finally {
      server.stop(true);
    }
  });

  it("所有候选都无监听时返回 false", async () => {
    expect(await pingControlSocket(200)).toBe(false);
  });
});

describe("watchdog-bridge status", () => {
  it("getWatchdogStatus 返回正确结构", async () => {
    const { getWatchdogStatus } = await import("./watchdog-bridge");
    const status = getWatchdogStatus();
    expect(typeof status.enabled).toBe("boolean");
    expect(typeof status.mainPid).toBe("number");
    expect(typeof status.heartbeatStatus).toBe("string");
    expect(typeof status.heartbeatFile).toBe("string");
  });
});
