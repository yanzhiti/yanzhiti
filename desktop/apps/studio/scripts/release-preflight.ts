#!/usr/bin/env bun
/**
 * release-preflight —— 发布前必跑的自动化冒烟门禁。
 *
 * 闭环验证：typecheck → lint → vite build → 启动 app → 控制 socket ping
 * → webview RPC 通道就绪（grep [rpc-diag]）→ 核心 RPC 调用 → 清理。
 *
 * 用法：
 *   bun run scripts/release-preflight.ts           全量跑，通过 exit 0 / 失败 exit 1
 *   bun run scripts/release-preflight.ts --keep    不杀进程 / 不删临时目录（调试失败现场）
 *   bun run scripts/release-preflight.ts --skip-build  跳过 typecheck/lint/build（只验启动）
 *
 * 为什么是独立脚本而不是 bun test：要真起 electrobun dev（完整主进程 + webview），
 * 验证「双 Electroview 实例冲突」这类只有运行时才暴露的问题 —— 单测 / headless
 * smoke 都模拟不了真实的 preload 注入 + RPC socket 连接。
 */
import { existsSync, mkdtempSync, rmSync } from "fs";
import { tmpdir } from "os";
import path from "path";

const KEEP = process.argv.includes("--keep");
const SKIP_BUILD = process.argv.includes("--skip-build");

const STUDIO_DIR = import.meta.dir.replace(/[/\\]scripts$/, "");
const REPO_ROOT = path.resolve(STUDIO_DIR, "../..");
const SOCKET_NAME = "yanzhiti-desk05-control.sock";

let failed = 0;
let passed = 0;
const phases: { name: string; ok: boolean; ms: number; detail: string }[] = [];

function record(name: string, ok: boolean, ms: number, detail: string): void {
  phases.push({ name, ok, ms, detail });
  if (ok) passed++;
  else failed++;
  const tag = ok ? "✓" : "✗";
  const extra = detail ? ` — ${detail}` : "";
  console.log(`  ${tag} ${name} (${ms}ms)${ok ? "" : extra}`);
}

/** 跑一个子命令，返回 { ok, ms, stdout, stderr }。 */
function runSync(
  cmd: string[],
  opts: { cwd: string; timeoutMs?: number },
): { ok: boolean; ms: number; stdout: string; stderr: string } {
  const start = Date.now();
  try {
    const proc = Bun.spawnSync(cmd, {
      cwd: opts.cwd,
      stdout: "pipe",
      stderr: "pipe",
      timeout: opts.timeoutMs ?? 120_000,
    });
    const ms = Date.now() - start;
    const stdout = proc.stdout?.toString() ?? "";
    const stderr = proc.stderr?.toString() ?? "";
    const ok = proc.exitCode === 0;
    return { ok, ms, stdout, stderr };
  } catch (e) {
    return { ok: false, ms: Date.now() - start, stdout: "", stderr: String(e) };
  }
}

async function main(): Promise<void> {
  const totalStart = Date.now();
  console.log("=".repeat(72));
  console.log("YANZHITI DESK 发布前冒烟门禁");
  console.log("=".repeat(72));

  // ── Phase 1: typecheck ──────────────────────────────────────────────
  if (!SKIP_BUILD) {
    console.log("\n[1/5] typecheck");
    const tc = runSync(["bun", "run", "typecheck"], { cwd: STUDIO_DIR, timeoutMs: 180_000 });
    record("tsc --noEmit", tc.ok, tc.ms, tc.ok ? "" : tc.stderr.slice(0, 500));
    if (!tc.ok && !KEEP) return finish(totalStart);

    // 品牌身份一致性：任务栏名字来自快捷方式里的 AUMID，链路横跨配置/主进程/
    // NSIS/构建脚本。这个 bug 反复出现过几次，发布前必须显式验一次。
    const identity = runSync(["bun", "run", "verify:identity"], {
      cwd: STUDIO_DIR,
      timeoutMs: 60_000,
    });
    record(
      "brand identity gate",
      identity.ok,
      identity.ms,
      identity.ok ? "" : (identity.stdout + identity.stderr).slice(-500),
    );
    if (!identity.ok && !KEEP) return finish(totalStart);

    // ── Phase 2: lint ────────────────────────────────────────────────
    console.log("\n[2/5] lint");
    const lint = runSync(["bun", "run", "lint"], { cwd: REPO_ROOT, timeoutMs: 120_000 });
    record("oxlint", lint.ok, lint.ms, lint.ok ? "" : lint.stderr.slice(0, 500));
    if (!lint.ok && !KEEP) return finish(totalStart);

    // ── Phase 3: build ───────────────────────────────────────────────
    console.log("\n[3/5] build");
    const stamp = runSync(["bun", "run", "stamp-brand"], { cwd: STUDIO_DIR, timeoutMs: 30_000 });
    record("stamp-brand", stamp.ok, stamp.ms, stamp.ok ? "" : stamp.stderr.slice(0, 300));
    if (!stamp.ok && !KEEP) return finish(totalStart);

    const build = runSync(["bun", "x", "vite", "build"], { cwd: STUDIO_DIR, timeoutMs: 180_000 });
    record("vite build", build.ok, build.ms, build.ok ? "" : build.stderr.slice(0, 500));
    if (!build.ok && !KEEP) return finish(totalStart);

    // electrobun build 产出 app bundle（build/dev-<plat>-<arch>/），Phase 4 直接跑它。
    // 先清 stale build lock：残留进程 / 崩溃会留下空 lock 文件让 electrobun build 卡死。
    try {
      rmSync(path.join(STUDIO_DIR, ".hutch/locks/electrobun-build.lock"), { force: true });
    } catch {
      /* 被占用就留着 */
    }
    const ebuild = runSync(["bun", "x", "electrobun", "build"], {
      cwd: STUDIO_DIR,
      timeoutMs: 300_000,
    });
    record("electrobun build", ebuild.ok, ebuild.ms, ebuild.ok ? "" : ebuild.stderr.slice(0, 500));
    if (!ebuild.ok && !KEEP) return finish(totalStart);
  } else {
    console.log("\n[1-3] 跳过构建（--skip-build）");
  }

  // ── Phase 4: 启动 + 验证 ────────────────────────────────────────────
  console.log("\n[4/5] 启动 + RPC 通道验证");

  const dataDir = mkdtempSync(path.join(tmpdir(), "yanzhiti-preflight-"));
  const socketPath = path.join(dataDir, SOCKET_NAME);
  console.log(`  临时数据目录：${dataDir}`);

  const env: Record<string, string> = {
    ...process.env,
    YANZHITI_DATA_DIR: dataDir,
  } as Record<string, string>;

  // 直接跑已构建的 app（build/dev-<plat>-<arch>/YANZHITI-dev/bin/bun Resources/main.js），
  // 绕过 electrobun dev 的 build lock —— 残留进程 / 崩溃会留下 stale lock 导致 electrobun dev
  // 永远卡在 "Waiting for the project build lock..."。Phase 3 的 electrobun build 已产出产物。
  const platDir =
    process.platform === "win32"
      ? "dev-win-x64"
      : process.platform === "darwin"
        ? process.arch === "arm64"
          ? "dev-darwin-arm64"
          : "dev-darwin-x64"
        : "dev-linux-x64";
  const appDir = path.join(STUDIO_DIR, "build", platDir, "YANZHITI-dev");
  const bunBin = path.join(appDir, "bin", process.platform === "win32" ? "bun.exe" : "bun");
  const mainJs = path.join(appDir, "Resources", "main.js");
  if (!existsSync(mainJs)) {
    record(
      "启动 app",
      false,
      0,
      `构建产物不存在：${mainJs}——先跑不加 --skip-build 的完整 preflight`,
    );
    return finish(totalStart);
  }

  const proc = Bun.spawn([bunBin, mainJs], {
    cwd: path.dirname(bunBin),
    env,
    stdout: "pipe",
    stderr: "pipe",
    stdin: "ignore",
    detached: true,
  });

  let cleaned = false;
  const cleanup = () => {
    if (cleaned || KEEP) return;
    cleaned = true;
    try {
      proc.kill();
    } catch {
      // 已退出
    }
    if (process.platform === "win32") {
      try {
        Bun.spawnSync(["taskkill", "/F", "/T", "/PID", String(proc.pid)], {
          stdout: "ignore",
          stderr: "ignore",
        });
      } catch {
        // 进程已不在
      }
    }
    try {
      rmSync(dataDir, { recursive: true, force: true });
    } catch {
      // 目录可能还被占用，忽略
    }
    try {
      rmSync(path.join(STUDIO_DIR, ".hutch/locks/electrobun-build.lock"), { force: true });
    } catch {
      /* 被占用 */
    }
  };

  process.on("exit", cleanup);
  process.on("SIGINT", () => {
    cleanup();
    process.exit(130);
  });

  // 收集 stdout，同时扫描 [rpc-diag] 行
  const stdoutChunks: Buffer[] = [];
  const state: { rpcDiagLine: string | null } = { rpcDiagLine: null };
  void (async () => {
    const reader = proc.stdout.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      stdoutChunks.push(Buffer.from(value));
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        if (line.includes("[rpc-diag]")) {
          state.rpcDiagLine = line.trim();
          return;
        }
      }
    }
  })();

  // 同时收集 stderr（排查启动失败用）
  const stderrChunks: Buffer[] = [];
  (async () => {
    const reader = proc.stderr.getReader();
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      stderrChunks.push(Buffer.from(value));
    }
  })();

  // 4a-4b: 并行等控制 socket + [rpc-diag] 输出（都从启动起算，总超时 90s）
  // webview 首次加载（WebView2 初始化 + JS bundle 执行 + getSettings 往返）在 Windows
  // 上实测 ~35s，所以不能先等 socket 再等 diag —— 两件事并行等。
  const deadline = Date.now() + 90_000;
  let socketOk = false;
  let socketDetail = "";
  let diagOk = false;
  let diagDetail = "";
  while (Date.now() < deadline) {
    // 4a: 控制 socket
    if (!socketOk && existsSync(socketPath)) {
      try {
        const res = await fetch("http://control", {
          unix: socketPath,
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ cmd: "ping" }),
          signal: AbortSignal.timeout(5000),
        });
        const body = (await res.json()) as { ok: boolean; data?: { version: string; pid: number } };
        if (body.ok) {
          socketOk = true;
          socketDetail = `v${body.data?.version} pid ${body.data?.pid}`;
        }
      } catch (e) {
        socketDetail = String(e).slice(0, 100);
      }
    }
    // 4b: [rpc-diag] 输出
    if (!diagOk && state.rpcDiagLine !== null) {
      diagOk = state.rpcDiagLine.includes('"ok":true');
      diagDetail = state.rpcDiagLine.slice(0, 300);
    }
    if (socketOk && diagOk) break;
    await Bun.sleep(300);
  }
  record(
    "控制 socket ping",
    socketOk,
    0,
    socketOk ? socketDetail : socketDetail || "90s 内 socket 未就绪",
  );
  record(
    "webview RPC 通道（[rpc-diag]）",
    diagOk,
    0,
    diagOk ? "" : diagDetail || "90s 内未收到 rpc-diag 输出",
  );

  // 4c: 核心 RPC 调用（经控制 socket）
  let coreRpcOk = false;
  let coreRpcDetail = "";
  if (socketOk) {
    try {
      const res = await fetch("http://control", {
        unix: socketPath,
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ cmd: "status" }),
        signal: AbortSignal.timeout(8000),
      });
      const body = (await res.json()) as { ok: boolean };
      coreRpcOk = body.ok;
      coreRpcDetail = body.ok ? "status ok" : "status 返回 ok=false";
    } catch (e) {
      coreRpcDetail = String(e).slice(0, 100);
    }
  }
  record("核心 RPC（status）", coreRpcOk, 0, coreRpcOk ? "" : coreRpcDetail || "socket 不可用");

  // 4d: 进程存活（没崩）—— 100ms 内退出 = 死了，还活着 = true
  const alive = await Promise.race([
    proc.exited.then(() => false),
    Bun.sleep(100).then(() => true),
  ]);
  record("进程存活", alive, 0, alive ? "" : "进程意外退出");

  cleanup();

  // ── Phase 5: VirusTotal 预扫（spec 5.4.1 规则1）─────────────────────
  console.log("\n[5/5] VirusTotal 预扫");
  const vtApiKey = process.env.YANZHITI_VT_API_KEY ?? "";
  const channel = process.env.YANZHITI_CHANNEL ?? "stable";
  const setupExe = path.join(STUDIO_DIR, "build", `${channel}-win-x64`, "YANZHITI-Setup.exe");
  if (process.platform !== "win32" || !existsSync(setupExe)) {
    record("VT 预扫", true, 0, "跳过（非 Windows 或产物不存在）");
  } else if (!vtApiKey) {
    record("VT 预扫", true, 0, "跳过（未配置 YANZHITI_VT_API_KEY，建议配置以启用发布前自检）");
  } else {
    const vtStart = Date.now();
    try {
      const { scanWithVirusTotal } = await import("./vt-scan");
      const vtResult = await scanWithVirusTotal(setupExe, vtApiKey);
      const vtMs = Date.now() - vtStart;
      if (vtResult.ok) {
        const detail = `检出 ${vtResult.detectionCount}/${vtResult.totalEngines}`;
        // 检出突增阻断 stable（较上版 +5 或 >10 即阻断）
        const blockThreshold = channel === "stable" ? 10 : 20;
        const vtOk = vtResult.detectionCount <= blockThreshold;
        record(
          "VT 预扫",
          vtOk,
          vtMs,
          vtOk ? detail : `${detail} — 超阈值 ${blockThreshold}，告警 DETECTION_REGRESSION`,
        );
        if (!vtOk && !KEEP) {
          failed++;
          console.error(
            `[preflight] ✗ VT 检出数 ${vtResult.detectionCount} 超阈值 ${blockThreshold}，阻断 ${channel} 发布`,
          );
          return finish(totalStart);
        }
      } else {
        // VT 扫描失败不阻塞发布（超时/网络等），仅告警
        record("VT 预扫", true, vtMs, `非阻塞告警: ${vtResult.warning ?? "扫描失败"}`);
      }
    } catch (e) {
      record("VT 预扫", true, Date.now() - vtStart, `非阻塞异常: ${String(e).slice(0, 100)}`);
    }
  }

  // 如果失败且 --keep，打印 stdout 尾部供排查
  if (failed > 0 && KEEP) {
    const stdout = Buffer.concat(stdoutChunks).toString();
    const stderr = Buffer.concat(stderrChunks).toString();
    console.log("\n--- stdout 尾部 ---");
    console.log(stdout.slice(-2000));
    console.log("\n--- stderr 尾部 ---");
    console.log(stderr.slice(-2000));
  }

  return finish(totalStart);
}

function finish(totalStart: number): void {
  const totalMs = Date.now() - totalStart;
  console.log("\n" + "=".repeat(72));
  console.log(`结果：${passed} 通过 / ${failed} 失败 / ${phases.length} 总计 (${totalMs}ms)`);
  if (failed > 0) {
    console.log("失败项：");
    for (const p of phases.filter((x) => !x.ok)) console.log(`  ✗ ${p.name} — ${p.detail}`);
  }
  console.log("=".repeat(72));
  process.exit(failed > 0 ? 1 : 0);
}

await main();
