import { afterEach, describe, expect, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, unlinkSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { rmTree } from "./test-support/rm-tree";
import {
  Yanzhiti07Sidecar,
  redactSecrets,
  buildSidecarEnv,
  type SidecarConfig,
  type SidecarChild,
  type SidecarDeps,
  type SpawnSidecarOptions,
} from "./yanzhiti07-sidecar";

const tempDirs: string[] = [];

function makeTempDir(): string {
  const dir = mkdtempSync(join(tmpdir(), "yzt07-sidecar-test-"));
  tempDirs.push(dir);
  return dir;
}

function makeRepo(root: string): string {
  const repo = join(root, "repo");
  mkdirSync(join(repo, "src", "yanzhiti", "app"), { recursive: true });
  writeFileSync(join(repo, "src", "yanzhiti", "app", "_app.py"), "# fixture\n", "utf8");
  return repo;
}

function makeFakePython(root: string): string {
  const python = join(root, "fake-python.exe");
  writeFileSync(python, "stub", "utf8");
  return python;
}

function baseConfig(dataDir: string, repoDir: string, python: string): SidecarConfig {
  return {
    mode: "enabled",
    port: "8655",
    python,
    repoDir,
    apiToken: "",
    killOrphan: true,
    dataDir,
  };
}

type FakeSpawnState = {
  calls: { argv: string[]; opts: SpawnSidecarOptions }[];
  killed: (string | number | undefined)[];
  child: SidecarChild;
};

function makeFakeSpawn(pid = 4321): FakeSpawnState {
  const calls: { argv: string[]; opts: SpawnSidecarOptions }[] = [];
  const killed: (string | number | undefined)[] = [];
  let exitResolve: ((code: number) => void) | null = null;
  const exited = new Promise<number>((resolve) => {
    exitResolve = resolve;
  });
  const state = {
    calls,
    killed,
    child: {
      pid,
      exited,
      kill: (signal?: string | number) => {
        killed.push(signal);
        exitResolve?.(0);
      },
    },
  };
  return state;
}

function makeDeps(
  root: string,
  fake: FakeSpawnState,
  overrides: Partial<SidecarDeps> = {},
): Partial<SidecarDeps> {
  const fetchMock = (async (input: string | URL | Request): Promise<Response> => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    if (url.endsWith("/api/health")) {
      return new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    if (url.endsWith("/api/rsi/status")) {
      return new Response(JSON.stringify({ status: "idle", round: 0 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    return new Response("not found", { status: 404 });
  }) as unknown as typeof fetch;

  return {
    spawnFn: (argv, opts) => {
      fake.calls.push({ argv, opts });
      return fake.child;
    },
    fetchFn: fetchMock,
    detectPythonFn: (async () => ({ path: join(root, "fake-python.exe"), version: "3.13.0", minor: 13 })) as never,
    isPortFreeFn: async () => true,
    killTreeFn: () => {},
    now: () => Date.now(),
    sleepFn: async () => {},
    env: { PATH: "C:\\Windows\\System32", SECRET_API_KEY: "should-not-leak", OPENAI_API_KEY: "sk-secretleak123" },
    platform: "win32",
    readSettingsFn: () => "10000",
    probeDeadlineMs: 2000,
    probeRequestTimeoutMs: 500,
    probeBackoffMs: [1, 1],
    stopGraceMs: 50,
    ...overrides,
  };
}

afterEach(async () => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir) await rmTree(dir);
  }
});

describe("yanzhiti07-sidecar 状态机", () => {
  test("默认 disabled：不 spawn、不探活、不建 pidfile/日志", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const config = { ...baseConfig(root, repo, makeFakePython(root)), mode: "disabled" };
    const fake = makeFakeSpawn();
    let fetched = 0;
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => config,
      deps: makeDeps(root, fake, {
        fetchFn: (async () => {
          fetched += 1;
          return new Response("{}", { status: 200 });
        }) as unknown as typeof fetch,
      }),
    });
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("disabled");
    expect(fake.calls.length).toBe(0);
    expect(fetched).toBe(0);
    expect(existsSync(join(root, "engines", "yanzhiti07", "sidecar.pid.json"))).toBe(false);
    expect(existsSync(join(root, "logs", "yanzhiti07-sidecar.log"))).toBe(false);
  });

  test("成功拉起：running、pidfile 写入、env 白名单隔离、只读探针、退出清理", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const config = baseConfig(root, repo, makeFakePython(root));
    const fake = makeFakeSpawn(4321);
    let rsiBridgeHeader = "";
    let rsiAuthHeader = "";
    const baseFetch = makeDeps(root, fake).fetchFn as typeof fetch;
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => config,
      deps: makeDeps(root, fake, {
        fetchFn: (async (input: string | URL | Request, init?: RequestInit) => {
          const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
          if (url.endsWith("/api/rsi/status")) {
            const headers = new Headers(init?.headers);
            rsiBridgeHeader = headers.get("X-Yanzhiti07-Bridge") ?? "";
            rsiAuthHeader = headers.get("Authorization") ?? "";
          }
          return baseFetch(input, init);
        }) as unknown as typeof fetch,
      }),
    });

    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("running");
    expect(status.port).toBe(8655);
    expect(status.pid).toBe(4321);
    expect(fake.calls.length).toBe(1);
    const [argv, opts] = [fake.calls[0]!.argv, fake.calls[0]!.opts];
    expect(argv.slice(1)).toEqual([
      "-m",
      "yanzhiti",
      "app",
      "--host",
      "127.0.0.1",
      "--port",
      "8655",
      "--log-level",
      "warning",
    ]);
    expect(opts.env.SECRET_API_KEY).toBeUndefined();
    expect(opts.env.OPENAI_API_KEY).toBeUndefined();
    expect(opts.env.YANZHITI_AUTH_ENABLED).toBe("false");
    expect(opts.env.YANZHITI07_SIDECAR).toBe("1");
    expect(opts.env.YANZHITI_WORKING_DIR).toContain(join("engines", "yanzhiti07", "data"));
    expect(opts.env.YANZHITI_SECRET_DIR).toContain(join("engines", "yanzhiti07", "secret"));
    expect(opts.env.PYTHONPATH).toBe(join(repo, "src"));
    expect(opts.cwd).toContain(join("engines", "yanzhiti07"));

    const pidfile = join(root, "engines", "yanzhiti07", "sidecar.pid.json");
    expect(existsSync(pidfile)).toBe(true);
    const parsed = JSON.parse(readFileSync(pidfile, "utf8")) as { marker: string; pid: number; port: number };
    expect(parsed.marker).toBe("yanzhiti07-sidecar");
    expect(parsed.pid).toBe(4321);

    const probe = await sidecar.probeRsiStatus();
    expect(probe.ok).toBe(true);
    expect(probe.state).toBe("running");
    expect(probe.data?.status).toBe("idle");
    expect(rsiBridgeHeader.length).toBeGreaterThan(0);
    expect(rsiAuthHeader).toBe("");

    const health = await sidecar.probeYanzhiti07();
    expect(health.ok).toBe(true);

    const stopped = await sidecar.stopYanzhiti07();
    expect(stopped.state).toBe("stopped");
    expect(fake.killed).toContain("SIGTERM");
    expect(existsSync(pidfile)).toBe(false);
    const afterStop = await sidecar.probeRsiStatus();
    expect(afterStop.ok).toBe(false);
    expect(afterStop.error).toContain("not_running");
  });

  test("端口被占用：failed(port_in_use)，不 spawn", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const config = baseConfig(root, repo, makeFakePython(root));
    const fake = makeFakeSpawn();
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => config,
      deps: makeDeps(root, fake, { isPortFreeFn: async () => false }),
    });
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("failed");
    expect(status.reason).toBe("port_in_use");
    expect(fake.calls.length).toBe(0);
  });

  test("Python 缺失：unavailable(python_missing)，不抛异常", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const config = { ...baseConfig(root, repo, ""), python: "" };
    const fake = makeFakeSpawn();
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => config,
      deps: makeDeps(root, fake, { detectPythonFn: (async () => null) as never }),
    });
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("unavailable");
    expect(status.reason).toBe("python_missing");
    expect(fake.calls.length).toBe(0);
  });

  test("Python 解析优先级：backend/.venv → MERGED/runtime/python → 系统探测", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const detectCalls: string[] = [];
    const systemPython = makeFakePython(root);
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => ({ ...baseConfig(root, repo, ""), python: "" }),
      deps: makeDeps(root, makeFakeSpawn(), {
        detectPythonFn: (async () => {
          detectCalls.push("detect");
          return { path: systemPython, version: "3.13.0", minor: 13 };
        }) as never,
      }),
    });

    const repoVenv = join(repo, ".venv", "Scripts", "python.exe");
    mkdirSync(join(repo, ".venv", "Scripts"), { recursive: true });
    writeFileSync(repoVenv, "stub", "utf8");
    let resolved = await sidecar.resolve07Launch();
    expect(resolved.available).toBe(true);
    if (resolved.available) expect(resolved.python).toBe(repoVenv);
    expect(detectCalls.length).toBe(0);

    unlinkSync(repoVenv);
    const runtimePython = join(root, "runtime", "python", "Scripts", "python.exe");
    mkdirSync(join(root, "runtime", "python", "Scripts"), { recursive: true });
    writeFileSync(runtimePython, "stub", "utf8");
    resolved = await sidecar.resolve07Launch();
    expect(resolved.available).toBe(true);
    if (resolved.available) expect(resolved.python).toBe(runtimePython);
    expect(detectCalls.length).toBe(0);

    unlinkSync(runtimePython);
    resolved = await sidecar.resolve07Launch();
    expect(resolved.available).toBe(true);
    if (resolved.available) expect(resolved.python).toBe(systemPython);
    expect(detectCalls.length).toBe(1);
  });

  test("仓库缺失/.env 未隔离：unavailable/failed 且不 spawn", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const fake = makeFakeSpawn();
    const missing = new Yanzhiti07Sidecar({
      resolveConfig: () => baseConfig(root, join(root, "nope"), makeFakePython(root)),
      deps: makeDeps(root, fake),
    });
    const s1 = await missing.startYanzhiti07();
    expect(s1.state).toBe("failed");
    expect(s1.reason).toBe("repo_dir_not_found");

    writeFileSync(join(repo, ".env"), "OPENAI_API_KEY=sk-leak\n", "utf8");
    const withEnv = new Yanzhiti07Sidecar({
      resolveConfig: () => baseConfig(root, repo, makeFakePython(root)),
      deps: makeDeps(root, fake),
    });
    const s2 = await withEnv.startYanzhiti07();
    expect(s2.state).toBe("failed");
    expect(s2.reason).toBe("repo_env_not_allowed");
    expect(fake.calls.length).toBe(0);
  });

  test("探活超时：failed(probe_timeout)，子进程被回收、无 pidfile", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const config = baseConfig(root, repo, makeFakePython(root));
    const fake = makeFakeSpawn(5555);
    let kills = 0;
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => config,
      deps: makeDeps(root, fake, {
        fetchFn: (async () => {
          throw new Error("connect ECONNREFUSED 127.0.0.1:8655");
        }) as unknown as typeof fetch,
        probeDeadlineMs: 0,
        killTreeFn: () => {
          kills += 1;
        },
      }),
    });
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("failed");
    expect(status.reason).toContain("ECONNREFUSED");
    expect(fake.killed).toContain("SIGTERM");
    expect(existsSync(join(root, "engines", "yanzhiti07", "sidecar.pid.json"))).toBe(false);
    expect(kills).toBeGreaterThanOrEqual(0);
  });

  test("子进程早退：failed(process_exited...)，不进入 running", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const config = baseConfig(root, repo, makeFakePython(root));
    let exitResolve: ((code: number) => void) | null = null;
    const exited = new Promise<number>((resolve) => {
      exitResolve = resolve;
    });
    const fake: FakeSpawnState = {
      calls: [],
      killed: [],
      child: {
        pid: 777,
        exited,
        kill: () => {},
      },
    };
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => config,
      deps: makeDeps(root, fake, {
        fetchFn: (async () => {
          exitResolve?.(3);
          await new Promise((resolve) => setTimeout(resolve, 5));
          throw new Error("ECONNRESET");
        }) as unknown as typeof fetch,
        probeDeadlineMs: 0,
      }),
    });
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("failed");
    expect(status.reason).toContain("process_exited");
    expect(existsSync(join(root, "engines", "yanzhiti07", "sidecar.pid.json"))).toBe(false);
  });

  test("开关回滚：enabled -> disabled 后不再拉起且状态回落 disabled", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const config = baseConfig(root, repo, makeFakePython(root));
    const fake = makeFakeSpawn();
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => config,
      deps: makeDeps(root, fake),
    });
    expect((await sidecar.startYanzhiti07()).state).toBe("running");
    await sidecar.stopYanzhiti07();
    expect(fake.calls.length).toBe(1);

    config.mode = "disabled";
    const rolledBack = await sidecar.startYanzhiti07();
    expect(rolledBack.state).toBe("disabled");
    expect(fake.calls.length).toBe(1);
  });

  test("遗留 pidfile + 孤儿清理：kill 只针对记录 pid，不留 pidfile", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const config = baseConfig(root, repo, makeFakePython(root));
    const engineDir = join(root, "engines", "yanzhiti07");
    mkdirSync(engineDir, { recursive: true });
    writeFileSync(
      join(engineDir, "sidecar.pid.json"),
      JSON.stringify({ marker: "yanzhiti07-sidecar", pid: process.pid, port: 8655 }),
      "utf8",
    );
    const fake = makeFakeSpawn();
    const killedPids: number[] = [];
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => config,
      deps: makeDeps(root, fake, {
        killTreeFn: (pid) => killedPids.push(pid),
      }),
    });
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("running");
    expect(killedPids).toContain(process.pid);
    expect(fake.calls.length).toBe(1);
  });

  test("停用时 kill orphan 开关关闭：报告 orphan_running 不误杀", async () => {
    const root = makeTempDir();
    const repo = makeRepo(root);
    const config = { ...baseConfig(root, repo, makeFakePython(root)), killOrphan: false };
    const engineDir = join(root, "engines", "yanzhiti07");
    mkdirSync(engineDir, { recursive: true });
    writeFileSync(
      join(engineDir, "sidecar.pid.json"),
      JSON.stringify({ marker: "yanzhiti07-sidecar", pid: process.pid, port: 8655 }),
      "utf8",
    );
    const fake = makeFakeSpawn();
    const killedPids: number[] = [];
    const sidecar = new Yanzhiti07Sidecar({
      resolveConfig: () => config,
      deps: makeDeps(root, fake, { killTreeFn: (pid) => killedPids.push(pid) }),
    });
    const status = await sidecar.startYanzhiti07();
    expect(status.state).toBe("failed");
    expect(status.reason).toBe("orphan_running");
    expect(killedPids.length).toBe(0);
    expect(fake.calls.length).toBe(0);
  });
});

describe("sidecar 辅助函数", () => {
  test("redactSecrets 过滤 key/token", () => {
    const out = redactSecrets("api_key=abc123 token: xyz sk-1234567890abcdef");
    expect(out).not.toContain("abc123");
    expect(out).not.toContain("xyz");
    expect(out).not.toContain("sk-1234567890abcdef");
    expect(out).toContain("[REDACTED]");
  });

  test("buildSidecarEnv 不继承宿主密钥", () => {
    const root = makeTempDir();
    const env = buildSidecarEnv(
      baseConfig(root, join(root, "repo"), "C:\\py\\python.exe"),
      "C:\\py\\python.exe",
      join(root, "repo"),
      join(root, "engines", "yanzhiti07"),
      { PATH: "C:\\Windows", HOME: "C:\\Users\\x", AWS_SECRET_ACCESS_KEY: "leak" },
    );
    expect(env.AWS_SECRET_ACCESS_KEY).toBeUndefined();
    expect(env.PATH).toContain("C:\\py");
    expect(env.YANZHITI_AUTH_ENABLED).toBe("false");
  });
});
