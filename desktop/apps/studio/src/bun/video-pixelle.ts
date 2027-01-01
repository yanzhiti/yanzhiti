import { existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from "fs";
import path from "path";

import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { db } from "./db";
import { videoRecords } from "./db/schema";
import { eq } from "drizzle-orm";
import { getDataDir } from "./paths";
import { getImagesBaseDir } from "./image-server";
import { detectPython, getPythonVersion as getPyInfo } from "./python-detect";
import * as CloudProviders from "./cloud-providers";
import { spawn, spawnSync } from "./proc";

/**
 * Pixelle-Video 本地视频生成引擎 —— 第三个视频后端（"pixelle"）。
 *
 * 形态：单进程常驻 Python worker（stdio JSON-lines 协议 v:1），完全复用
 * ppocr.ts / jev-engine.ts 已验证的 worker 模式。vendor 代码在
 * `src/bun/pixelle-lite/`（锁定上游 AIDC-AI/Pixelle-Video @ 848b054），
 * venv 在 `userData/engines/pixelle/`（同 paddleocr 引擎模式）。
 *
 * - 主进程零 import pixelle Python 代码；仅在选中该 backend 时才 spawn worker。
 * - worker 事件驱动更新 video_records（progress/done/err），替代轮询。
 * - 密钥仅通过 stdio init 下发、仅存 worker 内存，不落盘。
 * - 空闲 10 min 自动退出；单任务超时 30 min；进程树 kill（含 ffmpeg 子进程）。
 * - 功能开关：VIDEO_BACKEND = "pixelle"（默认关闭，Phase 1 不在 UI 暴露）。
 */

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

export type PixellePhase = "idle" | "installing" | "starting" | "ready" | "busy" | "error";

export type PixelleStatus = {
  pythonFound: boolean;
  pythonPath: string | null;
  /** pixelle_video 是否已装入 venv（可启动 worker）。 */
  engineInstalled: boolean;
  version: string;
  engineDir: string | null;
  workerRunning: boolean;
  phase: PixellePhase;
  phaseMessage: string;
  ffmpegFound: boolean;
  ffmpegPath: string | null;
};

/** 提交给 pixelle worker 的参数（由 video-gen.ts 的 submit 分支构造）。 */
export type PixelleSubmitParams = {
  /** 主题（generate 模式）或完整文案（fixed 模式）。 */
  text: string;
  /** generate = LLM 按主题生成文案；fixed = 直接切分给定文案。 */
  mode?: "generate" | "fixed";
  /** 场景数（generate 模式，默认 5）。 */
  nScenes?: number;
  /** 画面比例 → 模板 + 尺寸（默认 9:16 竖屏）。 */
  ratio?: string;
  /** TTS 音色（edge-tts，默认 zh-CN-YunjianNeural）。 */
  ttsVoice?: string;
  /** TTS 语速（默认 1.2）。 */
  ttsSpeed?: number;
  /** 模板风格（如 "1080x1920/static_default.html"）；空 = 按 ratio 选默认。 */
  frameTemplate?: string;
};

// ---------------------------------------------------------------------------
// 事件（安装日志 / 阶段），主进程转发到前端
// ---------------------------------------------------------------------------

type LogCallback = (text: string) => void;
const logListeners = new Set<LogCallback>();

export function onPixelleInstallLog(cb: LogCallback): () => void {
  logListeners.add(cb);
  return () => logListeners.delete(cb);
}

function emitLog(text: string): void {
  for (const cb of logListeners) {
    try {
      cb(text);
    } catch {}
  }
}

let currentPhase: PixellePhase = "idle";
let currentPhaseMessage = "";
type PhaseCallback = (phase: PixellePhase, message: string) => void;
const phaseListeners = new Set<PhaseCallback>();

export function onPixellePhase(cb: PhaseCallback): () => void {
  phaseListeners.add(cb);
  return () => phaseListeners.delete(cb);
}

function emitPhase(phase: PixellePhase, message: string): void {
  currentPhase = phase;
  currentPhaseMessage = message;
  for (const cb of phaseListeners) {
    try {
      cb(phase, message);
    } catch {}
  }
}

// ---------------------------------------------------------------------------
// 引擎目录 / Python 探测（Windows: venv Scripts\python.exe；POSIX: bin/python3）
// ---------------------------------------------------------------------------

function getEngineDir(): string {
  return getDataDir("engines", "pixelle");
}

function venvBinary(name: string): string {
  const sub = process.platform === "win32" ? "Scripts" : "bin";
  const suffix = process.platform === "win32" ? ".exe" : "";
  return path.join(getEngineDir(), sub, `${name}${suffix}`);
}

function getSearchPath(): string {
  const home = process.env.HOME ?? process.env.USERPROFILE ?? "";
  const extra =
    process.platform === "win32"
      ? [home ? `${home}\\Scripts` : "", home ? `${home}\\AppData\\Roaming\\uv` : ""]
      : [
          "/opt/homebrew/bin",
          "/usr/local/bin",
          home ? `${home}/.local/bin` : "",
          home ? `${home}/bin` : "",
        ];
  const current = process.env.PATH ?? "";
  return [...extra.filter(Boolean), current].join(path.delimiter);
}

/**
 * 找系统 Python。优先 3.11 / 3.12 / 3.10 —— 上游 pydantic v2 + edge-tts
 * 轮子主要覆盖 3.10–3.12，避开 3.13+（可能没有对应轮子导致安装失败）。
 */
async function findPython(): Promise<string | null> {
  const py = await detectPython({ minMinor: 10, maxMinor: 12 });
  return py?.path ?? null;
}

/** 读取 venv 里 pixelle_video 的可导入性（能 import 即视为已安装）。 */
async function getPixelleVersion(): Promise<string | null> {
  const py = venvBinary("python");
  if (!existsSync(py)) return null;
  try {
    const proc = spawnSync([py, "-c", "import pixelle_video; print('ok')"], {
      stdout: "pipe",
      stderr: "pipe",
      env: { ...process.env, PIXELLE_VIDEO_ROOT: pixelleVendorDir() },
    });
    if (proc.exitCode !== 0) return null;
    const out = proc.stdout.toString().trim();
    return out === "ok" ? "lite-848b054" : null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// ffmpeg 前置检查（合成阶段必需；找不到则 backend 报明确错误）
// ---------------------------------------------------------------------------

/** 找系统 ffmpeg（含引擎目录扩展 PATH）；找不到返回 null。 */
export function findFfmpeg(): string | null {
  return Bun.which("ffmpeg", { PATH: getSearchPath() });
}

// ---------------------------------------------------------------------------
// vendor 目录（bundled，electrobun.config.ts copy 登记）
// ---------------------------------------------------------------------------

function pixelleVendorDir(): string {
  // 落盘名必须是 "pxlite"（electrobun.config.ts copy 的 dest）：原名
  // "pixelle-lite" 会把 pixelle_video/services/api_services/*.py 的载荷路径
  // 顶到 101 字符，越过安装包自解包器的 100 字上限，构建直接被拦。
  return path.join(import.meta.dir, "pxlite");
}

function pixelleWorkerScript(): string {
  return path.join(pixelleVendorDir(), "worker.py");
}

// ---------------------------------------------------------------------------
// 一键安装引擎（uv venv + pip，默认源失败自动换清华镜像）
// ---------------------------------------------------------------------------

/** 「下载引擎」进行中的标记文件；重启后残留且引擎未装好 → 提示安装中断。 */
function installMarkerPath(): string {
  return path.join(getEngineDir(), ".installing");
}

/** 裁剪后的 8 个运行依赖（§1.3；edge-tts 锁 7.2.7 与上游一致）。 */
const PIXELLE_DEPS = [
  "httpx",
  "pydantic",
  "loguru",
  "pyyaml",
  "edge-tts==7.2.7",
  "openai",
  "pillow",
  "ffmpeg-python",
  "comfykit>=0.1.12",
];

let engineInstallInFlight: Promise<{ ok: boolean; error?: string }> | null = null;

export function installPixelleEngine(): Promise<{ ok: boolean; error?: string }> {
  if (engineInstallInFlight) return engineInstallInFlight;
  engineInstallInFlight = (async () => {
    emitPhase("installing", "");
    try {
      if (existsSync(installMarkerPath())) {
        emitLog("检测到上次安装中断，自动清理残留虚拟环境后重装…");
        cleanVenv();
      }
      mkdirSync(getEngineDir(), { recursive: true });
      writeFileSync(installMarkerPath(), String(Date.now()));
    } catch {
      // 标记写失败不影响安装
    }
    try {
      const r = await doInstallEngine();
      if (r.ok) {
        emitLog("Pixelle-Video 引擎安装成功");
        emitPhase("idle", "");
      } else {
        emitPhase("error", r.error ?? "安装失败");
      }
      return r;
    } finally {
      try {
        rmSync(installMarkerPath(), { force: true });
      } catch {}
      engineInstallInFlight = null;
    }
  })();
  return engineInstallInFlight;
}

/** 清掉引擎目录里的虚拟环境残留。 */
function cleanVenv(): void {
  try {
    for (const entry of readdirSync(getEngineDir())) {
      if (entry === ".installing") continue;
      rmSync(path.join(getEngineDir(), entry), { recursive: true, force: true });
    }
  } catch {
    // ignore：清不干净时 uv venv --clear 会兜底重建
  }
}

/** 清理引擎（删除虚拟环境），装坏后可重置重装。 */
export async function cleanupPixelleEngine(): Promise<{ ok: boolean; error?: string }> {
  if (engineInstallInFlight) {
    return { ok: false, error: "引擎正在安装中，请等安装结束后再清理" };
  }
  try {
    await stopPixelleWorker();
  } catch {
    // worker 未运行时忽略
  }
  cleanVenv();
  try {
    rmSync(installMarkerPath(), { force: true });
  } catch {}
  emitLog("已清理 Pixelle-Video 引擎残留，可重新点「下载引擎」安装");
  return { ok: true };
}

async function doInstallEngine(): Promise<{ ok: boolean; error?: string }> {
  const python = await findPython();
  if (!python) {
    return {
      ok: false,
      error:
        "未找到 python3，请先安装 Python 3.10–3.12（Windows: 官网下载，macOS: brew install python）",
    };
  }

  const engineDir = getEngineDir();
  const enginePython = venvBinary("python");
  const pyMinor = getPyInfo(python)?.minor ?? null;

  // venv 已存在但 Python 版本与目标不一致 → 删掉重建。
  if (existsSync(enginePython)) {
    const envMinor = getPyInfo(enginePython)?.minor ?? null;
    if (envMinor !== null && pyMinor !== null && envMinor !== pyMinor) {
      emitLog(`venv Python 3.${envMinor} 与目标 3.${pyMinor} 不一致，重建虚拟环境…`);
      try {
        rmSync(engineDir, { recursive: true, force: true });
      } catch (e) {
        return { ok: false, error: `重建虚拟环境失败：${e instanceof Error ? e.message : e}` };
      }
    }
  }

  const uv = Bun.which("uv", { PATH: getSearchPath() });

  // ---- 创建 venv ----
  if (!existsSync(enginePython)) {
    if (uv) {
      emitLog(`$ uv venv --clear --python ${python} ${engineDir}`);
      const venv = spawnSync([uv, "venv", "--clear", "--python", python, engineDir], {
        stdout: "pipe",
        stderr: "pipe",
      });
      if (venv.exitCode !== 0) {
        return { ok: false, error: venv.stderr.toString().slice(0, 500) || "创建虚拟环境失败" };
      }
    } else {
      emitLog(`$ ${python} -m venv --clear ${engineDir}`);
      const venv = spawnSync([python, "-m", "venv", "--clear", engineDir], {
        stdout: "pipe",
        stderr: "pipe",
      });
      if (venv.exitCode !== 0) {
        return { ok: false, error: venv.stderr.toString().slice(0, 500) || "创建虚拟环境失败" };
      }
    }
    try {
      writeFileSync(installMarkerPath(), String(Date.now()));
    } catch {}
  }

  // ---- 安装 8 个依赖（默认源失败自动换清华镜像重试） ----
  const mirror = "https://pypi.tuna.tsinghua.edu.cn/simple";
  const runInstall = async (indexArgs: string[]): Promise<number> => {
    const cmd = uv
      ? [uv, "pip", "install", "--python", enginePython, ...PIXELLE_DEPS, ...indexArgs]
      : [venvBinary("pip"), "install", ...PIXELLE_DEPS, ...indexArgs];
    emitLog(`$ ${cmd.join(" ")}`);
    const proc = spawn(cmd, { stdout: "pipe", stderr: "pipe" });
    await Promise.all([streamLines(proc.stdout), streamLines(proc.stderr, true)]);
    return await proc.exited;
  };

  let code = await runInstall([]);
  if (code !== 0) {
    emitLog(`默认 PyPI 源安装失败（退出码 ${code}），改用清华镜像重试…`);
    code = await runInstall(["-i", mirror]);
  }
  if (code !== 0) {
    logEvent({
      level: "error",
      source: "video",
      event: "video.pixelle.engine_install_failed",
      message: `pixelle 依赖安装失败（退出码 ${code}）`,
      detail: { exitCode: code },
    });
    return {
      ok: false,
      error: `依赖安装失败（退出码 ${code}）。可能是网络问题，请检查代理/网络后重试，详见安装日志。`,
    };
  }

  return { ok: true };
}

/** 逐行读取子进程输出并转发到安装日志。 */
async function streamLines(stream: ReadableStream<Uint8Array>, onError = false): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) emitLog((onError ? "[stderr] " : "") + line.trimEnd());
      }
    }
    if (buf.trim()) emitLog((onError ? "[stderr] " : "") + buf.trimEnd());
  } catch {
    // 流中断忽略
  }
}

// ---------------------------------------------------------------------------
// Worker 生命周期（spawn / stdio 协议 / idle 退出 / 进程树 kill）
// ---------------------------------------------------------------------------

/** spawn 配置 { stdout/stderr: "pipe", stdin: "pipe" } 时的子进程形态。 */
type PipeProc = {
  stdout: ReadableStream<Uint8Array>;
  stderr: ReadableStream<Uint8Array>;
  stdin: {
    write: (chunk: Uint8Array) => number | Promise<number>;
    flush?: () => void;
  };
  exited: Promise<number>;
  exitCode: number | null;
  pid: number;
  kill: () => void;
};

/** 在途任务：task_id → 记录 id + 超时定时器。 */
type PendingTask = {
  recordId: number;
  startedAt: number;
  timer: ReturnType<typeof setTimeout>;
};

type ActivePixelleWorker = {
  proc: PipeProc;
  /** init 的 ready 应答（一次性）。 */
  pendingReady: { resolve: () => void; reject: (e: Error) => void } | null;
  /** 在途任务（task_id → PendingTask）。 */
  tasks: Map<string, PendingTask>;
  lastActivity: number;
  idleTimer: ReturnType<typeof setTimeout> | null;
};

let activeWorker: ActivePixelleWorker | null = null;

/** 协议版本（与 worker.py PROTOCOL_VERSION 一致；拒收未知版本）。 */
const PROTOCOL_VERSION = 1;

/** 空闲自动退出时限（方案 §2.1：idle 10 min）。 */
const IDLE_TIMEOUT_MS = 10 * 60 * 1000;

/** 单任务超时上限（方案 §4 Phase 2：30 min）。 */

/** worker 启动（boot→ready）超时。 */
const WORKER_START_TIMEOUT_MS = 60_000;

function getActiveWorker(): ActivePixelleWorker | null {
  if (!activeWorker || activeWorker.proc.exitCode !== null) return null;
  return activeWorker;
}

/** 进度缓存：recordId → { progress, step, action }（poll 读取，不落库）。 */
const progressCache = new Map<number, { progress: number; step: string; action: string }>();

export function getPixelleProgress(recordId: number): number | null {
  return progressCache.get(recordId)?.progress ?? null;
}

/** 查询当前进度详情（step/action 供 UI 展示）。 */
export function getPixelleProgressDetail(
  recordId: number,
): { progress: number; step: string; action: string } | null {
  return progressCache.get(recordId) ?? null;
}

// ---------------------------------------------------------------------------
// LLM 配置解析（密钥仅内存，经 stdio init 下发）
// ---------------------------------------------------------------------------

type PixelleLlmConfig = {
  base_url: string;
  api_key: string;
  model: string;
};

/**
 * 解析 pixelle worker 的 LLM 配置。
 * 优先用 VIDEO_PIXELLE_LLM_PROVIDER_ID 指定的服务商；未配置则回落到
 * 当前对话模型（VLLM_API_BASE / VLLM_API_KEY / VLLM_MODEL_NAME）。
 */
function resolvePixelleLlm(): PixelleLlmConfig {
  const providerId = (getSetting("VIDEO_PIXELLE_LLM_PROVIDER_ID") || "").trim();
  if (providerId) {
    const provider = CloudProviders.resolveCloudProvider(providerId);
    if (provider && provider.baseUrl.trim()) {
      const model =
        (getSetting("VIDEO_PIXELLE_LLM_MODEL") || "").trim() || provider.models[0]?.id || "";
      return {
        base_url: provider.baseUrl.trim(),
        api_key: provider.apiKey.trim(),
        model,
      };
    }
  }
  // 回落：当前对话模型（本地推理服务器或已启用的云厂商）
  return {
    base_url: (getSetting("VLLM_API_BASE") || "").trim(),
    api_key: (getSetting("VLLM_API_KEY") || "").trim(),
    model: (getSetting("VLLM_MODEL_NAME") || "").trim(),
  };
}

// ---------------------------------------------------------------------------
// 比例 → 模板 / 尺寸映射
// ---------------------------------------------------------------------------

const PIXELLE_RATIO_MAP: Record<string, { template: string; videoTemplate?: string; width: number; height: number }> = {
  // width/height = 本地媒体生成尺寸，不是成片尺寸（成片尺寸由 frame_template 目录名决定，
  // 9:16 固定 1080x1920）。Wan 14B fp8 在 16GB 显存上按 1080x1920 生成会反复换页，
  // 单条 5s 片段要十几分钟；480x832 已是原生 9:16，拼接时按 contain 铺满即可。
  "9:16": { template: "1080x1920/static_default.html", videoTemplate: "1080x1920/video_default.html", width: 480, height: 832 },
  "16:9": { template: "1920x1080/image_full.html", width: 1920, height: 1080 },
  "1:1": { template: "1080x1080/image_minimal_framed.html", width: 1080, height: 1080 },
};

/** Pixelle 本地 ComfyUI 工作流（空 = 静态模板，不生成媒体）。 */
function pixelleMediaWorkflow(): string {
  return (getSetting("VIDEO_PIXELLE_MEDIA_WORKFLOW") || "").trim();
}

/** 配置了本地媒体工作流时，本地生成慢，放宽单任务超时。 */
function pixelleTaskTimeoutMs(): number {
  return pixelleMediaWorkflow() ? 120 * 60 * 1000 : 30 * 60 * 1000;
}

// ---------------------------------------------------------------------------
// stdio 协议封装
// ---------------------------------------------------------------------------

async function workerSend(obj: Record<string, unknown>): Promise<void> {
  const w = activeWorker;
  if (!w) throw new Error("pixelle worker 未运行");
  await w.proc.stdin.write(new TextEncoder().encode(JSON.stringify(obj) + "\n"));
  w.proc.stdin.flush?.();
}

function handleWorkerLine(line: string): void {
  const w = activeWorker;
  if (!w) return;
  let obj: {
    v?: number;
    type?: string;
    task_id?: string;
    progress?: number;
    step?: string;
    action?: string;
    event_type?: string;
    frame_current?: number;
    frame_total?: number;
    video_path?: string;
    duration?: number;
    file_size?: number;
    error?: string;
    traceback?: string;
    pipelines?: string[];
    project?: string;
  };
  try {
    obj = JSON.parse(line);
  } catch {
    return;
  }
  // 协议版本检查：拒收未知版本（防止 vendor 升级后协议错配静默出错）
  if (obj.v !== PROTOCOL_VERSION) {
    logEvent({
      level: "warn",
      source: "video",
      event: "video.pixelle.protocol_mismatch",
      message: `收到未知协议版本 ${obj.v}（期望 ${PROTOCOL_VERSION}），已丢弃`,
    });
    return;
  }

  w.lastActivity = Date.now();
  resetIdleTimer(w);

  switch (obj.type) {
    case "boot":
      // worker 进程已存活（等 init 后的 ready）
      break;
    case "ready": {
      emitPhase("ready", `worker 就绪（pipelines: ${obj.pipelines?.join(", ") ?? "?"}）`);
      const r = w.pendingReady;
      w.pendingReady = null;
      r?.resolve();
      break;
    }
    case "pong":
      break;
    case "progress": {
      const taskId = obj.task_id ?? "";
      const task = w.tasks.get(taskId);
      if (task) {
        const progress =
          typeof obj.progress === "number" ? Math.max(0, Math.min(1, obj.progress)) : 0;
        progressCache.set(task.recordId, {
          progress,
          step: obj.step ?? obj.event_type ?? "",
          action: obj.action ?? "",
        });
        if (w.tasks.size > 0)
          emitPhase("busy", `${obj.step ?? obj.event_type ?? ""} ${obj.action ?? ""}`);
      }
      break;
    }
    case "done": {
      const taskId = obj.task_id ?? "";
      const task = w.tasks.get(taskId);
      if (task) {
        clearTimeout(task.timer);
        w.tasks.delete(taskId);
        progressCache.delete(task.recordId);
        // video_path 是宿主下发的绝对路径 → 转成 images 相对 ref
        const videoPath = obj.video_path ?? "";
        const ref = absoluteToVideoRef(videoPath);
        try {
          db.update(videoRecords)
            .set({
              status: "done",
              videoPath: ref,
              duration: obj.duration ? Math.round(obj.duration) : null,
            })
            .where(eq(videoRecords.id, task.recordId))
            .run();
        } catch (e) {
          logEvent({
            level: "error",
            source: "video",
            event: "video.pixelle.db_update_failed",
            message: `done 事件写库失败：${e instanceof Error ? e.message : e}`,
            detail: { recordId: task.recordId },
          });
        }
        logEvent({
          level: "info",
          source: "video",
          event: "video.pixelle.done",
          message: "Pixelle 视频生成完成",
          detail: {
            recordId: task.recordId,
            duration: obj.duration ?? null,
            fileSize: obj.file_size ?? null,
          },
        });
      }
      if (w.tasks.size === 0) emitPhase("ready", "");
      break;
    }
    case "err": {
      const taskId = obj.task_id ?? "";
      const task = w.tasks.get(taskId);
      const errMsg = obj.error ?? "worker 错误";
      if (task) {
        clearTimeout(task.timer);
        w.tasks.delete(taskId);
        progressCache.delete(task.recordId);
        try {
          db.update(videoRecords)
            .set({ status: "failed", error: errMsg })
            .where(eq(videoRecords.id, task.recordId))
            .run();
        } catch {}
        logEvent({
          level: "error",
          source: "video",
          event: "video.pixelle.task_failed",
          message: errMsg,
          detail: { recordId: task.recordId, traceback: obj.traceback?.slice(0, 2000) ?? null },
        });
      } else {
        // 无 task_id 的 err（如 init 失败、JSON 解析错误）
        emitPhase("error", errMsg);
        logEvent({
          level: "error",
          source: "video",
          event: "video.pixelle.worker_error",
          message: errMsg,
          detail: { traceback: obj.traceback?.slice(0, 2000) ?? null },
        });
      }
      if (w.tasks.size === 0) emitPhase("ready", "");
      break;
    }
    case "bye":
      // worker 主动退出（shutdown 应答）
      break;
  }
}

/** 绝对路径 → images 目录下的 videos/ 相对 ref（防目录穿越）。 */
function absoluteToVideoRef(absPath: string): string {
  const base = getImagesBaseDir();
  const resolved = path.resolve(absPath);
  if (resolved.startsWith(base + path.sep)) {
    return path.relative(base, resolved).replace(/\\/g, "/");
  }
  // 不在 images 目录下（不应发生）—— 尝试复制过来
  return `videos/${path.basename(absPath)}`;
}

function pumpWorkerStreams(): void {
  const w = activeWorker;
  if (!w) return;
  const dec = new TextDecoder();
  let buf = "";
  (async () => {
    const reader = w.proc.stdout.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) handleWorkerLine(line.trim());
      }
    }
    buf += dec.decode();
    if (buf.trim()) handleWorkerLine(buf.trim());
  })();
  // stderr 是 loguru 日志，转发到安装日志便于排查
  void streamLines(w.proc.stderr, true);
}

// ---------------------------------------------------------------------------
// idle 超时 / 进程树 kill
// ---------------------------------------------------------------------------

function resetIdleTimer(w: ActivePixelleWorker): void {
  if (w.idleTimer) clearTimeout(w.idleTimer);
  w.idleTimer = setTimeout(() => {
    if (w.tasks.size === 0) {
      emitLog("Pixelle worker 空闲超过 10 分钟，自动退出");
      void stopPixelleWorker();
    }
  }, IDLE_TIMEOUT_MS);
}

/** 杀进程树（Windows: taskkill /T /F 含 ffmpeg 子进程；POSIX: kill 进程组）。 */
function killWorkerTree(w: ActivePixelleWorker): void {
  try {
    if (process.platform === "win32") {
      spawnSync(["taskkill", "/PID", String(w.proc.pid), "/F", "/T"], {
        stdout: "pipe",
        stderr: "pipe",
      });
    } else {
      w.proc.kill();
    }
  } catch {
    try {
      w.proc.kill();
    } catch {}
  }
}

// ---------------------------------------------------------------------------
// 启动 / 停止 worker
// ---------------------------------------------------------------------------

/**
 * 确保 worker 已启动并完成 init（spawn → boot → init → ready）。
 * 已在运行则直接返回。密钥经 init 下发，仅存 worker 内存。
 */
async function ensureWorker(): Promise<void> {
  const cur = getActiveWorker();
  if (cur) return;

  const py = venvBinary("python");
  if (!existsSync(py)) {
    throw new Error("Pixelle 引擎未安装，请先在设置中点击「下载引擎」");
  }
  if (!existsSync(pixelleWorkerScript())) {
    throw new Error("worker.py 不存在（打包 copy 登记缺失），请重新安装应用");
  }
  const ffmpeg = findFfmpeg();
  if (!ffmpeg) {
    throw new Error("未找到 ffmpeg，请先安装 ffmpeg 并加入 PATH（合成阶段必需）");
  }

  emitPhase("starting", "启动 Pixelle worker…");
  let proc: PipeProc;
  try {
    proc = spawn([py, pixelleWorkerScript()], {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "pipe",
      env: {
        ...process.env,
        PIXELLE_VIDEO_ROOT: pixelleVendorDir(),
        // 确保 worker 的 ffmpeg 子进程能找到 ffmpeg
        PATH: getSearchPath(),
      },
    }) as unknown as PipeProc;
  } catch (e) {
    const err = `启动 worker 失败：${e instanceof Error ? e.message : e}`;
    emitPhase("error", err);
    throw new Error(err, { cause: e });
  }

  activeWorker = {
    proc,
    pendingReady: null,
    tasks: new Map(),
    lastActivity: Date.now(),
    idleTimer: null,
  };
  const w = activeWorker;
  pumpWorkerStreams();
  resetIdleTimer(w);

  // worker 意外退出 → 兜底：标记所有在途任务失败
  void proc.exited.then((code) => {
    if (activeWorker !== w) return; // 已被 stopPixelleWorker 主动清理
    activeWorker = null;
    for (const [, task] of w.tasks) {
      clearTimeout(task.timer);
      progressCache.delete(task.recordId);
      try {
        db.update(videoRecords)
          .set({ status: "failed", error: `worker 进程提前退出（退出码 ${code}）` })
          .where(eq(videoRecords.id, task.recordId))
          .run();
      } catch {}
    }
    w.tasks.clear();
    emitPhase("idle", "");
  });

  // 发送 init（LLM 配置 + TTS 默认）
  const llm = resolvePixelleLlm();
  if (!llm.base_url) {
    await stopPixelleWorker();
    throw new Error(
      "Pixelle 需要 LLM 配置：请在设置里选择一个已启用的模型服务商，或配置本地推理服务器",
    );
  }
  const readyPromise = new Promise<void>((resolve, reject) => {
    w.pendingReady = { resolve, reject };
  });
  try {
    await workerSend({
      type: "init",
      config: {
        llm: { api_key: llm.api_key, base_url: llm.base_url, model: llm.model },
        comfyui: {
          comfyui_url: (getSetting("VIDEO_PIXELLE_COMFY_URL") || "http://127.0.0.1:8188").trim(),
          comfyui_api_key: (getSetting("VIDEO_PIXELLE_COMFY_API_KEY") || "").trim(),
          tts: {
            inference_mode: "local",
            local: {
              voice: (getSetting("VIDEO_PIXELLE_TTS_VOICE") || "zh-CN-YunjianNeural").trim(),
              speed: Number(getSetting("VIDEO_PIXELLE_TTS_SPEED") || "1.2"),
            },
          },
          video: { default_workflow: pixelleMediaWorkflow() },
        },
      },
    });
  } catch (e) {
    await stopPixelleWorker();
    throw new Error(`发送 init 失败：${e instanceof Error ? e.message : e}`, { cause: e });
  }

  // ready 超时兜底
  let startTimer: ReturnType<typeof setTimeout> | undefined;
  try {
    await Promise.race([
      readyPromise,
      new Promise<void>((_, reject) => {
        startTimer = setTimeout(
          () => reject(new Error("worker 启动超时（60s），可能是依赖缺失或 Python 版本不兼容")),
          WORKER_START_TIMEOUT_MS,
        );
      }),
    ]);
  } catch (e) {
    await stopPixelleWorker();
    throw e instanceof Error ? e : new Error(String(e));
  } finally {
    if (startTimer) clearTimeout(startTimer);
  }
}

/** 停止常驻 worker（graceful shutdown → 3s 后进程树 kill）。 */
export async function stopPixelleWorker(): Promise<{ ok: boolean }> {
  const w = activeWorker;
  activeWorker = null;
  if (w?.idleTimer) clearTimeout(w.idleTimer);
  emitPhase("idle", "");
  if (!w) return { ok: true };
  try {
    await w.proc.stdin.write(new TextEncoder().encode(JSON.stringify({ type: "shutdown" }) + "\n"));
    w.proc.stdin.flush?.();
  } catch {}
  const t = setTimeout(() => killWorkerTree(w), 3000);
  try {
    await w.proc.exited;
  } catch {}
  clearTimeout(t);
  return { ok: true };
}

// ---------------------------------------------------------------------------
// 提交（由 video-gen.ts 的 pixelle 分支调用；事件驱动更新 DB）
// ---------------------------------------------------------------------------

/**
 * 驱动一个 pixelle 视频生成任务：确保 worker 运行 → 发 submit →
 * progress/done/err 事件由 handleWorkerLine 直接更新 video_records。
 * 此函数在 submit 后立即返回（fire-and-forget），终态由事件回填。
 */
export async function drivePixelleTask(
  recordId: number,
  taskId: string,
  params: PixelleSubmitParams,
): Promise<void> {
  try {
    await ensureWorker();
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    try {
      db.update(videoRecords)
        .set({ status: "failed", error: msg })
        .where(eq(videoRecords.id, recordId))
        .run();
    } catch {}
    logEvent({
      level: "error",
      source: "video",
      event: "video.pixelle.start_failed",
      message: msg,
      detail: { recordId },
    });
    return;
  }

  const w = getActiveWorker();
  if (!w) {
    try {
      db.update(videoRecords)
        .set({ status: "failed", error: "worker 启动后意外退出" })
        .where(eq(videoRecords.id, recordId))
        .run();
    } catch {}
    return;
  }

  // 构造 submit 参数
  const ratio = params.ratio ?? "9:16";
  const sizeMap = PIXELLE_RATIO_MAP[ratio] ?? PIXELLE_RATIO_MAP["9:16"]!;
  const frameTemplate =
    params.frameTemplate ??
    ((pixelleMediaWorkflow() && sizeMap.videoTemplate) ? sizeMap.videoTemplate! : sizeMap.template);
  const mediaWorkflow = pixelleMediaWorkflow();
  const videosDir = path.join(getImagesBaseDir(), "videos");
  if (!existsSync(videosDir)) mkdirSync(videosDir, { recursive: true });
  const outputPath = path.join(videosDir, `${taskId}.mp4`);

  // 单任务超时兜底
  const timer = setTimeout(() => {
    const task = w.tasks.get(taskId);
    if (!task) return;
    w.tasks.delete(taskId);
    progressCache.delete(recordId);
    try {
      db.update(videoRecords)
        .set({ status: "failed", error: "生成超时（超过 30 分钟），已停止 worker，可重试" })
        .where(eq(videoRecords.id, recordId))
        .run();
    } catch {}
    logEvent({
      level: "error",
      source: "video",
      event: "video.pixelle.task_timeout",
      message: "Pixelle 视频生成超时（30 分钟）",
      detail: { recordId, taskId },
    });
    // 超时杀掉整个 worker（可能卡在 ffmpeg / 网络调用）
    void stopPixelleWorker();
  }, pixelleTaskTimeoutMs());

  w.tasks.set(taskId, { recordId, startedAt: Date.now(), timer });
  w.lastActivity = Date.now();
  resetIdleTimer(w);

  try {
    await workerSend({
      type: "submit",
      text: params.text,
      params: {
        mode: params.mode ?? "generate",
        n_scenes: params.nScenes ?? 5,
        frame_template: frameTemplate,
        media_workflow: mediaWorkflow || undefined,
        media_width: sizeMap.width,
        media_height: sizeMap.height,
        tts_inference_mode: "local",
        tts_voice:
          params.ttsVoice ??
          (getSetting("VIDEO_PIXELLE_TTS_VOICE") || "zh-CN-YunjianNeural").trim(),
        tts_speed: params.ttsSpeed ?? Number(getSetting("VIDEO_PIXELLE_TTS_SPEED") || "1.2"),
        output_path: outputPath,
        task_id: taskId,
      },
    });
  } catch (e) {
    const task = w.tasks.get(taskId);
    if (task) {
      clearTimeout(task.timer);
      w.tasks.delete(taskId);
    }
    const msg = `发送 submit 失败：${e instanceof Error ? e.message : e}`;
    try {
      db.update(videoRecords)
        .set({ status: "failed", error: msg })
        .where(eq(videoRecords.id, recordId))
        .run();
    } catch {}
    logEvent({
      level: "error",
      source: "video",
      event: "video.pixelle.submit_failed",
      message: msg,
      detail: { recordId, taskId },
    });
  }
}

// ---------------------------------------------------------------------------
// 状态查询（RPC / UI）
// ---------------------------------------------------------------------------

export async function getPixelleStatus(): Promise<PixelleStatus> {
  const pythonPath = await findPython();
  const version = await getPixelleVersion();
  const engineInstalled = version !== null && existsSync(venvBinary("python"));
  const active = getActiveWorker();
  const ffmpegPath = findFfmpeg();
  return {
    pythonFound: !!pythonPath,
    pythonPath,
    engineInstalled,
    version: version ?? "",
    engineDir: engineInstalled ? getEngineDir() : null,
    workerRunning: !!active,
    phase: active ? currentPhase : "idle",
    phaseMessage: active ? currentPhaseMessage : "",
    ffmpegFound: !!ffmpegPath,
    ffmpegPath,
  };
}

/** 清除指定记录的进度缓存（记录删除时调用）。 */
export function clearPixelleProgress(recordId: number): void {
  progressCache.delete(recordId);
}
