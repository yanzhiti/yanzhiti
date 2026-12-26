/**
 * llama.cpp 引擎（llama-server）的一键安装。
 *
 * 与 whisper-engine 同一套模式：官方 GitHub Release 预编译资产（全部平台均有
 * 官方构建，无需 conda 回退），解压到 userData/engines/llamacpp/current/。
 * 运行时解析顺序：应用内置引擎 → PATH（brew 等）。macOS 资产自带 Metal ggml
 * 后端（libggml-metal.dylib），解压即可用，无额外依赖。
 */

import {
  chmodSync,
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  renameSync,
  rmSync,
  statSync,
} from "fs";
import path from "path";
import { LLAMA_CPP_REPO } from "../shared/llamacpp";
import { getSetting } from "./db/settings";
import { fetchEngineAssetToFile } from "./engine-progress";
import { logEvent } from "./app-log";
import { getDataDir } from "./paths";
import { detectBuildTagTtlMs } from "./build-tag-ttl-detector";
import { spawnSync } from "./proc";

/**
 * Windows 预构建后端：官方 Release 同一个构建号会发 cpu / vulkan / cuda 三种包。
 * - cpu：纯 CPU（旧版一键安装只装这个，是"GPU 永远 0%"的总根）；
 * - vulkan：Intel 核显 / AMD / 无 CUDA 的显卡都能用（llama.cpp 自带 dxgi 枚举）；
 * - cuda：NVIDIA 显卡（装了驱动即有 nvidia-smi）。
 * macOS 构建内建 Metal，无此选择；Linux 的 ubuntu 包为 CPU 构建。
 */
export type LlamaBackend = "cpu" | "vulkan" | "cuda";

/**
 * CUDA 主包对应的运行时大版本。官方资产名里带着它（cuda-12.4 主包 + cudart-12.4
 * 运行时包），将来升级要两处一起换；选 12.4 而不是 13.x 是驱动覆盖面考虑
 * （见 releaseAssetName）。
 */
const CUDA_RUNTIME_VERSION = "12.4";

/**
 * 官方 CUDA 预编译包的坑：`llama-b*-bin-win-cuda-12.4-x64.zip` **不含** CUDA
 * 运行时（cudart / cublas），而 `ggml-cuda.dll` 静态依赖它们 —— 缺了就
 * LoadLibrary 失败，llama-server 连 `ggml_cuda_init` 日志都不打、静默没有 GPU
 * 后端。运行时在同 Release 页面另一个**固定名**资产
 * `cudart-llama-bin-win-cuda-12.4-x64.zip`（不带构建号，内容与构建号无关），
 * 必须一并下载解压到 llama-server 同目录。LM Studio 之类自带捆绑 CUDA
 * runtime，所以「别家能用 CUDA、这里不行」的现场十有八九就是缺这个包。
 */
const CUDART_ASSET_NAME = `cudart-llama-bin-win-cuda-${CUDA_RUNTIME_VERSION}-x64.zip`;

/** ggml-cuda.dll 静态依赖的 CUDA 运行时 DLL（对应 CUDA_RUNTIME_VERSION 大版本）。 */
const CUDA_RUNTIME_DLLS = ["cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll"];

export type LlamaEngineInfo = {
  installed: boolean;
  version: string | null;
  binaryPath: string | null;
  /** 当前平台是否支持一键安装。 */
  supported: boolean;
  /** 已安装引擎的构建后端（旧安装无标记时记为 cpu）。 */
  backend: LlamaBackend;
};

/** 每个后端在 Windows 上的特征 DLL（官方预编译包自带；CPU 包两者皆无）。 */
function backendDllName(backend: LlamaBackend): string {
  if (backend === "cuda") return "ggml-cuda.dll";
  if (backend === "vulkan") return "ggml-vulkan.dll";
  return "ggml-base.dll";
}

/**
 * Windows 上 cuda 构建是否带齐了 CUDA 运行时（cudart / cublas DLL）。
 * 只有 ggml-cuda.dll、缺运行时的「cuda 构建」是残缺的：启动时 CUDA 后端
 * 加载不了，GPU 一个层都不会卸载。导出供测试直接校验。
 */
export function cudaRuntimeComplete(engineRoot: string): boolean {
  if (process.platform !== "win32") return true;
  return CUDA_RUNTIME_DLLS.every((dll) => existsSync(path.join(engineRoot, dll)));
}

/**
 * 从磁盘实物推断引擎目录的构建后端（仅 Windows 有多构建之分）。
 * 有 llama-server.exe 却没有任何后端 DLL = CPU 构建；目录不存在返回 null。
 *
 * 为什么不能只信 BACKEND 标记：标记可能损坏、被外部工具改动、或用户从别的机器
 * 拷了目录过来。标记说谎的后果正是"选了 CUDA 却拿 CPU 包启动"—— GPU 永远 0%，
 * 而现场只有一句看不太懂的日志。磁盘实物才是唯一真相。
 *
 * 导出供测试直接校验（llama-engine.test.ts 拿假 DLL 目录钉这套识别）。
 */
export function detectInstalledBackend(engineRoot: string): LlamaBackend | null {
  if (process.platform !== "win32") return null;
  if (!existsSync(path.join(engineRoot, "llama-server.exe"))) return null;
  // cuda 优先于 vulkan：只有 cuda 包会同时带 ggml-cuda.dll（vulkan 包不带它）。
  if (existsSync(path.join(engineRoot, backendDllName("cuda")))) return "cuda";
  if (existsSync(path.join(engineRoot, backendDllName("vulkan")))) return "vulkan";
  return "cpu";
}

/**
 * 读引擎目录里的 BACKEND 标记（finalize 安装成功时写入）。
 *
 * Windows 优先按磁盘实物（特征 DLL）判断，标记只作兜底；非 Windows 只有标记
 * 一条路（macOS 内建 Metal，Linux 的官方包是 CPU 构建）。
 */
async function installedBackend(): Promise<LlamaBackend> {
  const engineRoot = getEngineRoot();
  const detected = detectInstalledBackend(engineRoot);
  if (detected) return detected;
  try {
    const p = path.join(engineRoot, "BACKEND");
    if (existsSync(p)) {
      const v = (await Bun.file(p).text()).trim().toLowerCase();
      if (v === "vulkan" || v === "cuda" || v === "cpu") return v;
    }
  } catch {
    // ignore
  }
  // 旧安装没有标记：当年只会装 CPU 构建，按 cpu 处理（触发后端升级重装）。
  return "cpu";
}

/** 从 nightly tag（形如 b12345）解析构建编号；不是 b 编号返回 null。 */
function parseBuildNumber(tag: string): number | null {
  const m = /^b(\d+)$/i.exec(tag.trim());
  return m ? Number(m[1]) : null;
}

/**
 * latest 是否比 current 新（llama.cpp nightly 构建号比较）。
 * current 为 null（没装 / 读不到版本）时算有新版；两边都是 b 编号时按**数字**
 * 比较（b999 < b1000，字符串比较会把 b999 误判成更新）；编号不可比的异常 tag
 * 按"不同即新"处理 —— 保守地提示更新，决定权交给用户。
 */
export function isNewerBuild(latest: string, current: string | null): boolean {
  if (!current) return true;
  if (latest === current) return false;
  const l = parseBuildNumber(latest);
  const c = parseBuildNumber(current);
  if (l !== null && c !== null) return l > c;
  return true;
}

let cachedDetect: LlamaBackend | null = null;

/** GPU 探测的原始事实（与决策分离，便于单测覆盖全硬件矩阵）。 */
export type GpuProbe = {
  /** nvidia-smi 可用（磁盘上或 PATH 上）。 */
  nvidiaSmi: boolean;
  /** nvidia-smi 报告的驱动版本（如 "582.78"）；读不到为 null。 */
  nvidiaDriver: string | null;
  /** Win32_VideoController 枚举出的全部适配器名（'|' 连接）；枚举失败为 null。 */
  adapterNames: string | null;
};

/**
 * CUDA 12 运行时的最低驱动版本（minor version compatibility 下限 525.60.13）。
 * 官方 cudart 12.x 包在更老的驱动（4xx 系列很常见：Quadro K/P 老机器、多年
 * 没更新驱动的 GeForce）上加载即失败——那种机器选 cuda 包只会得到一个
 * 永远跑不了 GPU 的构建，vulkan 反而能加速。
 */
const CUDA_MIN_DRIVER_MAJOR = 525;

/** 解析 nvidia-smi 的 driver_version（"582.78" / "566.36"）→ 主版本号；不可解析为 null。 */
export function parseDriverMajor(version: string | null): number | null {
  if (!version) return null;
  const m = /(\d+)\./.exec(version.trim());
  return m ? Number(m[1]) : null;
}

/**
 * 硬件探测决策（纯函数，全硬件矩阵的单测就钉在这里）：
 * - NVIDIA 且驱动 ≥ CUDA 门槛 → cuda（含 cudart 运行时后的完整链路）；
 * - NVIDIA 但驱动太老 → vulkan（老驱动几乎都带 Vulkan ICD，CUDA 12 跑不了）；
 *   驱动版本读不到时保守给 cuda —— 真跑不了还有运行时自动回退兜底；
 * - 无 NVIDIA、有 Intel/AMD 核显独显 → vulkan（核显加速的唯一免依赖路径；
 *   CUDA/SYCL/ROCm 都要额外运行时）；
 * - 都没有 / 枚举失败 → cpu（虚拟机、远程桌面、纯 CPU 服务器 —— 保守可用）。
 */
export function pickBackendFromGpuProbe(probe: GpuProbe): LlamaBackend {
  if (probe.nvidiaSmi) {
    const major = parseDriverMajor(probe.nvidiaDriver);
    if (major !== null && major < CUDA_MIN_DRIVER_MAJOR) return "vulkan";
    return "cuda";
  }
  if (probe.adapterNames) {
    // nvidia-smi 不在但适配器名里有 NVIDIA（罕见：驱动装了一半 / PATH 异常）。
    if (/nvidia/i.test(probe.adapterNames)) return "cuda";
    if (
      /intel|amd|radeon|arc|iris|uhd|uhd graphics|vega|rx \d|geforce|quadro|tesla/i.test(
        probe.adapterNames,
      )
    ) {
      return "vulkan";
    }
  }
  return "cpu";
}

/** 采集本机 GPU 事实（仅 Windows x64 有多构建之分；其它平台不需要）。 */
function collectGpuProbe(): GpuProbe {
  const probe: GpuProbe = { nvidiaSmi: false, nvidiaDriver: null, adapterNames: null };
  if (process.platform !== "win32" || process.arch !== "x64") return probe;
  const smiOnDisk = existsSync("C:\\Windows\\System32\\nvidia-smi.exe");
  let smiOnPath: string | null = null;
  try {
    smiOnPath = Bun.which("nvidia-smi");
  } catch {
    // ignore
  }
  probe.nvidiaSmi = smiOnDisk || !!smiOnPath;
  if (probe.nvidiaSmi) {
    // 驱动版本决定 CUDA 12 运行时能不能跑：nvidia-smi 挂了/输出异常 → null，
    // 决策函数会保守地选 cuda（运行时还有自动回退兜底）。
    // 用实际找到的那个 nvidia-smi（System32 或 PATH 上的）。
    const smiBin = smiOnDisk ? "C:\\Windows\\System32\\nvidia-smi.exe" : (smiOnPath ?? "");
    try {
      const smi = spawnSync([smiBin, "--query-gpu=driver_version", "--format=csv,noheader"], {
        stdout: "pipe",
        stderr: "pipe",
        timeout: 15_000,
      });
      if (smi.exitCode === 0) {
        const v = smi.stdout
          .toString()
          .split(/\r?\n/)
          .find((l) => l.trim());
        if (v) probe.nvidiaDriver = v.trim();
      }
    } catch {
      // ignore
    }
  } else {
    // 没有 NVIDIA → 枚举显卡适配器（Intel/AMD 核显走 Vulkan）。
    try {
      const ps = spawnSync(
        [
          "powershell.exe",
          "-NoProfile",
          "-Command",
          "(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name) -join '|'",
        ],
        { stdout: "pipe", stderr: "pipe", timeout: 15_000 },
      );
      const names = ps.stdout.toString();
      if (names.trim()) probe.adapterNames = names;
    } catch {
      // 探测失败保持 cpu —— 至少还能用
    }
  }
  return probe;
}

/** 探测本机可用的 GPU 后端（结果缓存；仅 Windows 有多构建之分）。 */
export function detectGpuBackend(): LlamaBackend {
  if (cachedDetect) return cachedDetect;
  const backend = pickBackendFromGpuProbe(collectGpuProbe());
  cachedDetect = backend;
  return backend;
}

/** 用户期望的引擎后端：显式设置优先，`auto` 时按本机硬件探测。 */
export function wantedBackend(): LlamaBackend {
  const s = (getSetting("SERVER_ENGINE_BACKEND") || "auto").trim().toLowerCase();
  if (s === "cuda" || s === "vulkan" || s === "cpu") return s;
  return detectGpuBackend();
}

function getEnginesDir(): string {
  return getDataDir("engines", "llamacpp");
}

function getEngineRoot(): string {
  return path.join(getEnginesDir(), "current");
}

function getSearchPath(): string {
  const home = process.env.HOME ?? "";
  const extra = [
    "/opt/homebrew/bin",
    "/usr/local/bin",
    home ? `${home}/.local/bin` : "",
    home ? `${home}/bin` : "",
  ];
  const current = process.env.PATH ?? "";
  return [...extra, current].join(path.delimiter);
}

async function findOnPath(name: string): Promise<string | null> {
  const p = Bun.which(name, { PATH: getSearchPath() });
  return p ?? null;
}

/**
 * 应用内置的 llama-server（userData/engines/llamacpp/current/）。
 *
 * Windows 上必须带上 `.exe`：一键安装解压出来的就是 `llama-server.exe`
 * （见下面 finalize()，它也是按 `win32 ? "llama-server.exe" : "llama-server"` 找的）。
 * 早先这里只查无扩展名的 `llama-server`，`existsSync` 在 Windows 上永远为假 →
 * 引擎明明装好了却报 "llama-server not found on PATH"（回退到 PATH 也找不到），
 * 表现成「一键安装了但根本用不了」。两个候选都试，顺序按平台偏好。
 */
function bundledBinary(name: string): string | null {
  const candidates = process.platform === "win32" ? [`${name}.exe`, name] : [name];
  for (const candidate of candidates) {
    const p = path.join(getEngineRoot(), candidate);
    if (existsSync(p)) return p;
  }
  return null;
}

/** 找到 llama-server：优先应用内置引擎，其次 PATH（brew 等）。 */
export async function resolveLlamaBinary(): Promise<string | null> {
  try {
    const bundled = bundledBinary("llama-server");
    if (bundled) return bundled;
  } catch {}
  return await findOnPath("llama-server");
}

export async function getLlamaEngineInfo(): Promise<LlamaEngineInfo> {
  const server = await resolveLlamaBinary();
  let version: string | null = null;
  try {
    const marker = path.join(getEngineRoot(), "VERSION");
    if (existsSync(marker)) version = (await Bun.file(marker).text()).trim() || null;
  } catch {
    // ignore
  }
  return {
    installed: !!server,
    version,
    binaryPath: server,
    supported: releaseAssetName() !== null,
    backend: await installedBackend(),
  };
}

// ---------------------------------------------------------------------------
// 安装收尾
// ---------------------------------------------------------------------------

/** 保证二进制可执行并写入版本标记。 */
async function finalize(engineRoot: string, version: string, backend: LlamaBackend): Promise<void> {
  const p = path.join(
    engineRoot,
    process.platform === "win32" ? "llama-server.exe" : "llama-server",
  );
  if (existsSync(p)) {
    try {
      chmodSync(p, 0o755);
    } catch {
      // Windows 无 POSIX 权限
    }
  }
  try {
    await Bun.write(path.join(engineRoot, "VERSION"), version);
  } catch {
    // ignore
  }
  // 后端标记：升级/切换后端时据此判断是否需要重装（旧安装无标记 = cpu）。
  try {
    await Bun.write(path.join(engineRoot, "BACKEND"), backend);
  } catch {
    // ignore
  }
}

function cleanupStaging(staging: string): void {
  rmSync(staging, { recursive: true, force: true });
}

/** 读引擎目录的 VERSION 标记（安装时写入，形如 b12345）。 */
async function readVersionMarker(engineRoot: string): Promise<string | null> {
  try {
    const p = path.join(engineRoot, "VERSION");
    if (existsSync(p)) return (await Bun.file(p).text()).trim() || null;
  } catch {
    // ignore
  }
  return null;
}

/**
 * 更新前把 current/ 整个备份成 prev-<版本>/（只保留最近一份，更早的删掉）。
 *
 * Windows 上运行中的引擎文件被锁时 rename 会失败 —— 备份失败不阻断更新
 * （新包已经下载完，回滚只是兜底），返回 null 由调用方记日志。
 */
async function backupCurrentEngine(): Promise<string | null> {
  const enginesDir = getEnginesDir();
  const engineRoot = getEngineRoot();
  if (!existsSync(engineRoot)) return null;
  try {
    for (const name of readdirSync(enginesDir)) {
      if (name.startsWith("prev-")) {
        rmSync(path.join(enginesDir, name), { recursive: true, force: true });
      }
    }
    const backup = path.join(
      enginesDir,
      `prev-${(await readVersionMarker(engineRoot)) ?? "unknown"}`,
    );
    renameSync(engineRoot, backup);
    return backup;
  } catch {
    return null;
  }
}

/**
 * 安装后校验内容根确实是期望后端的构建：llama-server 必须在，Windows 上还要有
 * 对应后端的特征 DLL；cuda 构建还必须带齐 CUDA 运行时（cudart / cublas）——
 * 官方 CUDA 主包不含它们，漏了就是「装了 cuda 包、GPU 还是 0%」。防止
 * "下载/解压出了个 CPU 包却按 cuda 记帐"—— 那种状态下启动命令照样带
 * --n-gpu-layers 999，llama.cpp 却只会打一句 ggml_cuda_init failed 然后纯 CPU 跑，
 * 用户看到的就是"选了 CUDA、GPU 0%"。
 *
 * 导出供测试直接校验。
 */
export function verifyEngineContent(
  contentRoot: string,
  backend: LlamaBackend,
): { ok: boolean; error?: string } {
  const marker = process.platform === "win32" ? "llama-server.exe" : "llama-server";
  if (!existsSync(path.join(contentRoot, marker))) {
    return { ok: false, error: "安装内容缺少 llama-server 二进制" };
  }
  if (process.platform === "win32" && backend !== "cpu") {
    const dll = path.join(contentRoot, backendDllName(backend));
    if (!existsSync(dll)) {
      return {
        ok: false,
        error: `安装内容缺少 ${backend} 后端 DLL（${backendDllName(backend)}），实际不是 ${backend} 构建`,
      };
    }
  }
  if (process.platform === "win32" && backend === "cuda" && !cudaRuntimeComplete(contentRoot)) {
    const missing = CUDA_RUNTIME_DLLS.filter(
      (dll) => !existsSync(path.join(contentRoot, dll)),
    ).join(", ");
    return {
      ok: false,
      error: `cuda 构建缺少 CUDA 运行时 DLL（${missing}），ggml-cuda.dll 无法加载 —— 需一并安装 ${CUDART_ASSET_NAME}`,
    };
  }
  return { ok: true };
}

// ---------------------------------------------------------------------------
// GitHub Release 资产（llama.cpp 官方每个 nightly 都发布全平台预编译包）
// ---------------------------------------------------------------------------

function releaseAssetName(backend: LlamaBackend = "cpu"): string | null {
  if (process.platform === "darwin") {
    return process.arch === "arm64"
      ? "llama-{V}-bin-macos-arm64.tar.gz"
      : "llama-{V}-bin-macos-x64.tar.gz";
  }
  if (process.platform === "linux") {
    if (process.arch === "x64") return "llama-{V}-bin-ubuntu-x64.tar.gz";
    if (process.arch === "arm64") return "llama-{V}-bin-ubuntu-arm64.tar.gz";
    return null;
  }
  if (process.platform === "win32") {
    if (process.arch !== "x64") return "llama-{V}-bin-win-cpu-arm64.zip";
    // CUDA 选 12.4 而不是 13.x：驱动覆盖面更宽（13.x 需要很新的驱动）。
    if (backend === "cuda") return `llama-{V}-bin-win-cuda-${CUDA_RUNTIME_VERSION}-x64.zip`;
    if (backend === "vulkan") return "llama-{V}-bin-win-vulkan-x64.zip";
    return "llama-{V}-bin-win-cpu-x64.zip";
  }
  return null;
}

/** 当前是否需要随主包一起安装 CUDA 运行时包（仅 Windows x64 的 cuda 后端）。 */
function needsCudart(backend: LlamaBackend): boolean {
  return process.platform === "win32" && process.arch === "x64" && backend === "cuda";
}

/** 已安装引擎作为指定后端是否完整可用（cuda 还要求 CUDA 运行时齐全）。 */
function backendUsable(backend: LlamaBackend): boolean {
  return !needsCudart(backend) || cudaRuntimeComplete(getEngineRoot());
}

/** cudart zip 的固定落盘名：资产内容与构建号无关，下载一次可跨 tag 复用。 */
function cudartZipPath(): string {
  return path.join(getEnginesDir(), ".cudart.zip");
}

/**
 * 下载官方 CUDA 运行时资产（cudart-llama-bin-win-cuda-*.zip，固定名、不带构建号，
 * 内容与构建号无关）。多镜像回退与主包同一套，且断点在镜像间共享（.part）。
 * 返回 zip 的磁盘路径（已在引擎目录，mergeCudartDlls 直接用）。
 */
async function downloadCudartAsset(tag: string): Promise<{ path: string } | { error: string }> {
  const asset = { tag, name: CUDART_ASSET_NAME };
  const dest = cudartZipPath();
  let lastError = "";
  for (const url of githubAssetUrls(asset)) {
    try {
      const { path: zipPath } = await fetchEngineAssetToFile({
        id: "llama.cpp",
        label: "llama.cpp CUDA 运行时",
        url,
        destPath: dest,
      });
      return { path: zipPath };
    } catch (e) {
      lastError = e instanceof Error ? e.message : String(e);
    }
  }
  return { error: `CUDA 运行时包（${CUDART_ASSET_NAME}）下载失败：${lastError}` };
}

/**
 * 把 cudart zip（磁盘文件）解压并合并进目标目录（llama-server 同目录）。
 * zip 内容是平铺的运行时 DLL（个别版本可能带一层目录，递归两层内收集）。
 * zip 文件由调用方落盘、调用方负责删除。抛错由调用方统一处理。
 */
function mergeCudartDlls(cudartZip: string, targetDir: string): void {
  const staging = path.join(getEnginesDir(), `.cudart-staging-${process.pid}`);
  cleanupStaging(staging);
  mkdirSync(staging, { recursive: true });
  try {
    // 与主包同一套 bsdtar 约定：System32 的 tar.exe 读 zip、相对名绕开盘符冒号。
    const tarBin =
      process.platform === "win32" && existsSync("C:\\Windows\\System32\\tar.exe")
        ? "C:\\Windows\\System32\\tar.exe"
        : "tar";
    const tar = spawnSync([tarBin, "-xf", path.basename(cudartZip), "-C", path.basename(staging)], {
      cwd: getEnginesDir(),
      stdout: "pipe",
      stderr: "pipe",
      timeout: 60_000,
    });
    if (tar.exitCode !== 0) throw new Error(tar.stderr.toString().slice(-200));
    // 收集解压出的 DLL（≤2 层深），拷进目标目录。
    const copied: string[] = [];
    const stack = [{ dir: staging, depth: 0 }];
    while (stack.length > 0) {
      const { dir, depth } = stack.pop()!;
      for (const name of readdirSync(dir)) {
        const full = path.join(dir, name);
        if (/\.dll$/i.test(name)) {
          cpSync(full, path.join(targetDir, name));
          copied.push(name);
        } else if (depth < 2 && statSync(full).isDirectory()) {
          stack.push({ dir: full, depth: depth + 1 });
        }
      }
    }
    if (copied.length === 0) throw new Error("cudart 包里没有 DLL");
  } finally {
    cleanupStaging(staging);
  }
}

/** 构建编号缓存（TTL 由 detectBuildTagTtlMs 自适应）。 */
let cachedBuildTag: { tag: string; at: number } | null = null;

/** 实际执行 GitHub 查询（无缓存）；由 fetchLatestBuildTag 包裹 TTL。 */
async function fetchLatestBuildTagUncached(): Promise<string | null> {
  const urls = [
    `https://api.github.com/repos/${LLAMA_CPP_REPO}/releases/latest`,
    "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest",
  ];
  for (const url of urls) {
    try {
      const res = await fetch(url, {
        headers: { Accept: "application/vnd.github+json" },
        signal: AbortSignal.timeout(30_000),
      });
      if (!res.ok) continue;
      const json = (await res.json()) as { tag_name?: string };
      // releases/latest 现在指向只含 nightly-tag.txt 的占位 release（tag 形如 v0.4.0），
      // 真正带二进制的 nightly 用 b12345 形式的 tag,从其资产或nightly标记文件推不出来,
      // 因此优先用 releases 列表里第一个资产名匹配 llama-b*-bin-* 的条目。
      const tag = json.tag_name;
      if (tag && /^b\d+$/.test(tag)) {
        return tag;
      }
    } catch {
      // try next
    }
  }
  // releases/latest 的 tag 不带二进制时，遍历最近 release 找带资产的
  try {
    const res = await fetch(`https://api.github.com/repos/${LLAMA_CPP_REPO}/releases?per_page=10`, {
      headers: { Accept: "application/vnd.github+json" },
      signal: AbortSignal.timeout(30_000),
    });
    if (!res.ok) return null;
    const list = (await res.json()) as Array<{
      tag_name?: string;
      assets?: Array<{ name?: string }>;
    }>;
    for (const r of list) {
      const hasBin = (r.assets ?? []).some((a) => a.name?.includes("-bin-"));
      if (hasBin && r.tag_name && /^b\d+$/.test(r.tag_name)) {
        return r.tag_name;
      }
    }
  } catch {
    // ignore
  }
  return null;
}

/**
 * 获取官方最新 nightly 的构建编号（形如 b12345）。
 * 10 分钟 TTL 缓存；force = 用户手动点「检查更新」时绕过硬缓存。
 * 查询失败不写缓存 —— 下一次检查（或 force）立刻重试，不会被坏结果粘住。
 */
async function fetchLatestBuildTag(force = false): Promise<string | null> {
  const ttlMs = detectBuildTagTtlMs({
    proxyMode: getSetting("PROXY_MODE") ?? "none",
    hasCachedValue: cachedBuildTag !== null,
  });
  if (!force && cachedBuildTag && Date.now() - cachedBuildTag.at < ttlMs) {
    return cachedBuildTag.tag;
  }
  const tag = await fetchLatestBuildTagUncached();
  if (tag) cachedBuildTag = { tag, at: Date.now() };
  return tag;
}

function githubAssetUrls(asset: { tag: string; name: string }): string[] {
  const gh = `https://github.com/${LLAMA_CPP_REPO}/releases/download/${asset.tag}/${asset.name}`;
  // 国内镜像（GitHub 加速），依次回退。
  return [gh, `https://gh-proxy.com/${gh}`, `https://ghfast.top/${gh}`];
}

/** 在解压目录里定位"内容根"（顶层形如 llama-b12345/，内含 llama-server）。 */
function findContentRoot(root: string): string | null {
  const marker = process.platform === "win32" ? "llama-server.exe" : "llama-server";
  const stack = [{ dir: root, depth: 0 }];
  while (stack.length > 0) {
    const { dir, depth } = stack.pop()!;
    try {
      const entries = readdirSync(dir, { withFileTypes: true });
      if (entries.some((e) => e.isFile() && e.name === marker)) return dir;
      if (depth < 4) {
        for (const e of entries) {
          if (e.isDirectory()) stack.push({ dir: path.join(dir, e.name), depth: depth + 1 });
        }
      }
    } catch {
      // unreadable entry — skip
    }
  }
  return null;
}

async function installGitHubRelease(
  tmp: string,
  version: string,
  backend: LlamaBackend,
  cudartZip?: string,
): Promise<{ ok: boolean; error?: string }> {
  const engineRoot = getEngineRoot();
  // 先把旧引擎整个备份成 prev-<版本>/（只留最近一份）：万一新包起不来，用户
  // 把目录名改回 current 就能回滚。Windows 上引擎正在运行时 rename 会失败，
  // 那时备份为空 —— 不阻断安装（UI 已提示"更新前先停止推理服务器"）。
  await backupCurrentEngine();
  try {
    rmSync(engineRoot, { recursive: true, force: true });
  } catch (e) {
    // Windows：llama-server.exe / 后端 DLL 正被运行中的推理服务器占用时，
    // current/ 删不掉 —— 别甩一句 EBUSY，直接告诉用户怎么办。
    const detail = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "error",
      source: "engine",
      event: "engine.install.locked",
      message: `引擎文件被占用，无法替换 ${engineRoot}：${detail}`,
    });
    return {
      ok: false,
      error: `引擎文件被占用，无法替换（推理服务器正在运行？请先停止推理服务再更新）：${detail}`,
    };
  }
  // 注意：这里不能预创建 engineRoot —— Windows 上把目录 rename 到一个已存在
  // （哪怕为空）的目标会 EPERM，导致一键安装永远在最后一步失败、留下空 current，
  // 运行时报 "llama-server not found on PATH"。保持目标不存在，让 rename 直接创建。

  const staging = path.join(getEnginesDir(), `.staging-${process.pid}`);
  cleanupStaging(staging);
  mkdirSync(staging, { recursive: true });
  try {
    // Windows 上 PATH 里的 `tar` 往往是 Git 自带的 GNU tar，它**读不了 .zip**
    // （llama.cpp 的 Windows 预编译资产就是 .zip），会报 "does not look like a
    // tar archive"。系统自带的 `C:\Windows\System32\tar.exe` 才是 bsdtar
    // （libarchive），zip / gzip 都能解。所以 Windows 显式用 System32 的 bsdtar。
    // 另外 bsdtar 会把绝对路径里的 `C:` 当成远程 URL scheme（"Cannot connect to
    // C: resolve failed"），因此从引擎目录（cwd）里用相对名调 tar，绕开盘符冒号。
    const tarBin =
      process.platform === "win32" && existsSync("C:\\Windows\\System32\\tar.exe")
        ? "C:\\Windows\\System32\\tar.exe"
        : "tar";
    const tar = spawnSync([tarBin, "-xf", path.basename(tmp), "-C", path.basename(staging)], {
      cwd: getEnginesDir(),
      stdout: "pipe",
      stderr: "pipe",
      timeout: 60_000,
    });
    if (tar.exitCode !== 0) throw new Error(tar.stderr.toString().slice(-200));
  } catch (e) {
    cleanupStaging(staging);
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }

  const contentRoot = findContentRoot(staging);
  if (!contentRoot) {
    cleanupStaging(staging);
    return { ok: false, error: "解压后未找到 llama-server" };
  }
  // CUDA 运行时（cudart / cublas）：主包不带、ggml-cuda.dll 却静态依赖它们。
  // 先合并进内容根再做校验 —— verifyEngineContent 对 cuda 构建要求运行时齐全。
  if (cudartZip) {
    try {
      mergeCudartDlls(cudartZip, contentRoot);
    } catch (e) {
      cleanupStaging(staging);
      return {
        ok: false,
        error: `合并 CUDA 运行时失败：${e instanceof Error ? e.message : String(e)}`,
      };
    }
  }
  // 校验内容根确实是期望后端的构建（Windows 看特征 DLL + cuda 的运行时 DLL）——
  // 下错包要在这里就失败，不能等启动时靠一句 ggml_cuda_init failed 去猜。
  const verify = verifyEngineContent(contentRoot, backend);
  if (!verify.ok) {
    cleanupStaging(staging);
    return { ok: false, error: verify.error };
  }

  try {
    renameSync(contentRoot, engineRoot);
  } catch {
    // 兜底：目标被占用 / 跨卷等导致 rename 失败时，退回复制。
    rmSync(engineRoot, { recursive: true, force: true });
    try {
      cpSync(contentRoot, engineRoot, { recursive: true });
    } catch (e2) {
      cleanupStaging(staging);
      return { ok: false, error: e2 instanceof Error ? e2.message : String(e2) };
    }
  }
  cleanupStaging(staging);
  await finalize(engineRoot, version, backend);
  const marker = process.platform === "win32" ? "llama-server.exe" : "llama-server";
  return bundledBinary(marker) ? { ok: true } : { ok: false, error: "安装后未找到 llama-server" };
}

// ---------------------------------------------------------------------------
// 入口
// ---------------------------------------------------------------------------

export type LlamaEngineUpdateInfo = {
  /** 有没有装着**应用内置**引擎（PATH 上的不是我们装的，更新不了，不算）。 */
  installed: boolean;
  /** 已安装版本（VERSION 标记，形如 b12345；读不到为 null）。 */
  currentVersion: string | null;
  /** 官方最新 nightly tag（b12345；获取失败为 null）。 */
  latestVersion: string | null;
  /** 有没有可更新的新 nightly。 */
  updateAvailable: boolean;
  /** 当前引擎的构建后端。 */
  backend: LlamaBackend;
  /** 本次检查是否绕过了缓存（用户在 UI 上手动点的）。 */
  forced: boolean;
  checkedAt: number;
  /** 检查过程出错（GitHub 不可达等）；有错时 updateAvailable 无意义。 */
  error?: string;
};

/** 更新检查结果缓存（TTL 由 detectBuildTagTtlMs 自适应）。 */
let cachedUpdateCheck: LlamaEngineUpdateInfo | null = null;
let inflightUpdateCheck: Promise<LlamaEngineUpdateInfo> | null = null;

/**
 * 检查 llama.cpp 引擎有没有新 nightly 可更新。
 *
 * 与 checkReleaseUpdate 同一套缓存范式：TTL 缓存 + inflight 去重 + 失败不写
 * 缓存（下次重试立刻再试）。force = 用户在 UI 上手动点「检查更新」。
 *
 * 只认应用内置引擎：PATH 上的 llama-server（brew 等）不是我们装的，不存在
 * "更新"一说 —— 那种情况 installed=false，UI 走安装入口。
 */
export async function checkLlamaEngineUpdate(force = false): Promise<LlamaEngineUpdateInfo> {
  const ttlMs = detectBuildTagTtlMs({
    proxyMode: getSetting("PROXY_MODE") ?? "none",
    hasCachedValue: cachedUpdateCheck !== null,
  });
  if (!force && cachedUpdateCheck && Date.now() - cachedUpdateCheck.checkedAt < ttlMs) {
    return cachedUpdateCheck;
  }
  if (inflightUpdateCheck) return inflightUpdateCheck;
  const promise = (async (): Promise<LlamaEngineUpdateInfo> => {
    const bundled = bundledBinary("llama-server");
    const info = await getLlamaEngineInfo();
    const base: LlamaEngineUpdateInfo = {
      installed: !!bundled,
      currentVersion: bundled ? info.version : null,
      latestVersion: null,
      updateAvailable: false,
      backend: info.backend,
      forced: force,
      checkedAt: Date.now(),
    };
    if (!bundled) return base; // 没装内置引擎 → 没有"更新"可言（UI 走安装入口）
    try {
      const latest = await fetchLatestBuildTag(force);
      if (!latest) {
        return { ...base, error: "无法获取 llama.cpp 最新构建编号（GitHub 不可达）" };
      }
      return {
        ...base,
        latestVersion: latest,
        updateAvailable: isNewerBuild(latest, info.version),
      };
    } catch (e) {
      return { ...base, error: e instanceof Error ? e.message : String(e) };
    }
  })()
    .then((result) => {
      // 失败不写缓存：网络恢复后的下一次检查（或 force）能立刻拿到真实结果
      if (!result.error) cachedUpdateCheck = result;
      return result;
    })
    .finally(() => {
      inflightUpdateCheck = null;
    });
  inflightUpdateCheck = promise;
  return promise;
}

/**
 * 一键安装 llama.cpp 引擎（llama-server）：
 * 全平台走官方 GitHub Release 预编译资产（多镜像回退）；
 * 已安装且后端匹配（cuda 还要求运行时齐全）时直接返回成功；后端不匹配
 * （用户切换了 SERVER_ENGINE_BACKEND 或旧安装只有 CPU 构建）时重装对应构建。
 * Windows 的 cuda 构建会一并安装 CUDA 运行时包（cudart / cublas，见
 * CUDART_ASSET_NAME）—— 官方 CUDA 主包不含它们，缺了 CUDA 后端加载不了。
 *
 * options.force = true 跳过"已安装"短路，强制拉取并安装最新 nightly ——
 * 引擎更新入口（安装前会把 current/ 备份成 prev-<版本>，见 installGitHubRelease）。
 */
export async function downloadLlamaEngine(options?: {
  force?: boolean;
  backend?: LlamaBackend;
}): Promise<{
  ok: boolean;
  error?: string;
  version?: string;
  backend?: LlamaBackend;
}> {
  const force = options?.force === true;
  // 显式 backend（运行时自动回退传的 vulkan）优先于设置/探测。
  const backend = options?.backend ?? wantedBackend();
  const installed = await resolveLlamaBinary();
  if (!force && installed && (await installedBackend()) === backend && backendUsable(backend)) {
    return { ok: true, version: (await getLlamaEngineInfo()).version ?? undefined, backend };
  }

  const pattern = releaseAssetName(backend);
  if (!pattern) {
    return {
      ok: false,
      error: `当前平台（${process.platform}/${process.arch}）暂不支持自动安装 llama.cpp，请手动安装 llama-server 并加入 PATH`,
    };
  }

  const tag = await fetchLatestBuildTag(force);
  if (!tag) {
    return {
      ok: false,
      error: "无法获取 llama.cpp 最新构建编号（GitHub 不可达），可改用 brew install llama.cpp",
    };
  }

  const asset = { tag, name: pattern.replace("{V}", tag) };
  mkdirSync(getEnginesDir(), { recursive: true });
  const tmpName = `.engine-${asset.name}`;
  cleanupStaleEngineDownloads(tmpName);
  // cuda 构建还需要运行时包（固定名资产，内容与构建号无关，跨 tag 复用：
  // 引擎目录里已有完整的 .cudart.zip 就不再下载）。
  const cudartZip = cudartZipPath();
  if (needsCudart(backend) && !existsSync(cudartZip)) {
    const r = await downloadCudartAsset(tag);
    if ("error" in r) {
      logEvent({
        level: "error",
        source: "engine",
        event: "engine.download.failed",
        message: `llama.cpp CUDA 运行时包下载失败：${r.error}`,
      });
      return { ok: false, error: r.error };
    }
  }
  let lastError = "";
  for (const url of githubAssetUrls(asset)) {
    const tmp = path.join(getEnginesDir(), tmpName);
    try {
      // 磁盘流式下载 + 断点续传：数据写 <tmp>.part，停滞 / 镜像失败 / 用户重试
      // 都保留断点，镜像之间共享同一份断点，不再每次从 0 重下几百 MB。
      // 完整下载后改名成 tmp（tmp 已存在 = 上次下完了但安装没成功，直接复用）。
      if (!existsSync(tmp)) {
        await fetchEngineAssetToFile({
          id: "llama.cpp",
          label: `llama.cpp ${tag}`,
          url,
          destPath: tmp,
        });
      }
      const r = await installGitHubRelease(
        tmp,
        tag,
        backend,
        needsCudart(backend) ? cudartZip : undefined,
      );
      if (!r.ok) throw new Error(r.error ?? "安装失败");
      // 安装成功：主包 zip 与已合并进引擎的 cudart zip 都不再需要。
      rmSync(tmp, { force: true });
      if (needsCudart(backend)) rmSync(cudartZip, { force: true });
      // 刚装/更新完：作废更新检查缓存，下次检查重新拉最新编号
      cachedUpdateCheck = null;
      logEvent({
        level: "info",
        source: "engine",
        event: "engine.download.installed",
        message: `llama.cpp 引擎已安装：${tag}（${backend} 构建）`,
      });
      return { ok: true, version: tag, backend };
    } catch (e) {
      lastError = e instanceof Error ? e.message : String(e);
      logEvent({
        level: "warn",
        source: "engine",
        event: "engine.download.mirror_failed",
        message: `llama.cpp 下载/安装失败（${new URL(url).host}）：${lastError}`,
      });
      cleanupStaging(path.join(getEnginesDir(), `.staging-${process.pid}`));
    }
  }
  logEvent({
    level: "error",
    source: "engine",
    event: "engine.download.failed",
    message: `llama.cpp 引擎安装失败（${tag}，${backend} 构建）：${lastError}`,
  });
  return { ok: false, error: `llama.cpp 引擎安装失败：${lastError}` };
}

/**
 * 清理引擎目录里的历史下载残留：旧 tag 的 .part 断点与半成品 zip（每个几百
 * MB，换 tag 后无法复用，只会白占磁盘）。当前这次下载的 tmpName 及其 .part
 * 保留 —— 用户反复点更新的重试链路靠它续传。
 */
function cleanupStaleEngineDownloads(keepTmpName: string): void {
  let names: string[] = [];
  try {
    names = readdirSync(getEnginesDir());
  } catch {
    return;
  }
  const keep = new Set([keepTmpName, `${keepTmpName}.part`, path.basename(cudartZipPath()), `${path.basename(cudartZipPath())}.part`]);
  for (const name of names) {
    if (keep.has(name)) continue;
    if (!name.startsWith(".engine-") && !name.startsWith(".cudart")) continue;
    try {
      rmSync(path.join(getEnginesDir(), name), { force: true });
    } catch {
      // 删不掉（被占用等）就留着，不影响本次下载
    }
  }
}

/**
 * 轻量修复：已装的是 cuda 构建但缺 CUDA 运行时（cudart / cublas DLL）时，
 * 只下载运行时包补进引擎目录 —— 不重下几百 MB 的主包。
 * 这是"装了 CUDA 包、GPU 却永远 0%"的存量安装修复入口。
 */
async function ensureCudaRuntime(): Promise<{ ok: boolean; added: boolean; error?: string }> {
  const engineRoot = getEngineRoot();
  if (cudaRuntimeComplete(engineRoot)) return { ok: true, added: false };
  const tag = await fetchLatestBuildTag();
  if (!tag) {
    return {
      ok: false,
      added: true,
      error: "无法获取 llama.cpp 构建编号（GitHub 不可达），补装 CUDA 运行时失败",
    };
  }
  const cudart = await downloadCudartAsset(tag);
  if ("error" in cudart) return { ok: false, added: true, error: cudart.error };
  try {
    // downloadCudartAsset 已把 zip 落在引擎目录（断点续传产物），直接合并；
    // 合并后保留 zip 供后续完整重装复用（cudart 内容与构建号无关）。
    mergeCudartDlls(cudart.path, engineRoot);
  } catch (e) {
    return {
      ok: false,
      added: true,
      error: `补装 CUDA 运行时失败：${e instanceof Error ? e.message : String(e)}`,
    };
  }
  if (!cudaRuntimeComplete(engineRoot)) {
    return {
      ok: false,
      added: true,
      error: "补装后 CUDA 运行时仍不齐全（官方 cudart 包内容异常），GPU 加速不可用",
    };
  }
  return { ok: true, added: true };
}

/**
 * 保证已安装引擎的构建后端与期望一致（SERVER_ENGINE_BACKEND，auto = 按硬件探测）。
 * 一致时零成本返回；不一致（如旧安装是 CPU 构建、本机有 Intel/AMD/NVIDIA GPU）
 * 时重装对应构建 —— 这是"选了 GPU 层数却不生效"老问题的修复入口。
 * Windows 上 cuda 构建一致但缺 CUDA 运行时时，先走轻量补装（只下运行时包）。
 * 切换失败（下载不下来 / 装完发现不是期望构建）时 ok=false，上层必须明确报错，
 * 不允许"拿旧引擎凑合启动"—— 那正是 GPU 永远 0% 的头号代码路径。
 * 由 runtimes/llama.ts 的 start() 在启动 llama-server 前调用。
 */
export async function ensureLlamaBackend(backendOverride?: LlamaBackend): Promise<{
  ok: boolean;
  changed: boolean;
  backend: LlamaBackend;
  /** changed 的原因说明：完整重装（无值）还是仅补装了 CUDA 运行时。 */
  fixed?: "cuda-runtime";
  error?: string;
}> {
  const backend = backendOverride ?? wantedBackend();
  const installed = await resolveLlamaBinary();
  if (installed && (await installedBackend()) === backend) {
    if (needsCudart(backend)) {
      const r = await ensureCudaRuntime();
      if (!r.ok) return { ok: false, changed: true, backend, error: r.error };
      if (r.added) return { ok: true, changed: true, backend, fixed: "cuda-runtime" };
    }
    return { ok: true, changed: false, backend };
  }
  const r = await downloadLlamaEngine({ backend });
  if (!r.ok) return { ok: false, changed: true, backend, error: r.error };
  // 下载"成功"后再按磁盘实物验一次：installGitHubRelease 里校验的是解压内容，
  // 这里是交付前的最后一道关。实物与期望不符必须如实上报失败，让上层明确报错，
  // 而不是带一个"标记说 cuda、实物是 cpu"的引擎去启动。
  const detected = await installedBackend();
  if (detected !== backend) {
    return {
      ok: false,
      changed: true,
      backend,
      error: `引擎安装后校验失败：磁盘上是 ${detected} 构建，期望 ${backend} 构建`,
    };
  }
  return { ok: true, changed: true, backend };
}

/** 删除应用内置的引擎（PATH 上的不受影响）。 */
export function deleteLlamaEngine(): void {
  try {
    rmSync(getEnginesDir(), { recursive: true, force: true });
  } catch {
    // ignore
  }
}
