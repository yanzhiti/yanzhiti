import { existsSync, unlinkSync, chmodSync, writeFileSync } from "fs";
import {
  controlSocketCandidates,
  controlSocketPath,
  controlTcpPortPath,
  controlTcpTokenPath,
} from "./paths";
import { tcpTokenOk } from "./control-token";
import { getWindowRef, markQuitRequested } from "./window";
import * as ServerManager from "./server-manager";
import * as Gateway from "./gateway";
import * as Yanzhiti07Sidecar from "./yanzhiti07-sidecar";
import { getSetting, updateSettings, getAllSettings, getActiveServerPort } from "./db/settings";
import {
  listInstalledModels,
  setActiveModel,
  getActiveModelPath,
  slugModelFileName,
} from "./model-store";
import { downloadManager } from "./download-manager";
import { isValidRepoId, modelDestPath } from "./modelscope";
import { updateState } from "./updates";
import { setOwnControlSocket } from "./update-converge";
import {
  appLogInfo,
  appLogPath,
  clearAppLog,
  log,
  logEvent,
  readAppLogs,
  type AppLogLevel,
} from "./app-log";
import * as Memory from "./memory";
import * as Headless from "./agent-headless";
import * as CloudProviders from "./cloud-providers";
import * as Proxy from "./proxy";
import * as FileMount from "./file-mount";
import { applyIslandSettings } from "./island-window";
import {
  startBenchmark,
  getBenchmarkRun,
  cancelBenchmark,
  listBenchmarkRecords,
} from "./benchmark";

/**
 * `yanzhiti` CLI 与应用的本地控制通道（Unix domain socket）。
 *
 * socket 文件即"应用是否在运行"的标志：CLI 先尝试连接，失败才用 `open`
 * 拉起应用。协议为 HTTP over unix socket，POST JSON `{ cmd, payload }`，
 * 响应 `{ ok, data | error }`。只监听本机用户目录下的 socket，权限 0600，
 * 无网络暴露。
 */

export type ControlRequest = { cmd: string; payload?: Record<string, unknown> };

export type ControlResponse = { ok: boolean; data?: unknown; error?: string };

let server: ReturnType<typeof Bun.serve> | undefined;
/** Windows 回环 TCP 通道（Node.js 无法连 AF_UNIX reparse point 的替代通道）。 */
let tcpServer: ReturnType<typeof Bun.serve> | undefined;
/** TCP 回环通道的鉴权 token（每次启动随机生成；Unix socket 通道不需要 —— 文件权限即认证）。 */
let tcpToken = "";

/**
 * Unix socket 绑定失败时，TCP 回环通道成为唯一控制入口 —— 此时它不能再静默失败，
 * 必须按项目「任何子系统失败都进统一日志」的规则记 error，否则 CLI/外部脚本失联却无从排查。
 */
function logTcpChannelFailure(stage: "bind" | "persist", err: unknown): void {
  const unixUp = server != null;
  logEvent({
    level: unixUp ? "warn" : "error",
    source: "app",
    event: unixUp ? `control.tcp.${stage}_failed` : `control.tcp.${stage}_failed_sole_channel`,
    message:
      `Windows TCP 控制通道${stage === "bind" ? "绑定" : "端口/token 落盘"}失败：` +
      `${err instanceof Error ? err.message : String(err)}` +
      (unixUp
        ? "（Unix socket 正常，影响有限）"
        : "（Unix socket 也未绑定成功，控制通道完全不可用）"),
  });
}


/** 供 CLI / 外部脚本发现备用 socket：主路径连不上时按同一序列逐个探测。 */
export { controlSocketCandidates } from "./paths";

function cloudModelsFromSettings(): unknown[] {
  try {
    const raw = getAllSettings().CLOUD_MODELS ?? "";
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export async function handleControlRequest(req: ControlRequest): Promise<ControlResponse> {
  const payload = req.payload ?? {};
  const win = () => getWindowRef();

  switch (req.cmd) {
    case "ping":
      return { ok: true, data: { version: updateState.currentVersion, pid: process.pid } };

    case "activate":
      win()?.show();
      return { ok: true };

    case "prepareUpdate": {
      // 更新前收敛：请求本实例让位退出。主窗口的 close 语义已改成「隐藏保留灵动岛」，
      // 所以这里必须走真正的退出链（before-quit 里有完整清理），而不是 target.close()。
      // 先回包再退，否则请求方收不到响应。
      setTimeout(() => {
        try {
          markQuitRequested("update-converge");
          // Electrobun 把 process.exit 接管为「先发 before-quit 再退」，与托盘退出同一条路径。
          process.exit(0);
        } catch (err) {
          logEvent({
            level: "error",
            source: "app",
            event: "update.converge.exit_failed",
            message: `收到更新让位请求但退出失败：${err instanceof Error ? err.message : String(err)}`,
          });
        }
      }, 100);
      return { ok: true };
    }

    case "navigate": {
      const path = String(payload.path ?? "");
      if (!path) return { ok: false, error: "缺少 path" };
      win()?.show();
      try {
        win().webview.rpc?.send.navigate({ path });
      } catch (err) {
        return { ok: false, error: String(err) };
      }
      return { ok: true };
    }

    case "status": {
      const gateway = Gateway.getGatewayStatus();
      return {
        ok: true,
        data: {
          server: {
            status: ServerManager.getStatus(),
            pid: ServerManager.getPid(),
            host: getSetting("SERVER_HOST") || "127.0.0.1",
            // 多实例下活动模型的端口未必等于引擎设置端口（见 model-servers.ts）。
            port: Number(getActiveServerPort()),
            engine: getSetting("INFERENCE_ENGINE") || "llama.cpp",
            logs: ServerManager.getLogs().slice(-8000),
            error: ServerManager.getLastError() || undefined,
          },
          gateway: { ...gateway },
          mode: getSetting("SERVER_MODE"),
          version: updateState.currentVersion,
        },
      };
    }

    case "serverStart": {
      const result = await ServerManager.startServer();
      return {
        ok: result.ok,
        error: result.error,
        data: { status: ServerManager.getStatus(), pid: ServerManager.getPid() },
      };
    }

    case "serverStop": {
      await ServerManager.stopServer();
      return { ok: true, data: { status: ServerManager.getStatus() } };
    }

    case "serverRestart": {
      const result = await ServerManager.restartServer();
      return {
        ok: result.ok,
        error: result.error,
        data: { status: ServerManager.getStatus(), pid: ServerManager.getPid() },
      };
    }

    case "serverLogs":
      return { ok: true, data: { logs: ServerManager.getLogs() } };

    case "serverClearLogs": {
      ServerManager.clearLogs();
      return { ok: true };
    }

    // 统一应用日志：`yanzhiti logs` / `yanzhiti diag` / 外部诊断工具都走这里。
    // 应用在跑时读内存 + 文件（含上次运行留下的记录），见 app-log.ts。
    /**
     * 无头跑一个 Agent 回合（`yanzhiti agent run`）。
     * 流式形态（payload.stream）在 startControlServer 的 fetch 里直接返回 NDJSON，
     * 不经过这里 —— 这里的返回是"一次拿结果"的形态。
     */
    case "agentRun": {
      const prompt = String(payload.prompt ?? "").trim();
      if (!prompt) return { ok: false, error: "缺少 prompt" };
      if (payload.mode !== undefined && !Headless.isHeadlessMode(payload.mode)) {
        return { ok: false, error: `mode 只能是 ${Headless.HEADLESS_MODES.join(" / ")}` };
      }
      const result = await Headless.runHeadlessAgent({
        prompt,
        workspace: typeof payload.workspace === "string" ? payload.workspace : undefined,
        mode: Headless.isHeadlessMode(payload.mode) ? payload.mode : "agent",
        conversationId: Number(payload.conversationId) || undefined,
      });
      return { ok: result.ok, data: result, error: result.error };
    }

    case "logs": {
      const query = {
        level: typeof payload.level === "string" ? (payload.level as AppLogLevel) : undefined,
        source: typeof payload.source === "string" ? payload.source : undefined,
        event: typeof payload.event === "string" ? payload.event : undefined,
        search: typeof payload.search === "string" ? payload.search : undefined,
        since: typeof payload.since === "number" ? payload.since : undefined,
        limit: Number.isFinite(Number(payload.limit)) ? Number(payload.limit) : undefined,
        oldestFirst: payload.oldestFirst === true,
      };
      return {
        ok: true,
        data: { entries: readAppLogs(query), path: appLogPath(), info: appLogInfo() },
      };
    }

    case "logsClear": {
      const { cleared } = clearAppLog();
      return { ok: true, data: { cleared } };
    }

    case "logsPath":
      return { ok: true, data: appLogInfo() };

    case "launchCommand": {
      const modelOverride = typeof payload.model === "string" ? payload.model : undefined;
      const result = await ServerManager.getLaunchCommand(modelOverride);
      return { ok: true, data: result };
    }

    case "checkBinary":
      return { ok: true, data: ServerManager.checkBinaryExists() };

    case "downloadsList":
      return { ok: true, data: { tasks: downloadManager.list() } };

    case "downloadsResume": {
      // 把所有 paused / failed 的下载任务重新入队（磁盘空间恢复后可一键续传）。
      const tasks = downloadManager.list();
      const resumed: string[] = [];
      for (const t of tasks) {
        if ((t.status === "paused" || t.status === "failed") && downloadManager.resume(t.id)) {
          resumed.push(t.fileName);
        }
      }
      return { ok: true, data: { resumed, total: tasks.length } };
    }

    case "downloadsStart": {
      const repo = String(payload.repo ?? "");
      const fileName = String(payload.fileName ?? "");
      if (!repo || !fileName) return { ok: false, error: "缺少 repo / fileName" };
      // 控制套接字同样来自外部进程，入口就拒绝穿越，不等下游 destPath 兜底。
      if (!isValidRepoId(repo) || !modelDestPath(repo, fileName)) {
        return { ok: false, error: "非法的下载路径" };
      }
      const sizeHint = Number(payload.size);
      const task = downloadManager.start(
        repo,
        fileName,
        typeof payload.category === "string" ? (payload.category as never) : undefined,
        (payload.source as "modelscope" | "huggingface") ?? "modelscope",
        {
          size: Number.isFinite(sizeHint) && sizeHint > 0 ? sizeHint : null,
          explicit: payload.explicit === true,
        },
      );
      return { ok: true, data: { task } };
    }

    case "gatewayStart": {
      const result = await Gateway.startGateway();
      return { ok: result.ok, error: result.error, data: { ...Gateway.getGatewayStatus() } };
    }

    case "gatewayStop": {
      await Gateway.stopGateway();
      return { ok: true, data: { ...Gateway.getGatewayStatus() } };
    }

    case "gatewayRestart": {
      const result = await Gateway.restartGateway();
      return { ok: result.ok, error: result.error, data: { ...Gateway.getGatewayStatus() } };
    }

    case "gatewayStatus":
      return {
        ok: true,
        data: { ...Gateway.getGatewayStatus(), apiKey: Gateway.getGatewayApiKey() },
      };

    // 方案 B 最小 PoC：只读探针，调 YANZHITI07 的 GET /api/rsi/status（不写账本/不调模型）。
    case "yanzhiti07Probe": {
      const probe = await Yanzhiti07Sidecar.probeYanzhiti07RsiStatus();
      return { ok: probe.ok, error: probe.error, data: probe as unknown as Record<string, unknown> };
    }

    case "yanzhiti07Status":
      return {
        ok: true,
        data: Yanzhiti07Sidecar.getYanzhiti07Status() as unknown as Record<string, unknown>,
      };

    // 记忆写回通道：yanzhiti memory add / yanzhiti-desk-memory MCP 桥接在应用运行时走这里，
    // 与应用内 Agent 工具写的是同一个库。
    case "memoryAdd": {
      const content = typeof payload.content === "string" ? payload.content : "";
      if (!content.trim()) return { ok: false, error: "content is required" };
      const outcome = await Memory.saveAgentMemory({
        content,
        category: typeof payload.category === "string" ? (payload.category as never) : undefined,
        tags: Array.isArray(payload.tags) ? payload.tags.map(String) : undefined,
        sourceRef: typeof payload.sourceRef === "string" ? payload.sourceRef : "cli",
      });
      if (!outcome.ok) return { ok: false, error: outcome.error };
      return { ok: true, data: { memory: outcome.result.memory, action: outcome.result.action } };
    }
    case "memorySearch": {
      const query = typeof payload.query === "string" ? payload.query : "";
      const limit = typeof payload.limit === "number" ? payload.limit : 8;
      const hits = await Memory.searchMemories(query, { limit, scope: "all" });
      return { ok: true, data: { memories: hits } };
    }
    case "memoryList": {
      const status = typeof payload.status === "string" ? (payload.status as never) : "open";
      return { ok: true, data: { memories: Memory.listMemories({ status, scope: "all" }) } };
    }
    case "memoryStats":
      return { ok: true, data: Memory.memoryStats() as unknown as Record<string, unknown> };
    case "memoryMaintain": {
      const result = await Memory.runMemoryMaintenance();
      return { ok: true, data: { ...result } };
    }
    case "memoryForget": {
      const id = Number(payload.id ?? 0);
      if (!Number.isFinite(id) || id <= 0) return { ok: false, error: "id is required" };
      return {
        ok: true,
        data: {
          deleted: Memory.deleteMemory(id, {
            actor: "control",
            reason: typeof payload.reason === "string" ? payload.reason : null,
          }),
        },
      };
    }
    case "memorySetStatus": {
      const id = Number(payload.id ?? 0);
      const status = String(payload.status ?? "");
      if (!Number.isFinite(id) || id <= 0) return { ok: false, error: "id is required" };
      if (!["active", "pending", "archived", "superseded", "deleted"].includes(status))
        return { ok: false, error: "invalid status" };
      Memory.setMemoryStatus(id, status as never);
      return { ok: true, data: { id, status } };
    }
    case "memoryPending":
      return { ok: true, data: { memories: Memory.pendingMemories() } };
    case "memoryExport":
      return { ok: true, data: Memory.exportMemories() as unknown as Record<string, unknown> };
    case "memoryImport": {
      const result = await Memory.importMemories(payload.payload);
      return { ok: true, data: { ...result, errors: result.errors.slice(0, 5) } };
    }

    // 基准测速：yanzhiti benchmark 走这里（应用内 UI 与 CLI 共用同一任务单例与历史表）。
    case "benchmark": {
      const contexts = Array.isArray(payload.contexts)
        ? payload.contexts.map(Number).filter((n) => Number.isFinite(n))
        : undefined;
      const result = startBenchmark({
        model: typeof payload.model === "string" ? payload.model : "",
        providerId: typeof payload.providerId === "string" ? payload.providerId : undefined,
        genLength: Number(payload.genLength) || undefined,
        batchSize: Number(payload.batchSize) || undefined,
        temperature: Number.isFinite(Number(payload.temperature))
          ? Number(payload.temperature)
          : undefined,
        contexts,
      });
      if ("error" in result) return { ok: false, error: result.error };
      return { ok: true, data: { runId: result.runId } };
    }
    case "benchmarkRun": {
      return { ok: true, data: { run: getBenchmarkRun(String(payload.runId ?? "")) } };
    }
    case "benchmarkCancel": {
      return { ok: true, data: cancelBenchmark(String(payload.runId ?? "")) };
    }
    case "benchmarkRecords": {
      return { ok: true, data: { records: listBenchmarkRecords() } };
    }
    // --cloud 服务商解析用：cloud_providers 表（明文 key 不回传 CLI，只给掩码）。
    case "cloudProviders": {
      return { ok: true, data: CloudProviders.listCloudProvidersForDisplay() };
    }

    case "models": {
      const activePath = getActiveModelPath();
      const installed = listInstalledModels().map((m) => ({
        ...m,
        servedName: slugModelFileName(m.fileName),
        isActive: m.path === activePath,
      }));
      return {
        ok: true,
        data: {
          installed,
          cloud: cloudModelsFromSettings(),
          cloudProvider: getAllSettings().CLOUD_PROVIDER ?? "",
          mode: getSetting("SERVER_MODE"),
          activePath,
        },
      };
    }

    case "setActiveModel": {
      const path = String(payload.path ?? "");
      const result = setActiveModel(path);
      return { ok: result.ok, error: result.error };
    }

    case "getSettings":
      return { ok: true, data: getAllSettings() };

    case "updateSettings": {
      const values = payload.settings;
      if (!values || typeof values !== "object") {
        return { ok: false, error: "缺少 settings 对象" };
      }
      updateSettings(values as Record<string, string>);
      // 代理设置（`yanzhiti` 也能改）改完立刻生效，不用等下次启动。
      if (Object.keys(values as Record<string, string>).some((key) => key.startsWith("PROXY_"))) {
        Proxy.applyProxySettings();
      }
      if (Object.keys(values as Record<string, string>).some((key) => key.startsWith("ISLAND_"))) {
        applyIslandSettings();
      }
      return { ok: true };
    }

    case "mountsList":
      return { ok: true, data: { mounts: FileMount.listMounts() } };

    case "mountsUnmount": {
      const mountId = String(payload.mountId ?? "");
      const ok = FileMount.unmountFile(mountId);
      return { ok, data: { ok } };
    }

    case "mountsClear": {
      const count = FileMount.clearMounts();
      return { ok: true, data: { count } };
    }

    default:
      return { ok: false, error: `unknown command: ${req.cmd}` };
  }
}

/** Probe whether something is already listening on the socket (another instance). */
async function isSocketLive(sockPath: string): Promise<boolean> {
  if (!existsSync(sockPath)) return false;
  try {
    const res = await fetch("http://control", {
      unix: sockPath,
      method: "POST",
      body: JSON.stringify({ cmd: "ping" }),
      signal: AbortSignal.timeout(1500),
    });
    return res.ok;
  } catch {
    return false;
  }
}

/**
 * 单实例预检：同一数据目录已经有主进程在监听 control socket 时，第二个实例必须
 * 在产生副作用（媒体端口、窗口、后台任务）之前退出。只看 socket **文件**不够 ——
 * 崩溃的实例会留下残留文件，所以这里必须真实 ping 一次。
 *
 * Windows 上活实例未必绑在主路径（残留占用时会退到 .alt 系列，见 startControlServer），
 * 只 ping 主路径会漏判 → 第二个实例照常启动、双实例并行抢媒体端口。因此按候选序列逐个探测。
 */
export async function isAnotherInstanceRunning(): Promise<boolean> {
  for (const candidate of controlSocketCandidates()) {
    if (await isSocketLive(candidate)) return true;
  }
  return false;
}

/** 让已在运行的实例把主窗口显示出来（第二个实例退出前的最后一步）。 */
export async function activateExistingInstance(): Promise<boolean> {
  for (const candidate of controlSocketCandidates()) {
    if (!existsSync(candidate)) continue;
    try {
      const res = await fetch("http://control", {
        unix: candidate,
        method: "POST",
        body: JSON.stringify({ cmd: "activate" }),
        signal: AbortSignal.timeout(1500),
      });
      if (res.ok) return true;
    } catch {
      // 该候选连不上（多半是崩溃残留），继续试下一个
    }
  }
  return false;
}

/**
 * `agentRun` 的流式形态：每一行一个 JSON（NDJSON）——
 * 先是 `start`，中间是轨迹事件（可选正文增量），最后一行是 `result`。
 * 脚本可以边读边处理（`yanzhiti agent run --json` 就是这么用的）。
 */
function streamAgentRun(payload: Record<string, unknown>): Response {
  const prompt = String(payload.prompt ?? "").trim();
  const encoder = new TextEncoder();
  if (!prompt) {
    return new Response(
      `${JSON.stringify({ type: "result", ok: false, error: "缺少 prompt" })}\n`,
      { status: 400, headers: { "content-type": "application/x-ndjson" } },
    );
  }
  if (payload.mode !== undefined && !Headless.isHeadlessMode(payload.mode)) {
    return new Response(
      `${JSON.stringify({ type: "result", ok: false, error: `mode 只能是 ${Headless.HEADLESS_MODES.join(" / ")}` })}\n`,
      { status: 400, headers: { "content-type": "application/x-ndjson" } },
    );
  }

  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      const write = (line: Headless.HeadlessLine) => {
        try {
          controller.enqueue(encoder.encode(`${JSON.stringify(line)}\n`));
        } catch {
          // 客户端断开：后面的行没人要了，runHeadlessAgent 会照常跑完（会话仍落库）。
        }
      };
      void Headless.runHeadlessAgent({
        prompt,
        workspace: typeof payload.workspace === "string" ? payload.workspace : undefined,
        mode: Headless.isHeadlessMode(payload.mode) ? payload.mode : "agent",
        conversationId: Number(payload.conversationId) || undefined,
        onLine: write,
        includeChunks: payload.chunks === true,
      })
        .catch((error) => {
          write({
            type: "result",
            ok: false,
            conversationId: Number(payload.conversationId) || 0,
            messageId: null,
            text: "",
            error: error instanceof Error ? error.message : String(error),
            events: 0,
          });
        })
        .finally(() => {
          try {
            controller.close();
          } catch {
            // 已经关了
          }
        });
    },
  });
  return new Response(stream, { headers: { "content-type": "application/x-ndjson" } });
}

export async function startControlServer(): Promise<void> {
  const sockPath = controlSocketPath();
  const candidates = controlSocketCandidates();
  for (const candidate of candidates) {
    if (await isSocketLive(candidate)) {
      // 已有一个实例在监听（可能在备用路径）—— 不抢锁，直接复用（单实例语义）。
      console.log(`Control server already listening at ${candidate}`);
      return;
    }
  }
  if (existsSync(sockPath)) {
    try {
      unlinkSync(sockPath); // 残留的 stale socket
    } catch {
      // ignore
    }
  }
  const fetchHandler = async (req: Request): Promise<Response> => {
    if (req.method !== "POST") {
      return new Response("method not allowed", { status: 405 });
    }
    let body: ControlRequest;
    try {
      body = (await req.json()) as ControlRequest;
    } catch {
      return Response.json({ ok: false, error: "invalid json body" }, { status: 400 });
    }
    // 无头执行要能把事件"边跑边吐"给外部脚本：这一条走 NDJSON 流式响应，
    // 其余命令仍是「一次请求 → 一个 JSON」。
    if (body.cmd === "agentRun" && body.payload?.stream === true) {
      return streamAgentRun(body.payload);
    }
    const response = await handleControlRequest(body);
    return Response.json(response);
  };

  const bind = (path: string) => {
    // idleTimeout 默认 10 秒：`agent run --json` 的流式响应在模型思考 / 工具执行期间
    // 可能十几秒没有一个字节，会被服务端按「空闲」掐断，客户端报
    // "socket connection was closed unexpectedly"（run 本身在应用里照跑，但外部
    // 脚本拿不到后续事件）。控制通道全部由客户端主动发起且会主动关闭，关掉空闲超时无副作用。
    // 类型断言：bun-types 只在 HostnamePortServeOptions 里声明了 idleTimeout，
    // unix 监听走的是同一个 HTTP 空闲超时，这里补上（0 = 不限）。
    const options = { unix: path, fetch: fetchHandler, idleTimeout: 0 } as unknown as Parameters<
      typeof Bun.serve
    >[0];
    server = Bun.serve(options);

    setOwnControlSocket(path);
    chmodSync(path, 0o600);
    log.info({ source: "app", event: "control.listening", message: `控制通道已监听：${path}` });
    console.log(`Control server listening at ${path}`);
  };

  // Windows 上残留的 AF_UNIX socket 文件可能连 unlink 都 EPERM（reparse 点被
  // 系统层占住，重启前删不掉），且残留可以层层累积（上次实例也死在备用路径上）。
  // 所以按 主路径 → .alt → .alt2 → ... .alt8 逐个尝试，谁先绑定成功用谁。
  let lastError: unknown = null;
  let bound = false;
  for (const [i, candidate] of candidates.entries()) {
    if (bound) break;
    try {
      try {
        if (existsSync(candidate)) unlinkSync(candidate);
      } catch {
        // 删不掉就当它不存在（Bun.serve 的 unix 绑定会覆盖/新建）
      }
      bind(candidate);
      if (i > 0) {
        console.warn(`Primary control socket busy, using fallback: ${candidate}`);
      }
      bound = true;
    } catch (e) {
      lastError = e;
    }
  }
  if (!bound) {
    logEvent({
      level: "error",
      source: "app",
      event: "control.start.failed",
      message: lastError instanceof Error ? lastError.message : String(lastError),
      detail: {
        socket: sockPath,
        error: lastError,
      },
    });
    console.error("Failed to start control server:", lastError);
  }

  // Windows: Node.js 等非 Bun 运行时无法连接 AF_UNIX reparse point（stat/connect 均 EACCES），
  // 额外开一条 127.0.0.1 TCP 回环通道，端口号写入数据目录供外部进程发现。
  // ⚠️ TCP 端口对本机任意进程可达（没有 Unix socket 的 0600 文件权限兜底），因此每次
  // 启动生成随机 token 写入 control-tcp-token 文件，请求必须携带
  // `x-yanzhiti-control-token` 头 —— 消费端读同一目录下的 token 文件即可完成认证。
  if (process.platform === "win32") {
    try {
      tcpToken = crypto.randomUUID().replace(/-/g, "") + crypto.randomUUID().replace(/-/g, "");
      const authedFetchHandler = async (req: Request): Promise<Response> => {
        if (!tcpTokenOk(req, tcpToken)) {
          return Response.json(
            { ok: false, error: "missing or invalid control token" },
            { status: 403 },
          );
        }
        // token 已验证 —— Unix socket 那侧有 0600 文件权限兜底，TCP 这侧必须挡住 GET。
        // 放在鉴权之后：未授权请求不应得知端口的响应方法策略（信息最小化）。
        if (req.method !== "POST") {
          return new Response("method not allowed", { status: 405 });
        }
        return fetchHandler(req);
      };
      tcpServer = Bun.serve({
        hostname: "127.0.0.1",
        port: 0,
        fetch: authedFetchHandler,
        idleTimeout: 0,
      });
      try {
        // token 先落盘、端口后落盘：外部消费者按「端口文件在 → 去读 token」的顺序发现通道，
        // 反序会留下「端口可读但 token 缺失」的半初始化窗口（OpenMausBot 等 Node 消费端）。
        writeFileSync(controlTcpTokenPath(), tcpToken);
        writeFileSync(controlTcpPortPath(), String(tcpServer.port));
      } catch (e) {
        // 端口/token 没落盘 = 外部进程既发现不了通道也拿不到 token，等同通道不可用；
        // 但本进程仍持有 server 引用，stopControlServer 会正常清理。
        logTcpChannelFailure("persist", e);
      }
      log.info({
        source: "app",
        event: "control.tcp.listening",
        message: `控制 TCP 回环通道已监听：127.0.0.1:${tcpServer.port}（token 鉴权已启用）`,
      });
      console.log(`Control TCP listening at 127.0.0.1:${tcpServer.port}`);
    } catch (e) {
      console.error("Failed to start TCP control server:", e);
      logTcpChannelFailure("bind", e);
    }
  }
}

export function stopControlServer(): void {
  try {
    server?.stop(true);
  } catch {
    // ignore
  }
  server = undefined;

  try {
    tcpServer?.stop(true);
  } catch {
    // ignore
  }
  tcpServer = undefined;
  const portFile = controlTcpPortPath();
  if (existsSync(portFile)) {
    try {
      unlinkSync(portFile);
    } catch {
      // ignore
    }
  }
  // token 一并作废删除：停止后端口文件与 token 都指向不存在的通道，避免误导消费端。
  tcpToken = "";
  const tokenFile = controlTcpTokenPath();
  if (existsSync(tokenFile)) {
    try {
      unlinkSync(tokenFile);
    } catch {
      // ignore
    }
  }

  setOwnControlSocket(undefined);
  const sockPath = controlSocketPath();
  if (existsSync(sockPath)) {
    try {
      unlinkSync(sockPath);
    } catch {
      // ignore
    }
  }
}
