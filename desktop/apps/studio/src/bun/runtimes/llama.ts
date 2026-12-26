import type { Subprocess } from "bun";
import { closeSync, existsSync, openSync, readdirSync, readSync, statSync } from "fs";
import path from "path";
import { getModelProfile, type ServerArgs } from "../../shared/model-profiles";
import { DEFAULT_INFERENCE_PORT } from "../../shared/server-info";
import type { GpuStatus } from "../../shared/served-models";
import { getSetting } from "../db/settings";
import {
  downloadLlamaEngine,
  ensureLlamaBackend,
  resolveLlamaBinary,
  wantedBackend,
} from "../llama-engine";
import { isDsparkFileName, isMmprojFileName } from "../../shared/modelscope";
import {
  draftSpecArgs,
  draftSpecFor,
  inklingFastArgs,
  selectDraftFile,
} from "./llama-inkling-speedup";
import { mainGgufInDir, modelNameForPath } from "../model-scan";
import { clampCtxToModel } from "../model-context-limit";
import { logEvent } from "../app-log";
import { asQuietProbe } from "../proxy";
import { slugModelFileName } from "../model-store";
import { markServerStarted } from "../stats";
import { extractStartupError } from "./errors";
import {
  MAX_LOG_CHARS,
  killProcessTree,
  pumpServerOutput,
  spawnServerProcess,
  waitExit,
} from "./proc";
import type {
  BinaryCheckResult,
  GpuStatusListener,
  LogListener,
  Runtime,
  RuntimeOverrides,
  ServerStatus,
  StartResult,
  StatusListener,
} from "./types";
import { spawnSync } from "../proc";
import {
  buildQwen4Args,
  isQwen4Model,
  resolveQwen4Binary,
  resolveQwen4Engram,
} from "../qwen4";

const DOWNLOAD_PATTERN = /download|fetch|pulling|(\d+(\.\d+)?)\s*%/i;

// ---- llama-server 启动日志里的 GPU 初始化痕迹 ----
// CUDA 成功（新旧版措辞均兼容；新版为 `ggml_cuda_init: found 1 CUDA devices (Total VRAM: … MiB):`）：
//   下一行 `  Device 0: NVIDIA GeForce RTX 4090, compute capability 8.9, VMM: …, VRAM: … MiB`
// CUDA 失败：`ggml_cuda_init: failed to initialize CUDA: …`（驱动太老 / 运行时 DLL 缺失等，llama-server 会继续跑但纯 CPU）
// Vulkan：`ggml_vulkan: 0 = NVIDIA GeForce RTX 4090 (NVIDIA) | uma: 0 | fp16: 1`
//   （设备名本身可含括号，如 `Intel(R) UHD Graphics (Intel Corporation)`，
//   所以锚定"空白 + ("而不是任意 "("，否则设备名被截成 "Intel"）
const GPU_CUDA_DEVICE_RE = /Device\s+\d+:\s*(.+?),\s*compute\s+capability/;
const GPU_CUDA_FOUND_RE = /ggml_cuda_init:\s*found\s+\d+\s+CUDA/;
const GPU_CUDA_FAIL_RE = /ggml_cuda_init[^\n]*(?:failed|error)/i;
const GPU_VULKAN_DEVICE_RE = /ggml_vulkan:\s*\d+\s*=\s*(.+?)\s+\(/;
const GPU_METAL_DEVICE_RE = /ggml_metal_init:\s*found device:\s*(.+)/;
// tensor 卸载统计是比 init 日志更硬的正向证据：旧版 `load_tensors: offloaded 33/33 layers to GPU`，
// 新版 `llm_load_tensors: offloading 32 repeating layers to GPU`（llama.cpp 2025+ 把 system_info /
// device_info 降到了 TRACE，verbosity=3 默认不打，但卸载统计仍是 INFO 级）。
const GPU_OFFLOAD_RE = /offload(?:ed|ing)[^\n]{0,60}layers?[^\n]*to\s+(?:the\s+)?GPU/i;
// 新版（b11785 前后，0.7.0-dev）打印风格：`CUDA0: Quadro P2000 (5119 MiB, ...)` /
// `- CUDA0   : Quadro P2000 (...)`（启动参数打印与 --list-devices 输出同格式）。
// `using device CUDA0 (Quadro P2000)` 冒号后直接括号，不会命中，避免误取设备名。
const GPU_CUDA_LISTED_RE = /CUDA\d+\s*:\s*(.+?)\s*\(/;
// 新版 Vulkan 同一风格：`- Vulkan0 : Quadro P2000 (5223 MiB, 4471 MiB free)`。
const GPU_VULKAN_LISTED_RE = /Vulkan\d+\s*:\s*(.+?)\s*\(/;

// SERVER_ENGINE_BACKEND 的显式取值（cuda/vulkan/cpu）：匹配 = 用户明确指定，
// 自动回退不得越权；auto / 空 = 自动模式，运行时失败可以换后端。
const EXPLICIT_BACKEND_RE = /^(cuda|vulkan|cpu)$/;

/**
 * 运行时 CUDA 失败 → Vulkan 自动回退的决策（纯函数，单测钉全矩阵）：
 * server 起来了、期望 cuda、实际被判 CPU、日志里有明确的 CUDA 初始化失败、
 * 本轮没试过回退、且用户没有显式指定后端（auto 模式）—— 六个条件缺一不可：
 * - server 没起来 / 非 cuda 期望：与 CUDA 运行时失败无关；
 * - 无失败日志：可能只是探测误判，不能拿"猜"去换几百 MB 的引擎包；
 * - 已试过：防循环（Vulkan 也失败时不能再绕回 cuda）；
 * - 显式指定：尊重用户选择，只警告不越权。
 */
export function shouldFallbackToVulkan(opts: {
  started: boolean;
  platform: NodeJS.Platform;
  wanted?: string;
  actual?: string;
  cudaFailInLogs: boolean;
  alreadyTried: boolean;
  backendSetting: string;
}): boolean {
  return (
    opts.started &&
    opts.platform === "win32" &&
    opts.wanted === "cuda" &&
    opts.actual === "cpu" &&
    opts.cudaFailInLogs &&
    !opts.alreadyTried &&
    !EXPLICIT_BACKEND_RE.test(opts.backendSetting.trim().toLowerCase())
  );
}

/**
 * 从 llama-server 启动日志判定 GPU 后端的实际状态（纯函数，供测试直接校验）。
 *
 * - `cuda` / `vulkan` / `metal`：找到了对应后端的初始化成功痕迹（device 一并带出）；
 * - `cpu`：找到了明确的失败证据（ggml_cuda_init failed → llama.cpp 会继续跑但纯 CPU）；
 * - `offload`：没有 init 痕迹，但有 tensor 卸载到 GPU 的统计 —— 加速是事实；
 * - `unknown`：什么痕迹都没有。**这不等于 CPU 回退**：新版 llama.cpp 在 verbosity=3 下
 *   连 system_info 都不打（TRACE 级），ggml 层日志也可能被吞，此时要看进程模块
 *   （verifyGpuBackendByProcess）才能定论 —— 单凭"日志没有"就判降级正是误判的来源。
 */
export type GpuLogVerdict = "cuda" | "vulkan" | "metal" | "cpu" | "offload" | "unknown";

export function parseGpuLogVerdict(logs: string): { verdict: GpuLogVerdict; device?: string } {
  if (GPU_CUDA_FOUND_RE.test(logs)) {
    return { verdict: "cuda", device: logs.match(GPU_CUDA_DEVICE_RE)?.[1]?.trim() };
  }
  if (GPU_CUDA_FAIL_RE.test(logs)) return { verdict: "cpu" };
  // 新版设备行（b11785+）。放在 Vulkan 之前：双后端构建同时列两类设备时取
  // CUDA（更快），与启动前决策一致。
  const cudaListed = logs.match(GPU_CUDA_LISTED_RE);
  if (cudaListed) return { verdict: "cuda", device: cudaListed[1]?.trim() };
  const vulkanListed = logs.match(GPU_VULKAN_LISTED_RE);
  if (vulkanListed) return { verdict: "vulkan", device: vulkanListed[1]?.trim() };
  const vk = logs.match(GPU_VULKAN_DEVICE_RE);
  if (vk) return { verdict: "vulkan", device: vk[1]?.trim() };
  const metal = logs.match(GPU_METAL_DEVICE_RE);
  if (metal) return { verdict: "metal", device: metal[1]?.trim() };
  if (GPU_OFFLOAD_RE.test(logs)) return { verdict: "offload" };
  return { verdict: "unknown" };
}

/**
 * 启动日志里是否出现「显存不足以放下计算图」的硬失败。
 *
 * 与 mmproj/draft 的「文件不兼容」不同，这类失败的典型现场是：模型权重已加载完，
 * 死在 context 初始化的 graph_reserve —— `failed to allocate compute pp buffers`，
 * 上面一行是后端具体的分配失败（Vulkan `ErrorOutOfDeviceMemory` / `Device memory
 * allocation of size … failed`，CUDA `out of memory`）。新架构 VLM/MoE（looped、
 * 128 experts）不开 flash-attn 时 pp buffer 可达 8GB+，16GB 卡必挂。
 * 判据只认硬失败关键词，不把 `exiting due to model loading error` 这种泛化报错
 * 算进来，避免和投影/草稿的降级重试互相触发。
 */
const VRAM_OOM_RE =
  /(?:failed to allocate (?:compute|pp|kv|Vulkan\w*)|ErrorOutOfDeviceMemory|Device memory allocation of size \d+ failed|out of device memory|ggml_gallocr_reserve|graph_reserve: failed to allocate|std::bad_alloc|CUDA out of memory|hipErrorOutOfMemory|failed to fit params to free device memory)/i;

export function isVramOomFailure(logs: string): boolean {
  return VRAM_OOM_RE.test(logs);
}

/**
 * OOM 重试时把显存大头收敛一档：ctx / batch / ubatch / 图像 token / GPU 层数各降一档并设下限。
 *
 * pp buffer ≈ f(ubatch, ctx, heads)，减半两维能把 8GB 级需求压到 2GB 级；
 * ctx 下限 8192 是为了不破坏 Agent 系统提示 + 工具定义（约 6K）的输出空间。
 * 已经是安全值的项不动，保证幂等 —— 重试一次即可，不反复刮到不可用。
 *
 * GPU 层数（--n-gpu-layers）单独说明：设置里的 `-1` 会译成 999（见 buildArgs），
 * llama.cpp 把它钳到模型真实层数（如 36）再分配 —— 对 999 做减半毫无意义（499 仍被
 * 钳回 36）。所以这一项用 cap 兜住：999 → 24（部分卸载，层数权重只占约 2/3），8 → 4。
 * cap=24 是保守的部分卸载值：常见 7B 级模型 ~32 层、4B ~36 层，24 层能把大部分权重
 * 留在 GPU 又给 KV / 计算缓冲留出余量；真放不下时 llama.cpp 会在分配时报更具体的层错误。
 */
export function reduceArgsForVram(args: string[]): string[] {
  const next = [...args];
  const scale = (flag: string, floor: number, cap: number) => {
    // buildArgs 把 SERVER_EXTRA_ARGS 追加在基础参数之后，而 llama.cpp 的 getopt
    // 是「后出现的同名 flag 覆盖先出现的」。只收敛第一个实例等于没改：用户显式
    // 写在 extra 里的 --ctx-size 65536 仍然生效，OOM 重试照样失败。
    // 因此把所有同名实例都收敛到安全值。
    for (let i = next.indexOf(flag); i >= 0 && i + 1 < next.length; i = next.indexOf(flag, i + 1)) {
      const n = Number(next[i + 1]);
      if (!Number.isFinite(n) || n <= 0) continue;
      const v = Math.max(floor, Math.min(cap, Math.floor(n / 2)));
      if (v < n) next[i + 1] = String(v);
    }
  };
  scale("--ctx-size", 8192, 16384);
  scale("--batch-size", 64, 128);
  scale("--ubatch-size", 16, 32);
  scale("--image-max-tokens", 512, 1024);
  scale("--n-gpu-layers", 0, 24);
  return next;
}

/**
 * 新架构 VLM/MoE 的启动兼容 flag：默认注入 flash-attn（把 pp buffer 从 O(ctx) 压到
 * 常量级）与 --jinja（reasoning_effort / 工具 schema 靠 chat template 传递）。
 * 用户在 SERVER_EXTRA_ARGS 里显式写了任一 flag 就不再注入，尊重显式选择。
 */
export function compatFlagsForArgs(extra: string, autoCompat: boolean): string[] {
  if (!autoCompat) return [];
  const flags: string[] = [];
  if (!/(?:^|\s)(?:--flash-attn|-fa)(?:=|\s|$)/i.test(extra)) flags.push("--flash-attn", "on");
  if (!/(?:^|\s)--jinja(?:=|\s|$)/i.test(extra)) flags.push("--jinja");
  return flags;
}

/**
 * llama-server 的 prompt cache 上限（MiB）。
 *
 * 实测：新版 llama-server 在 parallel > 1 时默认启用 prompt cache，日志明确写着
 * `size limit: 8192 MiB` —— 空闲 slot 的 KV 会一直留在内存里反复累积，直到 8 GiB
 * 才回收。16 GiB 机器再叠上模型 / WebView / 其它程序，空闲内存很容易跌破 1 GiB，
 * 触发应用自己的内存看门狗把模型卸掉，Agent 就断了。默认压到 512 MiB：保留
 * 短上下文复用的收益，同时把无上限增长关掉。用户在 SERVER_EXTRA_ARGS 里显式
 * 指定 --cache-ram 时尊重其选择（包括 0 = 完全禁用）。
 */
export const LLAMA_PROMPT_CACHE_MAX_MIB = 512;
export function promptCacheArgs(extra: string): string[] {
  if (/(?:^|\s)(?:--cache-ram)(?:=|\s|$)/i.test(extra)) return [];
  return ["--cache-ram", String(LLAMA_PROMPT_CACHE_MAX_MIB)];
}

/**
 * 上下文长度的异常值防护。
 *
 * 现场：用户在参数面板把 SERVER_CTX_SIZE 填成 `327678`（32768 多打了 "78"），
 * 应用零校验原样传给 llama-server → KV cache 申请 3400 MiB，16GB 显存直接 OOM，
 * `cudaMalloc failed: out of memory` → `exiting due to model loading error`。
 * 一个手滑就能让模型彻底起不来，且报错发生在 llama.cpp 深处，用户很难联想到是
 * 上下文填错。所以在拼参数这一层兜底。
 *
 * 前端已把上下文改成档位下拉（4K/8K/…/1M，见 local-models-screen 的 CTX_SIZE_OPTIONS），
 * 全部是 1024 的整数倍，用户只能选不能填。这里再兜一层：只有落在 [2048, 1M] 且
 * **是 1024 整数倍**的正整数才采信，其余一律回退默认 —— "327678" 不是 1024 的倍数
 * （327678 % 1024 ≠ 0），会被拦；0 / 负数 / 非数字 / 超 1M 同样回退。
 * 上限放宽到 1M 是因为 Qwen4 原生支持百万上下文（云端/大内存机器可用），本机
 * 16GB 显存实际只跑得动 16K–32K，但那是运行时 OOM 降级该管的事，不该在参数解析层
 * 替用户砍掉合法档位。
 */
export const CTX_SIZE_MIN = 2048;
export const CTX_SIZE_MAX = 1048576; // 1M
export const CTX_SIZE_DEFAULT = 32768;
export const CTX_SIZE_UNIT = 1024;
export function sanitizeCtxSize(raw: string | undefined, fallback = CTX_SIZE_DEFAULT): number {
  if (!raw) return fallback;
  const n = Number(raw);
  if (
    !Number.isFinite(n) ||
    !Number.isInteger(n) ||
    n < CTX_SIZE_MIN ||
    n > CTX_SIZE_MAX ||
    n % CTX_SIZE_UNIT !== 0
  ) {
    return fallback;
  }
  return n;
}

/**
 * 枚举 pid 进程实际加载的模块，判定它是不是 GPU 构建的 llama-server（Windows）。
 *
 * 官方预编译包的发布形态（与 llama-engine.ts 的 detectInstalledBackend 同构）：
 * cuda 包带 ggml-cuda.dll、vulkan 包带 ggml-vulkan.dll、cpu 包两者皆无，且 GPU 后端
 * 一律动态链接 —— 进程模块里有 GPU 后端 DLL = GPU 构建在跑。此时若日志里又没有
 * `ggml_cuda_init: failed`（失败必打 ERROR），加速即成立，与"日志一个 GPU 痕迹
 * 都没有"并不矛盾（新版日志被过滤了）。
 *
 * - `gpu`：进程加载了 ggml-cuda.dll / ggml-vulkan.dll；
 * - `cpu`：进程没有任何 GPU 后端 DLL —— 纯 CPU 构建，期望 GPU 即确凿降级；
 * - `unknown`：无法判定（非 Windows / 进程已退出 / PowerShell 枚举失败），
 *   调用方不得据此定罪。
 */
export type ProcessBackendVerdict = "gpu" | "cpu" | "unknown";

export function verifyGpuBackendByProcess(pid: number): ProcessBackendVerdict {
  if (process.platform !== "win32") return "unknown";
  try {
    const ps = spawnSync(
      [
        "powershell.exe",
        "-NoProfile",
        "-Command",
        `try { (Get-Process -Id ${pid} -ErrorAction Stop).Modules.ModuleName -join '|' } catch { 'ERR' }`,
      ],
      { stdout: "pipe", stderr: "pipe", timeout: 15_000 },
    );
    const out = ps.stdout?.toString() ?? "";
    if (!out.trim() || out.includes("ERR")) return "unknown";
    if (/ggml-cuda\.dll/i.test(out) || /ggml-vulkan\.dll/i.test(out)) return "gpu";
    return "cpu";
  } catch {
    return "unknown";
  }
}

const DEFAULT_CUSTOM_SERVER_ARGS: ServerArgs = {
  ctxSize: 32768,
  imageMaxTokens: 2048,
  batchSize: 256,
  ubatchSize: 64,
  parallel: 1,
  temp: 0.2,
  topP: 0.9,
  topK: 40,
  repeatPenalty: 1.12,
  repeatLastN: 256,
  noMmprojOffload: true,
};

/**
 * 同目录里有没有「还没下完」的下载侧车（`.part`）。有侧车且字节没齐 = 半成品，
 * 拿它启动必然加载失败，不如当作「还没有」。本应用的分片下载器用 `${base}.part<N>` 命名。
 */
function hasUnfinishedDownload(filePath: string): boolean {
  const dir = path.dirname(filePath);
  const base = path.basename(filePath);
  try {
    return readdirSync(dir).some((n) => n.startsWith(`${base}.part`));
  } catch {
    return false;
  }
}

/**
 * 同目录自动配对视觉投影文件（mmproj）：本地 GGUF 视觉模型的视觉塔在独立文件里，
 * 必须靠 `--mmproj` 注入 llama.cpp 才能真正接受图片。判据是「同目录里有投影文件」，
 * 而不是模型名 —— 名字里根本没有视觉线索的模型（如 `Qwen3.8-27B-Q4_K_M.gguf`）占多数，
 * 按名字猜只会把能用的视觉模型继续挡在门外。
 *
 * 还要注意两类假阳性：有侧车且字节没齐（半成品）的不配；头部不是 GGUF 魔数的
 * （放错位置的杂物）不配。另一个真实风险是「投影文件是别的模型的」：文件本身合法、
 * llama-server 却在加载 CLIP 时失败，这只能靠启动失败后去掉投影重试兜底（见 start()）。
 */
export function resolveMmprojFor(modelPath: string): string | null {
  const dir = path.dirname(modelPath);
  try {
    const candidates = readdirSync(dir).filter(isMmprojFileName).sort();
    const usable = candidates.filter((n) => isUsableMmproj(path.join(dir, n)));
    const f16 = usable.find((n) => /(?:^|[^a-z])f16/i.test(n));
    const picked = f16 ?? usable[0];
    return picked ? path.join(dir, picked) : null;
  } catch {
    return null;
  }
}

/** 头部四个字节是 GGUF 魔数：清掉「放错位置 / 内容不是 gguf」的杂物与半成品下载。 */
function isUsableMmproj(filePath: string): boolean {
  if (hasUnfinishedDownload(filePath)) return false;
  let fd: number | null = null;
  try {
    fd = openSync(filePath, "r");
    const head = Buffer.alloc(4);
    if (readSync(fd, head, 0, 4, 0) !== 4) return false;
    return head.toString("binary") === "GGUF";
  } catch {
    return false;
  } finally {
    if (fd !== null) {
      try {
        closeSync(fd);
      } catch {
        // 关不上只影响这个 fd，判据已经拿到了
      }
    }
  }
}

/**
 * 启动失败是不是「投影文件用不了」造成的。
 *
 * 只认 llama.cpp 自己打的那几句：mtmd / mmproj / CLIP / multimodal —— 这是决定
 * 要不要去掉 `--mmproj` 重试的唯一依据，判宽了会把「模型本身加载不了」也重试一遍
 * （多花一次加载时间，且第二次的报错会与第一次混在一起）。
 * 实测原文（0.4.0/b10809，文件坏与文件不匹配两种都是硬退出）：
 *   `E mtmd_init_from_file: error: Failed to load CLIP model from …/mmproj-f16.gguf`
 *   `E srv load_model: failed to load multimodal model, '…/mmproj-f16.gguf'`
 *   `E srv llama_server: exiting due to model loading error`
 */
export function isProjectorFailure(logs: string): boolean {
  // 必须在「引擎真正报的失败行」上判，不能扫全量日志：
  // - `$ llama-server ... --mmproj xxx.gguf` 是命令行回显，命令里必然带 mmproj 字样；
  // - `[mmproj] 投影文件加载失败...` / `[推理服务器启动中]...` 是 app 自己的注解。
  // 拿全量日志去匹配会把「带 mmproj 但死于显存/权重加载」误判成投影不兼容，白跑
  // 一次 20~40s 的重载重试，还把真正的 OOM 原因埋掉（用户 Inkling 现场即此）。
  const engineLines = logs
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("$") && !line.startsWith("["))
    .join("\n");
  return /mtmd|mmproj|clip_init|CLIP model|multimodal/i.test(engineLines);
}

/**
 * 同目录自动配对推测解码草稿：DSpark（`dspark-*.gguf`，MiniCPM-OCR 官方 GGUF
 * 仓库附带草稿头）与 DFlash2（文件名含 DFlash2-Draft，Inkling-2-Mini 专用，需显式
 * 开启——短提示词接受率低，默认反而变慢）。llama-server 以
 * `-md <draft> --spec-type <spec>` 启用草稿解码，生成阶段显著提速。
 * 判据与 mmproj 一致——「同目录里有草稿文件」，不按模型名猜。
 * GGUF 魔数校验复用 isUsableMmproj（它本质是通用 GGUF 有效性检查）。
 */
export function resolveDraftFor(
  modelPath: string,
  dflash2Enabled = false,
): { file: string; spec: "draft-dflash2" | "draft-dspark" } | null {
  const dir = path.dirname(modelPath);
  try {
    const picked = selectDraftFile(readdirSync(dir), dflash2Enabled);
    if (!picked || !isUsableMmproj(path.join(dir, picked))) return null;
    return { file: path.join(dir, picked), spec: draftSpecFor(picked) };
  } catch {
    return null;
  }
}

/**
 * 启动失败是不是「草稿模型用不了」造成的。两类真实原因：
 *  - llama.cpp 构建太老不认识 `--spec-type draft-dspark`：getopt 打
 *    `error: unknown argument`（老版本对未知参数一律如此）。
 *  - 草稿文件损坏 / 与主模型词表不匹配：加载草稿时报 draft/speculative 相关错误。
 * 只在「本次启动带了 -md」时才触发重试，判宽了也只是多一次无害重试。
 */
export function isDraftFailure(logs: string): boolean {
  return /unknown argument|unrecognized argument|draft model|speculative/i.test(logs);
}

/**
 * llama.cpp 的 `-m` 只收文件。目标是目录时（扫描器把「主模型 + mmproj」的 GGUF 仓库
 * 聚成了目录条目），换成目录里的主 GGUF；找不到就原样返回，让 llama-server 报它的错。
 */
export function llamaLoadablePath(target: string): string {
  try {
    if (!statSync(target).isDirectory()) return target;
  } catch {
    return target;
  }
  return mainGgufInDir(target) ?? target;
}

/**
 * 判定「这是本地模型文件的绝对路径」而非 HF 模型 ID 或相对模型名 / 别名：
 * Windows 盘符开头（`E:\...` / `E:/...`）或 Unix 绝对路径。用于 served 实例登记的
 * model 字段分流 —— 绝对路径却不在磁盘上时给出明确报错，而不是喂给 `-hf` 换来
 * llama-server 的神秘 "invalid HF repo format"（2026-12-05 实机现场）。
 * **只认绝对路径**：相对模型名（如测试里的 fake-model.gguf、用户别名）继续走老行为。
 */
export function looksLikeLocalModelPath(ref: string): boolean {
  return /^[a-zA-Z]:[\\/]/.test(ref) || ref.startsWith("/");
}

export class LlamaRuntime implements Runtime {
  readonly id = "llama.cpp";
  readonly label = "llama-server";

  constructor(private readonly overrides: RuntimeOverrides = {}) {}

  private serverProcess: Subprocess | null = null;
  private serverStatus: ServerStatus = "stopped";
  private serverLogs = "";
  private lastError = "";
  private lastDownloadActivityAt = 0;
  /** 上次因为投影文件加载失败而压制的 --mmproj 注入；stop() 时复位。 */
  private mmprojSuppressed = false;
  /** 上次因为草稿模型加载失败（或构建不支持）而压制的 -md 注入；stop() 时复位。 */
  private draftSuppressed = false;
  /**
   * 运行时 CUDA 失败→Vulkan 自动回退是否已试过（一次为限）。
   * 进程生命周期内不复位：驱动版本不会在一次会话里变好，重试只会重复
   * 下载几百 MB 的引擎包。
   */
  private runtimeFallbackTried = false;
  /**
   * 显存 OOM 自动降参重试是否已试过（一次为限，stop() 复位）。
   * 与 runtimeFallbackTried 分开：换后端和降参是两个独立的补救方向，
   * 各自只试一次，避免两个方向来回震荡。
   */
  private vramRetryTried = false;
  /** 本轮 spawn 的独立日志（跨重试不累积），OOM 判据只看它。 */
  private attemptLogs = "";
  /** GPU 加速状态：start() 时初始化，server ready 后从日志解析最终确认。 */
  private gpuStatus: GpuStatus | undefined;

  private logListeners = new Set<LogListener>();
  private statusListeners = new Set<StatusListener>();
  private gpuStatusListeners = new Set<GpuStatusListener>();

  private setStatus(status: ServerStatus) {
    this.serverStatus = status;
    for (const cb of this.statusListeners) cb(status);
  }

  private appendLog(text: string) {
    this.serverLogs += text;
    if (this.serverLogs.length > MAX_LOG_CHARS) {
      this.serverLogs = this.serverLogs.slice(-MAX_LOG_CHARS);
    }
    this.attemptLogs += text;
    if (this.attemptLogs.length > MAX_LOG_CHARS) {
      this.attemptLogs = this.attemptLogs.slice(-MAX_LOG_CHARS);
    }
    if (DOWNLOAD_PATTERN.test(text)) {
      this.lastDownloadActivityAt = Date.now();
      if (this.serverStatus === "starting") this.setStatus("downloading");
    }
    for (const cb of this.logListeners) cb(text);
  }

  onLog(cb: LogListener): () => void {
    this.logListeners.add(cb);
    return () => this.logListeners.delete(cb);
  }

  onStatusChange(cb: StatusListener): () => void {
    this.statusListeners.add(cb);
    return () => this.statusListeners.delete(cb);
  }

  getStatus(): ServerStatus {
    return this.serverStatus;
  }

  getPid(): number | undefined {
    return this.serverProcess?.pid;
  }

  getLogs(): string {
    return this.serverLogs;
  }

  getLastError(): string {
    return this.lastError;
  }

  clearLogs() {
    this.serverLogs = "";
  }

  getGpuStatus(): GpuStatus | undefined {
    return this.gpuStatus;
  }

  onGpuStatusChange(cb: GpuStatusListener): () => void {
    this.gpuStatusListeners.add(cb);
    return () => this.gpuStatusListeners.delete(cb);
  }

  private emitGpuStatusChange(): void {
    for (const cb of this.gpuStatusListeners) {
      try {
        cb(this.gpuStatus);
      } catch {
        // 忽略推送方异常（与 onLog 同策略）
      }
    }
  }

  /**
   * 用 `llama-server --list-devices` 探测可用的 GPU 后端（仅 Windows 兜底路径）。
   *
   * 新版 llama.cpp（0.7.0-dev/b11785 前后）默认 verbosity 下一行 GPU 日志都不打，
   * 「本次启动有没有用上 GPU」从日志里看不出来了。--list-devices 会真实加载
   * ggml-cuda.dll（连带验证 cudart/cublas 依赖链）并枚举设备后退出，几百毫秒，
   * 输出形如 `  CUDA0: Quadro P2000 (5119 MiB, 4201 MiB free)`。
   * 探测到设备 = 后端可加载，且能分辨到底是哪个后端。
   */
  private async probeGpuBackend(
    llamaPath: string,
  ): Promise<{ backend: "cuda" | "vulkan"; device?: string } | null> {
    try {
      const proc = spawnSync([llamaPath, "--list-devices"], {
        stdout: "pipe",
        stderr: "pipe",
        timeout: 20_000,
      });
      const out = proc.stdout.toString();
      const cuda = GPU_CUDA_LISTED_RE.exec(out);
      if (cuda) return { backend: "cuda", device: cuda[1]?.trim() };
      const vk = GPU_VULKAN_LISTED_RE.exec(out);
      if (vk) return { backend: "vulkan", device: vk[1]?.trim() };
      return null;
    } catch {
      return null;
    }
  }

  /**
   * 从启动日志解析 GPU 实际初始化结果，修正 gpuStatus。
   *
   * 静态标记（BACKEND 文件）只说明装了什么构建；运行时是否真的用上了 GPU
   * 只有日志说了算 —— CUDA 构建在驱动太老 / 运行时 DLL 缺失时会打印失败信息
   * 并静默回退 CPU，此时 BACKEND 仍写着 cuda，但 GPU 一个层都没卸载。
   * 在 server ready 后调用一次（启动日志此时已完整）。
   *
   * 注意：verdict 为 unknown 时**不改写任何字段**。新版 llama.cpp（2025+）在默认
   * verbosity=3 下连 system_info / device_info 都不打印（TRACE 级），"日志里没有
   * GPU 痕迹"不构成 CPU 回退的证据 —— 最终结论交给 settleGpuStatus 的进程模块
   * 验证，绝不单凭日志缺失就判降级（那正是"GPU 明明在用却被标成 CPU（已降级）"
   * 误判的来源）。
   */
  private parseGpuFromLogs(): void {
    if (!this.gpuStatus) return;
    const { verdict, device } = parseGpuLogVerdict(this.serverLogs);
    const g = this.gpuStatus;

    if (verdict === "cuda" || verdict === "vulkan" || verdict === "metal") {
      g.actual = verdict;
      g.device = device;
      g.degraded = false;
      g.warning = undefined;
      g.unverified = false;
      return;
    }
    if (verdict === "cpu") {
      g.actual = "cpu";
      g.degraded = g.wanted !== "cpu";
      g.unverified = false;
      g.warning = g.degraded ? "CUDA 初始化失败，已回退到 CPU（检查显卡驱动版本）" : undefined;
      return;
    }
    if (verdict === "offload") {
      // tensor 卸载统计在（哪怕 init 日志被过滤）：加速是既成事实。
      g.actual = g.wanted === "cpu" ? "cpu" : g.wanted;
      g.degraded = false;
      g.warning = undefined;
      g.unverified = false;
      return;
    }
    // unknown：保持初判（actual=wanted、degraded=false），等 settleGpuStatus 终判。
  }

  /**
   * server ready 后的 GPU 状态终判（后台任务，不阻塞启动返回）。
   *
   * 进入条件：期望 GPU 加速，但 ready 时刻的启动日志里既无成功痕迹也无失败证据。
   * 两个动作：
   * 1. 等管道尾部日志送达后重解析一次（大模型加载日志量大，ready 时可能未读齐）；
   * 2. 仍无痕迹 → 枚举进程模块（Windows）：加载了 GPU 后端 DLL 且无失败日志 =
   *    加速中（日志只是没打）；没有任何 GPU 后端 DLL = 纯 CPU 构建，确凿降级；
   *    枚举不出结果 = 未知，如实标记 unverified，既不定罪也不邀功。
   */
  private async settleGpuStatus(llamaPath: string): Promise<void> {
    const g = this.gpuStatus;
    if (!g || g.wanted === "cpu") return;

    await Bun.sleep(2500);
    if (!this.serverProcess || this.getStatus() !== "running") return;

    this.parseGpuFromLogs();
    if (parseGpuLogVerdict(this.serverLogs).verdict !== "unknown") {
      this.emitGpuStatusChange();
      return;
    }

    // 日志没有任何痕迹时，先跑 --list-devices 探测：它会真实加载 ggml 后端 DLL
    // 并枚举设备（同时验证 cudart/cublas 依赖链），几百毫秒；比进程模块枚举
    // 更能说明"哪个后端实际可用"，也让「期望 cuda、实际只有 vulkan」能如实标出。
    const probed = await this.probeGpuBackend(llamaPath);
    if (probed) {
      g.actual = probed.backend;
      g.device = probed.device;
      g.degraded = probed.backend !== g.wanted;
      g.unverified = false;
      g.warning = g.degraded ? `期望 ${g.wanted} 后端，实际可用的是 ${probed.backend}` : undefined;
      this.emitGpuStatusChange();
      return;
    }

    const pid = this.serverProcess.pid;
    if (typeof pid !== "number") return;
    const verified = verifyGpuBackendByProcess(pid);
    const logTail = this.serverLogs.slice(-500);
    if (verified === "cpu") {
      g.actual = "cpu";
      g.degraded = true;
      g.unverified = false;
      g.warning = "实际运行的是 CPU 构建的引擎（进程未加载任何 GPU 后端），GPU 加速未生效";
      logEvent({
        level: "warn",
        source: "server",
        event: "engine.gpu.cpu_build_confirmed",
        message: "进程模块验证：llama-server 未加载任何 GPU 后端 DLL，确认为 CPU 构建在跑",
        detail: { pid, wanted: g.wanted, logTail },
      });
    } else if (verified === "gpu") {
      g.unverified = false;
      logEvent({
        level: "info",
        source: "server",
        event: "engine.gpu.verified_by_process_modules",
        message:
          "进程模块验证：llama-server 已加载 GPU 后端 DLL 且日志无失败痕迹，判定 GPU 加速生效",
        detail: { pid, wanted: g.wanted, logTail },
      });
    } else {
      g.unverified = true;
      logEvent({
        level: "warn",
        source: "server",
        event: "engine.gpu.unverified",
        message: "启动日志无 GPU 痕迹且进程模块验证无结论，GPU 加速状态未知（未判降级）",
        detail: { pid, wanted: g.wanted, logTail },
      });
    }
    this.emitGpuStatusChange();
  }

  /**
   * 目标端口上是否已有 llama-server 在（加载完成并）服务。
   *
   * 用 127.0.0.1 而不是 localhost：系统/代理软件会让 localhost 的未监听端口
   * 也返回错误页，回环直连更可信（与安装 proxy 时的 loopback bypass 一致）。
   * 身份校验走 `/props`（llama.cpp 特有端点，返回 model_path）——只看 /health
   * 会把恰好占用该端口的其它 HTTP 服务误判成"我们的推理服务"并复用。
   */
  private async isServingOnPort(port: string): Promise<boolean> {
    try {
      // asQuietProbe：端口上什么都没有是常态（服务还没起），不该记 error。
      const res = await fetch(
        `http://127.0.0.1:${port}/props`,
        asQuietProbe({ signal: AbortSignal.timeout(3000) }),
      );
      if (!res.ok) return false;
      const props = (await res.json()) as {
        model_path?: unknown;
        default_generation_settings?: unknown;
      };
      // llama-server 的 /props 一定带这两项之一；都没有说明是别的服务。
      return (
        typeof props.model_path === "string" || props.default_generation_settings !== undefined
      );
    } catch {
      return false;
    }
  }

  /**
   * 用户指定的自定义 llama-server 路径（LLAMA_BINARY_PATH）。
   * 本机 Qwen4 只能用仓库自带的 nightly b12973 + CUDA 13.5 构建，稳定版不支持，
   * 所以这个设置优先于应用内置/PATH 引擎。路径必须真实存在，否则视为未配置。
   */
  private customBinaryPath(): string | null {
    const p = getSetting("LLAMA_BINARY_PATH").trim();
    return p && existsSync(p) ? p : null;
  }

  async checkBinary(): Promise<BinaryCheckResult> {
    const custom = this.customBinaryPath();
    if (custom) return { found: true, path: custom, mode: "custom" };
    // Qwen4 只有仓库自带的 nightly 支持；没显式配置时按模型路径就近找那份构建。
    const target = this.overrides.model ?? getSetting("LOCAL_MODEL_PATH");
    if (target && existsSync(target) && isQwen4Model(target)) {
      const nightly = resolveQwen4Binary(target);
      if (nightly) return { found: true, path: nightly, mode: "bundled-qwen4" };
    }
    const bundled = await resolveLlamaBinary();
    if (bundled) return { found: true, path: bundled };
    return { found: false };
  }

  /**
   * Qwen4 专属参数：从设置读取档位 / 缓存 / MTP / 思考等，并把 Engram 表挂进来。
   * 非 Qwen4 模型返回空数组，通用模型行为完全不变。
   */
  private qwen4Args(model: { kind: "local"; path: string } | { kind: "hf"; ref: string }): string[] {
    if (model.kind !== "local" || !isQwen4Model(model.path)) return [];
    const engramPath = resolveQwen4Engram(model.path, getSetting("QWEN4_ENGRAM_QUANT"));
    if (!engramPath) {
      // 磁盘上没有 Engram 表：不阻塞启动，但要让用户知道表没挂上（质量会下降）。
      this.appendLog(
        "[Qwen4] 未找到 Engram 查找表（*-engram-*.gguf_file），本次启动不挂 --ple\n",
      );
    }
    return buildQwen4Args({
      engramPath,
      moeCacheMib: Number(getSetting("QWEN4_MOE_CACHE_MIB")) || 0,
      mtpDepth: Number(getSetting("QWEN4_MTP_DEPTH")) || 0,
      reasoning: getSetting("QWEN4_REASONING") || "auto",
      noVision: getSetting("QWEN4_NO_VISION") === "1",
      lazyMode: getSetting("QWEN4_LAZY_MODE") !== "off",
      minP: getSetting("QWEN4_MIN_P"),
    });
  }

  /**
   * Resolve the model this instance serves.
   * Priority: explicit override (served-model registry) → locally installed GGUF path
   * → HF model reference (CUSTOM_HF_MODEL → profile).
   */
  private resolveModel():
    | { kind: "local"; path: string; alias: string }
    | { kind: "hf"; ref: string } {
    const target = this.overrides.model;
    if (target) {
      if (existsSync(target)) {
        return {
          kind: "local",
          path: target,
          alias: this.overrides.servedName ?? slugModelFileName(modelNameForPath(target)),
        };
      }
      if (looksLikeLocalModelPath(target)) {
        // 本地路径形态却不在磁盘上：绝不能落进 -hf（llama-server 会报出神秘的
        // "invalid HF repo format, expected <user>/<model>[:quant]"，用户对着
        // 一个 Windows 路径根本不知道哪里错了 —— 2026-12-05 实机现场）。
        // 这里给出可操作的明确错误，start.failed 通道会把它原样带给用户。
        throw new Error(
          `模型文件不存在：${target}。请检查该路径（移动 / 删除过的模型需要重新选择），或改用 HF 模型 ID。`,
        );
      }
      return { kind: "hf", ref: target };
    }

    const localPath = getSetting("LOCAL_MODEL_PATH");
    if (localPath) {
      const name = getSetting("LOCAL_MODEL_NAME");
      const alias =
        name ||
        localPath
          .split(/[\\/]/)
          .pop()
          ?.replace(/\.gguf$/i, "") ||
        "model";
      return {
        kind: "local",
        path: localPath,
        alias: alias.toLowerCase().replace(/[^a-z0-9_.-]/g, "-"),
      };
    }

    const profileId = getSetting("VLLM_MODEL_PROFILE");
    const profile = getModelProfile(profileId);
    const hfModel = getSetting("CUSTOM_HF_MODEL") || profile?.hfModel;
    if (hfModel) return { kind: "hf", ref: hfModel };
    return { kind: "hf", ref: "" };
  }

  private getProfileServerArgs(): ServerArgs {
    const profileId = getSetting("VLLM_MODEL_PROFILE");
    const profile = getModelProfile(profileId);
    return profile?.serverArgs ?? DEFAULT_CUSTOM_SERVER_ARGS;
  }

  async buildCommandLine(modelOverride?: string): Promise<string> {
    let model: { kind: "local"; path: string; alias: string } | { kind: "hf"; ref: string };
    if (modelOverride) {
      if (existsSync(modelOverride)) {
        model = {
          kind: "local",
          path: modelOverride,
          alias: slugModelFileName(modelNameForPath(modelOverride)),
        };
      } else if (looksLikeLocalModelPath(modelOverride)) {
        // 与 resolveModel 同一守卫：本地路径形态不在磁盘 → 明确报错，不喂给 -hf。
        throw new Error(
          `模型文件不存在：${modelOverride}。请检查该路径（移动 / 删除过的模型需要重新选择），或改用 HF 模型 ID。`,
        );
      } else {
        model = { kind: "hf", ref: modelOverride };
      }
    } else {
      model = this.resolveModel();
    }
    // 用户终端直接跑原生命令，不带 macOS PTY 包装。
    const bin = (await this.checkBinary()).path ?? "llama-server";
    return [bin, ...this.buildArgs(model, this.getProfileServerArgs())].join(" ");
  }

  private buildArgs(
    model: { kind: "local"; path: string; alias: string } | { kind: "hf"; ref: string },
    serverArgs: ServerArgs,
  ): string[] {
    // llama.cpp 的端口设置键就是 SERVER_PORT（见 shared/engines.ts）。
    const port = this.overrides.port ?? (getSetting("SERVER_PORT") || DEFAULT_INFERENCE_PORT);
    const host = getSetting("SERVER_HOST") || "127.0.0.1";
    // 上下文长度双重钳制：先 sanitizeCtxSize 防手滑填非法值（327678 会让 KV cache
    // 申请数 GB 直接 OOM），再 clampCtxToModel 按模型原生上限钳制（服务端已被钳到
    // 同样大小，发送侧必须同口径，否则 pi-ai 的 maxTokens 算出服务端装不下的预算）。
    const ctxSize = clampCtxToModel(
      sanitizeCtxSize(getSetting("SERVER_CTX_SIZE"), serverArgs.ctxSize),
      model.kind === "local" ? model.path : null,
      "SERVER_CTX_SIZE",
    );
    const imageMaxTokens =
      getSetting("SERVER_IMAGE_MAX_TOKENS") || String(serverArgs.imageMaxTokens);
    const batchSize = getSetting("SERVER_BATCH_SIZE") || String(serverArgs.batchSize);
    const ubatchSize = getSetting("SERVER_UBATCH_SIZE") || String(serverArgs.ubatchSize);
    const parallel = getSetting("SERVER_PARALLEL") || String(serverArgs.parallel);
    const temp = getSetting("SERVER_TEMP") || String(serverArgs.temp);
    const topP = getSetting("SERVER_TOP_P") || String(serverArgs.topP);
    const topK = getSetting("SERVER_TOP_K") || String(serverArgs.topK);
    const repeatPenalty = getSetting("SERVER_REPEAT_PENALTY") || String(serverArgs.repeatPenalty);
    const repeatLastN = getSetting("SERVER_REPEAT_LAST_N") || String(serverArgs.repeatLastN);
    const gpuLayers = getSetting("SERVER_GPU_LAYERS");
    const cacheTypeK = getSetting("SERVER_CACHE_TYPE_K") || "q8_0";
    const cacheTypeV = getSetting("SERVER_CACHE_TYPE_V") || "q8_0";
    const loadMode = getSetting("SERVER_LOAD_MODE") || "";

    const args: string[] = [];

    if (model.kind === "local") {
      args.push("-m", llamaLoadablePath(model.path), "--alias", model.alias);
      // 多模态投影文件（mmproj）：本地模型按同目录自动配对。
      // 聊天实例与嵌入实例都要注入：GGUF 的视觉塔本来就在这个独立文件里，不传
      // --mmproj 的 VLM 起得来、纯文本也正常，只有上传图片时被服务端拒（「该模型不支持
      // 多模态输入」）—— 用户看到的现场就是「提示缺 mmproj，可文件明明已经下好了」。
      // 判据是「同目录里有投影文件」而不是模型名：名字里根本没有视觉线索的模型
      // （如 `Qwen3.8-27B-Q4_K_M.gguf`）占多数，按名字猜只会把能用的视觉模型继续挡在门外。
      // hf ref 走 -hf 自管缓存，拿不到本地目录，不注入（Non-Goal）。
      const picked = this.mmprojSuppressed ? null : resolveMmprojFor(model.path);
      if (picked) args.push("--mmproj", picked);
      // 推测解码草稿（提速）：同目录有草稿 gguf 且开关未关时注入。
      // DSpark 沿用默认开；DFlash2 需 LLAMA_DFLASH2_ENABLED 显式开启（短提示词
      // 接受率低，默认反而变慢）。-md 只对 llama-server / llama-cli 生效（本运行时
      // 正是 llama-server）；构建不支持 / 草稿损坏时 start() 会去掉重试（draftSuppressed），
      // 不阻断模型可用。
      if (!this.draftSuppressed && (getSetting("LLAMA_DRAFT_MODEL_ENABLED") || "1") === "1") {
        const dflash2Enabled = (getSetting("LLAMA_DFLASH2_ENABLED") || "0") === "1";
        const draft = resolveDraftFor(model.path, dflash2Enabled);
        if (draft) {
          const draftExtra = getSetting("SERVER_EXTRA_ARGS") ?? "";
          args.push(
            "-md",
            draft.file,
            "--spec-type",
            draft.spec,
            ...draftSpecArgs(draft.spec, draftExtra),
          );
        }
      }
    } else if (model.ref) {
      args.push("-hf", model.ref);
    }

    args.push(
      "--host",
      host,
      "--port",
      port,
      "--ctx-size",
      ctxSize,
      "--image-max-tokens",
      imageMaxTokens,
      "--parallel",
      parallel,
      "--batch-size",
      batchSize,
      "--ubatch-size",
      ubatchSize,
      "--cache-type-k",
      cacheTypeK,
      "--cache-type-v",
      cacheTypeV,
      "--repeat-penalty",
      repeatPenalty,
      "--repeat-last-n",
      repeatLastN,
      "--temp",
      temp,
      "--top-p",
      topP,
      "--top-k",
      topK,
    );

    // 设置里的 `-1` 语义是"所有层都放 GPU"（UI 标签：`models.params.gpuLayers` 写作
    // 「GPU 层数（-1 全部）」）。但 llama-server 不认 -1，而**完全不传** `--n-gpu-layers`
    // 时它的默认值是 0 = 纯 CPU —— 早先这里对 -1 直接跳过参数，等于用户按提示填了
    // "全部"，实际却跑在 CPU 上（换了 GPU 版二进制也不生效，且现象只是"慢"，极难察觉）。
    // 所以 -1 必须翻译成一个足够大的层数，让 llama.cpp 自行截断到真实层数。
    const nGpuLayers = gpuLayers === "-1" ? "999" : gpuLayers;
    if (nGpuLayers) {
      args.push("--n-gpu-layers", nGpuLayers);
    }

    if (serverArgs.noMmprojOffload) {
      args.push("--no-mmproj-offload");
    }

    if (loadMode.trim()) {
      args.push("--load-mode", loadMode.trim());
    }

    // Qwen4（MoE + 外挂 Engram）：把专属参数插在通用参数之后、SERVER_EXTRA_ARGS
    // 之前 —— 既有参数不能少（--ple / --moe-cache-mib / 懒加载都必需），又保留
    // 用户显式写进 extra 的同名 flag 覆盖的能力（llama.cpp getopt 后者覆盖前者）。
    args.push(...this.qwen4Args(model));

    const extra = getSetting("SERVER_EXTRA_ARGS");
    // KV shifting：llama.cpp 的 --cache-reuse 允许通过 KV 移动复用**非前缀位置**的缓存块
    //（介于纯前缀匹配与 AKV 自由 drop 之间的现成能力，默认禁用）。压缩改写历史中间段后，
    // 后续的大块（最近上下文）仍可能被复用，减少 re-prefill。256 token chunk 是经验默认，
    // 用户在 SERVER_EXTRA_ARGS 里显式设了 --cache-reuse 就尊重用户值不重复加。
    if (!extra.includes("--cache-reuse") && !extra.includes("-cache-reuse")) {
      args.push("--cache-reuse", "256");
    }
    // 新架构兼容：flash-attn 把 prefill 计算缓冲从随 ctx 线性膨胀压到常量级
    //（Inkling/MiniCPM 这类 VLM 不开时 pp buffer 能到 8GB，16GB 卡直接 OOM），
    // --jinja 让 reasoning_effort / 工具 schema 通过模型 chat template 生效。
    // 放在 extra 之前：用户在 extra 里写了同名 flag 时由 compatFlagsForArgs 识别并跳过。
    args.push(...compatFlagsForArgs(extra, (getSetting("SERVER_AUTO_COMPAT") || "1") === "1"));
    args.push(...promptCacheArgs(extra));
    // Inkling-2-Mini 专属提速档（实测调参）：追加在 profile 值之后、extra 之前；
    // extra 里显式写的同名参数由 explicitFlagNames 判定跳过，用户值永远优先。
    args.push(
      ...inklingFastArgs({
        modelPathOrRef: model.kind === "local" ? model.path : model.ref,
        enabled: (getSetting("LLAMA_INKLING_FAST_ENABLED") || "1") === "1",
        extra,
      }),
    );
    if (extra.trim()) args.push(...extra.trim().split(/\s+/));

    return args;
  }

  async start(): Promise<StartResult> {
    if (
      this.serverStatus === "running" ||
      this.serverStatus === "starting" ||
      this.serverStatus === "downloading"
    ) {
      // 中文提示 + 说明当前阶段：旧文案 "Server already running" 在"启动中"时
      // 同样出现，用户重复点击只会看到一句看不懂的英文，以为没反应就继续点。
      const phase = this.serverStatus === "running" ? "运行中" : "启动中";
      return { ok: false, error: `推理服务器${phase}，请等待当前流程完成再操作` };
    }

    // 端口预检：目标端口上已有健康的推理服务（上一次启动的实例仍在加载 / 已完成
    // 但 UI 状态丢失）→ 直接复用，不再 spawn 第二个进程。
    // 大模型 mlock 实例常驻 12GB 级内存，重复 spawn 会把 RAM 吃光（用户现场：
    // "点了几次启动，资源被占完"）。
    const prePort = this.overrides.port ?? (getSetting("SERVER_PORT") || DEFAULT_INFERENCE_PORT);
    if (await this.isServingOnPort(prePort)) {
      this.appendLog(`[检测到端口 ${prePort} 上已有推理服务在运行，直接复用，不重复启动]\n`);
      this.setStatus("running");
      markServerStarted();
      return { ok: true };
    }

    const serverArgs = this.getProfileServerArgs();

    const model = this.resolveModel();
    if (model.kind === "hf" && !model.ref) {
      return { ok: false, error: "No model configured" };
    }

    // GPU 状态初始化：wanted = 用户期望的后端（Windows 按设置/硬件探测，
    // macOS 内建 Metal，Linux 只有 CPU 构建）。后续按安装/切换结果和启动日志修正。
    const wanted =
      process.platform === "darwin"
        ? "metal"
        : process.platform === "win32"
          ? wantedBackend()
          : "cpu";
    this.gpuStatus = { wanted, actual: wanted, degraded: false };

    // 自定义二进制（Qwen4 nightly）自带匹配的 CUDA 构建，不走应用内置引擎的
    // 后端核对/重装逻辑 —— 那套逻辑只看 userData 里的引擎，跟自定义路径无关，
    // 贸然重装既浪费时间又可能把启动挡在无关的安装失败上。
    let binary = await this.checkBinary();
    const usingCustomBinary = binary.mode === "custom" || binary.mode === "bundled-qwen4";
    if (!binary.found) {
      // 未检测到 llama-server：自动安装推理引擎（llama.cpp 官方预编译包），
      // 不再把"请手动安装"甩给用户。下载走 GitHub Release 多镜像回退，进度以
      // "downloading" 状态呈现；失败才回退到安装错误信息。
      this.setStatus("downloading");
      this.appendLog("\n[未检测到 llama-server，正在自动安装推理引擎（llama.cpp）...]\n");
      // 自动安装要走 GitHub Release（可能几分钟、也可能被网络卡住）：落一条 app.log，
      // 否则「点了启动一直准备中」在日志里完全查不到走到哪一步。
      logEvent({
        level: "info",
        source: "server",
        event: "engine.install.started",
        message: "未检测到 llama-server，开始自动安装推理引擎",
        detail: { engine: "llama.cpp", backend: wanted },
      });
      const install = await downloadLlamaEngine();
      if (!install.ok) {
        logEvent({
          level: "error",
          source: "server",
          event: "engine.install.failed",
          message: install.error ?? "推理引擎安装失败",
          detail: { engine: "llama.cpp", backend: wanted },
        });
        this.appendLog(`[自动安装失败：${install.error ?? "未知错误"}]\n`);
        this.setStatus("error");
        this.lastError = install.error ?? "推理引擎安装失败";
        return { ok: false, error: this.lastError };
      }
      logEvent({
        level: "info",
        source: "server",
        event: "engine.install.success",
        message: "推理引擎安装完成",
        detail: {
          engine: "llama.cpp",
          version: install.version ?? null,
          backend: install.backend ?? null,
        },
      });
      this.appendLog(
        `[推理引擎安装完成（${install.version ?? "未知版本"}，后端 ${install.backend ?? "?"}），正在启动...]\n`,
      );
      // 新装引擎的后端就是 wanted（downloadLlamaEngine 按 wantedBackend 选包）。
      this.gpuStatus.actual = install.backend ?? wanted;
      binary = await this.checkBinary();
      if (!binary.found) {
        this.setStatus("error");
        this.lastError = "自动安装后仍找不到 llama-server";
        return { ok: false, error: this.lastError };
      }
    } else if (process.platform === "win32" && !usingCustomBinary) {
      // 已有引擎：核对构建后端与期望（设置 SERVER_ENGINE_BACKEND，auto=按硬件
      // 探测）。老用户装的是纯 CPU 构建，这里就是"GPU 层数填了却不生效"的
      // 修复入口 —— 后端不匹配时自动重装对应构建（CPU→Vulkan/CUDA）。
      const be = await ensureLlamaBackend();
      if (be.changed) {
        if (be.ok) {
          // fixed 标记区分"换了构建"与"只补装了 CUDA 运行时"（后者不动主包）。
          // 修复事件落 app.log：装了 cuda 包却缺运行时的存量机器，靠这条记录定位。
          if (be.fixed === "cuda-runtime") {
            logEvent({
              level: "warn",
              source: "server",
              event: "engine.cuda.runtime_fixed",
              message: "已补装 CUDA 运行时组件（cudart / cublas），此前 GPU 后端无法加载",
              detail: { backend: be.backend },
            });
          }
          this.appendLog(
            be.fixed === "cuda-runtime"
              ? `[已补装 CUDA 运行时组件（cudart / cublas），GPU 加速本次启动即生效]\n`
              : `[推理引擎已切换为 ${be.backend} 构建（原为 CPU 构建），本次启动即生效]\n`,
          );
          this.gpuStatus.actual = be.backend;
          binary = await this.checkBinary();
          if (!binary.found) {
            this.setStatus("error");
            this.lastError = "后端切换后找不到 llama-server";
            return { ok: false, error: this.lastError };
          }
        } else {
          // 切换失败 = 明确报错，绝不带病启动。旧做法是"写句日志然后拿旧引擎
          // 继续"：旧引擎若是 CPU 构建，启动命令里的 --n-gpu-layers 999 只会让
          // llama.cpp 打一句 init failed 再纯 CPU 跑 —— 用户侧看到的就是
          // "选了 CUDA、GPU 占用 0%"，而真相淹没在几千行加载日志里。宁可起不来，
          // 也不能假装在 GPU 上跑。
          const reason = be.error ?? "未知错误";
          const message =
            `引擎后端切换为 ${be.backend} 构建失败：${reason}。` +
            `请检查网络/代理后重试；或在「设置 → 推理引擎 → 引擎后端」里改为与已装构建一致。`;
          this.appendLog(`[引擎后端切换失败] ${message}\n`);
          this.gpuStatus.actual = "cpu";
          this.gpuStatus.degraded = wanted !== "cpu";
          this.gpuStatus.warning = message;
          this.lastError = message;
          this.setStatus("error");
          logEvent({
            level: "error",
            source: "server",
            event: "engine.backend.switch_failed",
            message,
            detail: { backend: be.backend, wanted, reason },
          });
          return { ok: false, error: message };
        }
      } else {
        // 后端已匹配
        this.gpuStatus.actual = be.backend;
      }
    }

    const args = this.buildArgs(model, serverArgs);
    const llamaPath = binary.path!;
    const hadMmproj = args.includes("--mmproj");
    let result = await this.spawnAndWait(llamaPath, args);

    // 投影文件是按目录猜的，猜错的那一种（文件合法、但不是这个模型的）只有运行时
    // 才暴露：llama-server 在加载 CLIP 时失败并**直接退出**。没有这一步，一个放错
    // 位置的 mmproj 就能把本来跑得好好的模型变成"起不来"，而且报错还指向模型。
    // 去掉投影重试一次：视觉能力没了，模型可用 —— 这是可接受的降级，反过来不是。
    if (!result.ok && hadMmproj && isProjectorFailure(this.serverLogs)) {
      const reason = extractStartupError(this.serverLogs, "failed to load multimodal projector");
      this.mmprojSuppressed = true;
      const message = `投影文件（mmproj）加载失败，已去掉它重试 —— 本模型本次运行不接受图片输入。原因：${reason}`;
      this.appendLog(`\n[mmproj] ${message}\n`);
      logEvent({
        level: "warn",
        source: "server",
        event: "engine.mmproj.rejected",
        message,
        detail: { model: model.kind === "local" ? model.path : model.ref, reason },
      });
      result = await this.spawnAndWait(llamaPath, this.buildArgs(model, serverArgs));
    }

    // 草稿模型同理：按目录自动配对的 dspark 可能损坏 / 词表不匹配 / llama.cpp 构建
    // 太老不认识 draft-dspark。去掉 -md 重试一次：只是退回普通解码速度，模型可用
    // —— 与 mmproj 一样「保可用、降增强」的降级方向。
    const hadDraft = args.includes("-md");
    if (!result.ok && hadDraft && !this.draftSuppressed && isDraftFailure(this.serverLogs)) {
      const reason = extractStartupError(this.serverLogs, "草稿模型加载失败");
      this.draftSuppressed = true;
      const message = `草稿模型（DSpark）加载失败，已去掉 -md 重试 —— 本次运行不启用推测解码。原因：${reason}`;
      this.appendLog(`\n[draft] ${message}\n`);
      logEvent({
        level: "warn",
        source: "server",
        event: "engine.draft.rejected",
        message,
        detail: { model: model.kind === "local" ? model.path : model.ref, reason },
      });
      result = await this.spawnAndWait(llamaPath, this.buildArgs(model, serverArgs));
    }

    // 显存 OOM 自动降参（仅一次）。放在 mmproj/draft 之后：那两类是「文件不兼容」，
    // 降参救不了；放在 CUDA→Vulkan 回退之前：OOM 是容量问题，换后端不解决，
    // 而回退会重新下载几百 MB 引擎包，代价高得多。
    //
    // 典型现场（用户 16GB Arc + Inkling-2-Mini Q4_K_M）：权重加载成功，死在
    // `failed to allocate compute pp buffers`，pp buffer 要 8.14GB 而只剩 3GB。
    // 即使已注入 flash-attn，超长 ctx + MoE 中间图仍可能撑爆，故留这一道兜底。
    if (
      !result.ok &&
      !this.vramRetryTried &&
      (getSetting("SERVER_AUTO_COMPAT") || "1") === "1" &&
      isVramOomFailure(this.attemptLogs)
    ) {
      this.vramRetryTried = true;
      const reason = extractStartupError(this.attemptLogs, "compute pp buffer 分配失败");
      const tunedArgs = reduceArgsForVram(this.buildArgs(model, serverArgs));
      const message =
        `检测到显存不足（${reason || "计算缓冲区分配失败"}），` +
        `已自动收敛上下文/批量参数后重试一次。若仍失败，请换更小的量化档或减少 GPU 层数。`;
      this.appendLog(`\n[显存 OOM] ${message}\n`);
      logEvent({
        level: "warn",
        source: "server",
        event: "engine.vram.oom_retry",
        message,
        detail: { model: model.kind === "local" ? model.path : model.ref, reason, tunedArgs },
      });
      result = await this.spawnAndWait(llamaPath, tunedArgs);
    }

    // 运行时 CUDA 失败自动回退 Vulkan（仅 auto 模式、一次为限）。
    //
    // 场景：探测选了 cuda（有 nvidia-smi），启动日志却明确打了 CUDA 初始化
    // 失败 —— 典型是驱动太老跑不动 CUDA 12 运行时。server 还活着但纯 CPU 跑。
    // auto 模式的语义就是"给我能用的 GPU 加速"，所以自动换 vulkan 构建重启一次
    // （Vulkan ICD 覆盖面比 CUDA 宽得多，老驱动基本都带）。用户显式选了 cuda 的
    // 不越权回退 —— 尊重明确的选择，只留降级警告。决策见 shouldFallbackToVulkan。
    if (
      shouldFallbackToVulkan({
        started: result.ok,
        platform: process.platform,
        wanted: this.gpuStatus?.wanted,
        actual: this.gpuStatus?.actual,
        cudaFailInLogs: GPU_CUDA_FAIL_RE.test(this.serverLogs),
        alreadyTried: this.runtimeFallbackTried,
        backendSetting: getSetting("SERVER_ENGINE_BACKEND") || "auto",
      })
    ) {
      this.runtimeFallbackTried = true;
      const reason = extractStartupError(this.serverLogs, "CUDA 初始化失败");
      this.appendLog(
        `\n[CUDA 运行时初始化失败（${reason || "原因见日志"}），正在自动切换 Vulkan 后端重试...]\n`,
      );
      logEvent({
        level: "warn",
        source: "server",
        event: "engine.cuda.runtime_fallback",
        message: "CUDA 运行时初始化失败，自动回退 Vulkan 后端",
        detail: { reason, model: model.kind === "local" ? model.path : model.ref },
      });
      const savedMmprojSuppressed = this.mmprojSuppressed;
      const savedDraftSuppressed = this.draftSuppressed;
      await this.stop();
      this.mmprojSuppressed = savedMmprojSuppressed;
      this.draftSuppressed = savedDraftSuppressed;
      const be = await ensureLlamaBackend("vulkan");
      if (be.ok) {
        // 回退成功：后期望就是 vulkan（等效 GPU 加速，不算降级）。
        if (this.gpuStatus) {
          this.gpuStatus.wanted = "vulkan";
          this.gpuStatus.actual = "vulkan";
          this.gpuStatus.degraded = false;
          this.gpuStatus.warning = undefined;
          this.gpuStatus.unverified = false;
        }
        this.appendLog(`[已切换为 Vulkan 构建，正在以 Vulkan 后端重新启动...]\n`);
        const reborn = await this.checkBinary();
        if (reborn.found) {
          result = await this.spawnAndWait(reborn.path!, this.buildArgs(model, serverArgs));
        } else {
          const err = "Vulkan 构建安装后找不到 llama-server";
          result = { ok: false, error: err };
          this.setStatus("error");
          this.lastError = err;
        }
      } else {
        // Vulkan 也装不上（网络等）：用原引擎再起一次 —— 纯 CPU 跑 + 降级警告，
        // 比"直接失败"好（模型还能用），警告会由 parseGpuFromLogs 重新挂上。
        this.appendLog(`[Vulkan 回退失败：${be.error ?? "未知错误"}，将以 CPU 模式继续运行]\n`);
        logEvent({
          level: "warn",
          source: "server",
          event: "engine.cuda.fallback_failed",
          message: "CUDA 失败后回退 Vulkan 也失败，以 CPU 模式运行",
          detail: { reason: be.error },
        });
        result = await this.spawnAndWait(llamaPath, this.buildArgs(model, serverArgs));
      }
    }

    return result;
  }

  /** 启动一次并等到就绪（或失败）。带投影与去掉投影的重试各调一次，别无他用。 */
  private async spawnAndWait(llamaPath: string, args: string[]): Promise<StartResult> {
    this.lastError = "";
    this.setStatus("starting");
    this.attemptLogs = "";
    this.appendLog(`$ llama-server ${args.join(" ")}\n`);

    try {
      const usePty = process.platform === "darwin";
      const cmd = usePty ? ["script", "-q", "/dev/null", llamaPath, ...args] : [llamaPath, ...args];

      this.serverProcess = spawnServerProcess(cmd);
      pumpServerOutput(this.serverProcess, this.appendLog.bind(this));

      this.serverProcess.exited
        .then((code) => {
          this.serverProcess = null;
          if (code === 0 || this.getStatus() === "stopped") {
            this.appendLog(`\n[server exited with code ${code}]\n`);
            this.setStatus("stopped");
          } else {
            this.lastError = extractStartupError(
              this.serverLogs,
              `Process exited with code ${code ?? 1}`,
            );
            this.appendLog(`\n[server exited with code ${code}]\n`);
            this.setStatus("error");
          }
        })
        .catch(() => {
          this.serverProcess = null;
          this.setStatus("error");
        });

      const port = this.overrides.port ?? (getSetting("SERVER_PORT") || DEFAULT_INFERENCE_PORT);
      const healthUrl = `http://localhost:${port}/health`;
      // 就绪等待的 idle 上限 360s（原 120s）。大权重 + 慢盘会长时间零输出：
      // 实测 12.7GB 模型放机械盘 + `--load-mode mlock`（全量锁入 RAM）加载
      // 155 秒期间一行日志都不打 —— DOWNLOAD_PATTERN 无从匹配，120s 必假超时
      // （进程还在正常加载，应用却报 "failed to become ready"）。360s 覆盖
      // 12.7GB @ HDD ~85MB/s + 余量；进程真挂死仍能超时退出。
      const maxIdleAttempts = 360;
      let idleCount = 0;
      // 加载期进度心跳：llama-server 在 mlock 全量读权重时一行日志都不打，
      // UI 的日志区与状态因此整段"死寂"（用户现场："点了启动不知道有没有成功"）。
      // 每 15s 由应用侧补一条进度（带已等秒数 + 预期耗时），界面就有滚动反馈，
      // 也能区分"正在慢速加载"与"真的卡死"。
      let lastHeartbeatAt = 0;
      this.appendLog(
        `[推理服务器启动中] 大模型首次加载需从磁盘读取全部权重（mlock，实测约 2~3 分钟），` +
          `期间无输出属正常，请勿重复点击启动\n`,
      );
      this.lastDownloadActivityAt = 0;

      while (true) {
        await Bun.sleep(1000);
        const status = this.getStatus();
        if (status !== "starting" && status !== "downloading") break;
        try {
          // asQuietProbe：就绪轮询在服务绑定端口前必然拒连（每秒一次），这是启动的
          // 正常节奏而不是故障 —— 不加标记会把 app.log 刷成 error 海。
          const res = await fetch(
            healthUrl,
            asQuietProbe({ signal: AbortSignal.timeout(2000) }),
          );
          if (res.ok) {
            this.setStatus("running");
            this.appendLog("\n[server is ready]\n");
            // server 就绪意味着启动日志已基本完整，此刻先解析一轮 GPU 初始化痕迹
            // （例如 CUDA 驱动不兼容时 ggml_cuda_init 失败、引擎静默回退 CPU 的场景，
            // 仅靠 BACKEND 文件标记是检测不到的）。没有日志结论时再起后台任务终判
            // （管道尾部 + 进程模块验证）—— 单凭"日志没打"就判降级是误判，见
            // settleGpuStatus 的注释。
            this.parseGpuFromLogs();
            if (
              this.gpuStatus &&
              this.gpuStatus.wanted !== "cpu" &&
              parseGpuLogVerdict(this.serverLogs).verdict === "unknown"
            ) {
              void this.settleGpuStatus(llamaPath);
            }
            markServerStarted();
            return { ok: true };
          }
        } catch {
          // not ready yet
        }

        const downloadActive = Date.now() - this.lastDownloadActivityAt < 5000;
        if (downloadActive) {
          idleCount = 0;
        } else {
          idleCount += 1;
          if (Date.now() - lastHeartbeatAt > 15_000) {
            lastHeartbeatAt = Date.now();
            this.appendLog(`[推理服务器启动中] 已等待 ${idleCount}s（预计 2~3 分钟完成）\n`);
          }
          if (idleCount >= maxIdleAttempts) break;
        }
      }

      const status = this.getStatus();
      if (status === "starting" || status === "downloading") {
        this.lastError = extractStartupError(
          this.serverLogs,
          "Server failed to become ready within timeout",
        );
        // 超时兜底：进程大概率还活着（加载卡死 / 权重损坏 / 磁盘太慢），只标 error
        // 不杀的话就是一个继续吃内存的孤儿 —— 状态还显示失败，用户重启又撞端口。
        // 防卡死语境下必须杀掉（stop 的 SIGTERM→SIGKILL 梯度这里等不起，直接 SIGKILL）。
        if (this.serverProcess) {
          try {
            killProcessTree(this.serverProcess, "SIGKILL");
          } catch {
            // already dead
          }
          this.serverProcess = null;
        }
        this.setStatus("error");
        return { ok: false, error: this.lastError };
      }

      return this.getStatus() === "running"
        ? { ok: true }
        : { ok: false, error: extractStartupError(this.serverLogs, this.lastError) };
    } catch (e) {
      this.lastError = String(e);
      this.setStatus("error");
      return { ok: false, error: this.lastError };
    }
  }

  async stop(): Promise<void> {
    // 用户显式停一次就是「重新配对」的时机：上一次因为投影文件起不来而压制的注入
    // 在这里复位，修好文件 / 换了模型再启动就会重新带上 --mmproj。
    this.mmprojSuppressed = false;
    this.draftSuppressed = false;
    this.vramRetryTried = false;
    if (!this.serverProcess) {
      this.setStatus("stopped");
      return;
    }

    const proc = this.serverProcess;
    this.setStatus("stopped");
    this.appendLog("\n[stopping server...]\n");

    killProcessTree(proc, "SIGTERM");

    const exited = await waitExit(proc, 5000);

    if (!exited) {
      killProcessTree(proc, "SIGKILL");
      await proc.exited.catch(() => {});
    }

    this.serverProcess = null;
  }

  async restart(): Promise<StartResult> {
    await this.stop();
    return this.start();
  }

  forceKill() {
    if (this.serverProcess) {
      try {
        killProcessTree(this.serverProcess, "SIGKILL");
      } catch {
        // already dead
      }
      this.serverProcess = null;
    }
  }
}
