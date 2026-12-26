import { afterAll, describe, expect, mock, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, writeFileSync } from "fs";
import { createServer } from "net";
import { tmpdir } from "os";
import { join } from "path";
import { rmTree } from "./test-support/rm-tree";

const PYTHON = "C:\\Users\\LML\\AppData\\Local\\Programs\\Python\\Python313\\python.exe";

type SidecarMod = typeof import("./yanzhiti07-sidecar");
let sidecar: SidecarMod;
const tempDirs: string[] = [];

function findFreePort(): Promise<number> {
  return new Promise((resolvePort, reject) => {
    const tryPort = (port: number) => {
      if (port > 8699) {
        reject(new Error("no free port in 8680-8699"));
        return;
      }
      const srv = createServer();
      srv.once("error", () => {
        srv.close();
        tryPort(port + 1);
      });
      srv.once("listening", () => srv.close(() => resolvePort(port)));
      srv.listen(port, "127.0.0.1");
    };
    tryPort(8680);
  });
}

function makeFakeRepo(root: string, mainCode: string): string {
  const repo = join(root, "repo");
  mkdirSync(join(repo, "src", "yanzhiti", "app"), { recursive: true });
  writeFileSync(join(repo, "src", "yanzhiti", "app", "_app.py"), "# stub\n", "utf8");
  writeFileSync(join(repo, "src", "yanzhiti", "__init__.py"), "", "utf8");
  writeFileSync(join(repo, "src", "yanzhiti", "__main__.py"), mainCode, "utf8");
  return repo;
}

function pidAlive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

describe("yanzhiti07-sidecar 真实失败降级（无残留进程/无 pidfile）", () => {
  const saved: Record<string, string | undefined> = {};
  const envKeys = [
    "YANZHITI07_SIDECAR_MODE",
    "YANZHITI07_REPO_DIR",
    "YANZHITI07_PYTHON",
    "YANZHITI07_PORT",
    "YANZHITI07_PROBE_DEADLINE_MS",
  ];

  const cleanBase = () => {
    for (const k of envKeys) {
      delete process.env[k];
    }
    process.env.YANZHITI07_SIDECAR_MODE = "enabled";
  };

  test("setup", async () => {
    for (const k of envKeys) saved[k] = process.env[k];
    mock.module("electrobun/bun", () => ({
      BrowserView: { defineRPC: (x: unknown) => x },
      BrowserWindow: {},
      RPCSchema: {},
      Updater: {},
      Utils: {},
      Tray: {},
      Menu: {},
      Application: {},
      default: {},
    }));
    sidecar = await import("./yanzhiti07-sidecar");
    expect(typeof sidecar.startYanzhiti07).toBe("function");
  }, 30000);

  afterAll(async () => {
    for (const k of envKeys) {
      if (saved[k] === undefined) delete process.env[k];
      else process.env[k] = saved[k];
    }
    while (tempDirs.length > 0) {
      const dir = tempDirs.pop();
      if (dir) await rmTree(dir);
    }
  });

  test("Python 缺失：unavailable(python_not_found)，无 spawn、无残留", async () => {
    const root = mkdtempSync(join(tmpdir(), "yzt07-degrade-py-"));
    tempDirs.push(root);
    const repo = makeFakeRepo(root, "raise SystemExit(0)\n");
    cleanBase();
    process.env.YANZHITI07_REPO_DIR = repo;
    process.env.YANZHITI07_PYTHON = join(root, "does-not-exist-python.exe");
    process.env.YANZHITI07_PORT = String(await findFreePort());
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("unavailable");
    expect(status.reason).toBe("python_not_found");
    expect(status.pid).toBeNull();
    expect(existsSync(join(process.env.YANZHITI_DATA_DIR ?? "", "engines", "yanzhiti07", "sidecar.pid.json"))).toBe(false);
  }, 30000);

  test("启动失败（子进程早退）：failed + process_exited，无残留进程/无 pidfile", async () => {
    const root = mkdtempSync(join(tmpdir(), "yzt07-degrade-exit-"));
    tempDirs.push(root);
    const repo = makeFakeRepo(root, "import sys\nsys.exit(7)\n");
    cleanBase();
    process.env.YANZHITI07_REPO_DIR = repo;
    process.env.YANZHITI07_PYTHON = PYTHON;
    process.env.YANZHITI07_PORT = String(await findFreePort());
    process.env.YANZHITI07_PROBE_DEADLINE_MS = "5000";
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("failed");
    expect(String(status.reason)).toContain("process_exited");
    expect(status.pid).toBeNull();
    expect(existsSync(join(process.env.YANZHITI_DATA_DIR ?? "", "engines", "yanzhiti07", "sidecar.pid.json"))).toBe(false);
  }, 30000);

  test("探活超时：failed，子进程被回收（pid 不再存活）、无 pidfile", async () => {
    const root = mkdtempSync(join(tmpdir(), "yzt07-degrade-timeout-"));
    tempDirs.push(root);
    const repo = makeFakeRepo(root, "import time\ntime.sleep(300)\n");
    cleanBase();
    process.env.YANZHITI07_REPO_DIR = repo;
    process.env.YANZHITI07_PYTHON = PYTHON;
    process.env.YANZHITI07_PORT = String(await findFreePort());
    process.env.YANZHITI07_PROBE_DEADLINE_MS = "1200";
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("failed");
    expect(String(status.reason)).toMatch(/ECONNREFUSED|timeout|probe/);
    expect(status.pid).toBeNull();
    expect(existsSync(join(process.env.YANZHITI_DATA_DIR ?? "", "engines", "yanzhiti07", "sidecar.pid.json"))).toBe(false);
    // 超时前记录的子进程 pid 必须已被终止（force kill / SIGTERM）
    const logPath = join(process.env.YANZHITI_DATA_DIR ?? "", "logs", "yanzhiti07-sidecar.log");
    expect(existsSync(logPath)).toBe(true);
    const logText = await Bun.file(logPath).text();
    const spawned = logText.match(/spawned pid=(\d+) port=/);
    expect(spawned).not.toBeNull();
    const childPid = Number(spawned?.[1] ?? 0);
    expect(childPid).toBeGreaterThan(0);
    expect(pidAlive(childPid)).toBe(false);
  }, 40000);
});
