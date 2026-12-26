/**
 * Windows 白屏自愈：让 WebView2 的 GPU 走进程内实现。
 *
 * ## 症状
 * 窗口能打开、标题栏与菜单都在，**内容区却是一整片纯白**；进程活着、后端也正常
 * （`http://127.0.0.1:10000/health` 能返回）。渲染层拿不到任何报错 —— 前端其实已经
 * 跑完了（React 已挂载、DOM 已生成、RPC 通道也建好了），只是画面永远画不出来。
 * 用 `PrintWindow(hwnd, hdc, PW_RENDERFULLCONTENT)` 截图就能看到：有窗口、有菜单、空白内容区。
 *
 * ## 根因
 * WebView2（Windows 上的原生渲染器）的 **GPU 子进程反复崩溃**，Chromium 判定 GPU
 * 不可用后就不再产出合成帧：DOM 在，合成帧不在 —— 于是「有页面、没画面」。
 * 这是宿主环境的 GPU / 驱动问题，**不是前端缺陷**：换更干净的载荷、重装应用都不会变好。
 *
 * 旁证（README「常见问题 / 排障」）：`%LOCALAPPDATA%\<identifier>\<channel>\WebView2\
 * Partitions\default\EBWebView\chrome_debug.log` 里会有
 * `GPU process exited unexpectedly` / `GPU process isn't usable. Goodbye.`。
 *
 * ## 修法
 * 加上 `--disable-gpu`：直接关掉 WebView2 的 GPU 合成，走软件渲染。
 * 早期版本用 `--in-process-gpu`（不单开 GPU 子进程），多数机器够用；但实测本机
 * （RTX 5070 Ti + 特定 WebView2 版本）连进程内 GPU 也崩溃，仍然纯白 —— 只有
 * `--disable-gpu` 稳定消除白屏。故默认升级为 `--disable-gpu`。
 * 代价是 WebView2 界面走软件合成（本应用是纯文本/控件 UI，肉眼无差别），
 * 换来的是「安装即用、零白屏、用户无需设任何环境变量」。
 *
 * 与其它 WebView2 参数共存是安全的：`--disable-gpu` 优先于 `--in-process-gpu`，
 * 旧环境里若残留后者不影响结果。
 *
 * ## 为什么必须用 Win32 API 写，而不是 `process.env.X = ...`
 * WebView2 的加载器在**创建 WebView2 环境时**调 `GetEnvironmentVariableW` 读
 * `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS`，读的是**进程环境块**。
 * 而 Bun 的 `process.env` 是它自己维护的一份 JS 侧映射：赋值**不会**落到进程环境块
 * （实测：`process.env.X="v"` 之后同进程 `GetEnvironmentVariableW` 仍读不到，
 *  子进程也看不到）。所以这里直接 `kernel32!SetEnvironmentVariableW` 写真实环境块。
 *
 * 时机：WebView2 是在**主进程内**创建的（Electrobun 的 `libNativeWrapper.dll` 就加载在
 * 跑 `bun/index.js` 的那个进程里，`new BrowserWindow()` 时才建环境），而本模块被
 * `./index` 作为**第一个** import 引入 —— 早于 `electrobun/bun`，更早于任何建窗。
 *
 * 另外，Electrobun 的 `chromiumFlags` 配置项只对 CEF 渲染器生效，Windows 上的**原生**
 * WebView2 走不到它（`dist-win-x64/libNativeWrapper.dll` 里没有 `AdditionalBrowserArguments`
 * 相关字符串，`electrobun/dist/api/bun/` 也没暴露任何 webview2 参数口子），
 * 所以只能走环境变量这条路。
 *
 * ## 回退开关（高级用户/开发者，正常用户无需理会）
 * 显卡驱动或 WebView2 更新之后，想回到默认渲染路径：
 *   YANZHITI_WEBVIEW2_GPU=default bun run dev
 * 正常用户**不需要设置任何环境变量** —— 修复已内置在代码里，安装后启动即自动生效。
 * 本模块从不写用户级 `setx`，避免污染机器上其它 WebView2 应用。
 */
import { dlopen, FFIType, ptr } from "bun:ffi";
import { readFileSync, rmSync, writeFileSync } from "fs";
import { join } from "path";
import { getDataDir } from "./paths";

const ENV_NAME = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS";
/** 实测唯一能在本机消除 WebView2 白屏的参数（见顶部「修法」）。 */
const FLAG = "--disable-gpu";

type Kernel32 = ReturnType<typeof dlopenKernel32>;

function dlopenKernel32() {
  return dlopen("kernel32.dll", {
    SetEnvironmentVariableW: { args: [FFIType.ptr, FFIType.ptr], returns: FFIType.bool },
    GetEnvironmentVariableW: {
      args: [FFIType.ptr, FFIType.ptr, FFIType.u32],
      returns: FFIType.u32,
    },
  });
}

let kernel32: Kernel32 | null = null;

function openKernel32(): Kernel32 {
  if (!kernel32) kernel32 = dlopenKernel32();
  return kernel32;
}

const wide = (s: string) => Buffer.from(`${s}\0`, "utf16le");

/**
 * bun:ffi 的 `ptr()` **不会**保活传入的 Buffer：如果把 `wide(...)` 直接内联进 ptr()，
 * 这个临时 Buffer 在下一行分配时就会被 GC 回收，指针随之悬垂。悬垂之后
 * `SetEnvironmentVariableW` 依然返回 TRUE，但写进去的是一个垃圾名字的变量，
 * 真实变量纹丝不动（2.0.6 的运行时 GC 时机更容易触发，表现为「端口已记录、
 * 面板浏览器进程却还在旧端口」）。所以 Buffer 必须先落到局部变量再取指针。
 */
function getName(name: string): string {
  const api = openKernel32();
  const nameBuf = wide(name);
  const buf = Buffer.alloc(4096);
  const len = api.symbols.GetEnvironmentVariableW(ptr(nameBuf), ptr(buf), 2048);
  return len > 0 ? buf.toString("utf16le", 0, len * 2) : "";
}

function setName(name: string, value: string): boolean {
  const nameBuf = wide(name);
  const valueBuf = wide(value);
  return openKernel32().symbols.SetEnvironmentVariableW(ptr(nameBuf), ptr(valueBuf)) === true;
}

/** 读取真实进程环境块里的 WebView2 附加参数（不是 Bun 侧 process.env）。 */
export function getAdditionalBrowserArguments(): string {
  return getName(ENV_NAME);
}

/** 覆盖真实进程环境块里的 WebView2 附加参数（供面板浏览器临时追加调试端口）。 */
export function setAdditionalBrowserArguments(value: string): boolean {
  return setName(ENV_NAME, value);
}

/**
 * 纯函数：确保 GPU 修复参数在 args 里。抽出为纯函数便于单测，不碰 FFI。
 * 保留用户已有的其它参数（例如 --remote-debugging-port），只追加缺失的 FLAG。
 */
export function ensureGpuFixArg(args: string): string {
  if (args.includes(FLAG)) return args;
  return args ? `${args} ${FLAG}` : FLAG;
}

function installGpuFix(): void {
  // 读真实进程环境块里的现有值，保留并追加。
  setAdditionalBrowserArguments(ensureGpuFixArg(getAdditionalBrowserArguments()));
}

/**
 * 上回「首帧始终没来」的标记：文件存在即说明上一次带着 `--in-process-gpu` 启动后
 * 界面一直没画出第一帧（窗口是白的）。下一次启动就不再走这条路。
 *
 * 为什么需要它：白屏发生时进程活着、RPC 通、React 也挂载了，只是合成帧永远不来 ——
 * 用户除了「重开一次」没有别的动作可做，而重开还是同一个坏参数，会一直白下去。
 * 这个标记把「这次坏了」的记忆带到下次启动，等于一次自愈。
 *
 * 触发与清除分别在 window.ts 的 startFirstPaintWatchdog / confirmUiFirstPaint：
 * 真有首帧就删标记（驱动或 WebView2 更新后自动走回快的那条路），8 秒还没有才记。
 */
const FALLBACK_MARKER = "webview-gpu-fallback.json";

/**
 * 纯函数（便于单测）：这台机器这次启动该不该加 `--in-process-gpu`。
 * - `default`：用户明确要求走默认渲染路径，永远不加；
 * - `in-process`：用户明确要求，尊重它（哪怕有白屏标记，便于复现/排查）；
 * - 未设置：有「上回首帧没来」的标记就跳过；但标记超过 7 天就再试一次 ——
 *   驱动或 WebView2 更新后没人会回来手动删这个文件，不重试等于永久降级。
 */
const RETRY_FALLBACK_AFTER_MS = 7 * 24 * 60 * 60 * 1000;

export function shouldUseInProcessGpu(
  explicit: string | undefined,
  fallback: { at?: number } | null,
  now = Date.now(),
): boolean {
  if (explicit === "default") return false;
  if (explicit === "in-process") return true;
  if (!fallback) return true;
  return typeof fallback.at === "number" && now - fallback.at > RETRY_FALLBACK_AFTER_MS;
}

function fallbackMarkerPath(): string {
  return join(getDataDir(), FALLBACK_MARKER);
}

/** 本次启动是否带着 `--in-process-gpu`（首帧看门狗据此决定要不要判定）。 */
export const IN_PROCESS_GPU_REQUESTED = shouldUseInProcessGpu(
  process.env.YANZHITI_WEBVIEW2_GPU,
  readGpuFallbackRecord(),
);

/** 本次启动实际生效的渲染路径说明（写进日志：白屏排查时一眼看清「为什么走了这条」）。 */
export function describeGpuMode(): {
  inProcess: boolean;
  reason: "explicit-in-process" | "explicit-default" | "fallback" | "default";
} {
  const explicit = process.env.YANZHITI_WEBVIEW2_GPU;
  if (explicit === "default") return { inProcess: false, reason: "explicit-default" };
  if (explicit === "in-process") return { inProcess: true, reason: "explicit-in-process" };
  return IN_PROCESS_GPU_REQUESTED
    ? { inProcess: true, reason: "default" }
    : { inProcess: false, reason: "fallback" };
}

/** 上次白屏留下的记录（诊断用；没有则为 null）。 */
export function readGpuFallbackRecord(): { reason?: string; at?: number } | null {
  try {
    const raw = readFileSync(fallbackMarkerPath(), "utf8");
    const parsed = JSON.parse(raw) as { reason?: unknown; at?: unknown };
    return {
      reason: typeof parsed.reason === "string" ? parsed.reason : undefined,
      at: typeof parsed.at === "number" ? parsed.at : undefined,
    };
  } catch {
    return null;
  }
}

/** 记下「带着 in-process-gpu 却始终没有首帧」，下次启动自动放弃这个参数。 */
export function recordGpuFallback(reason: string): void {
  try {
    writeFileSync(
      fallbackMarkerPath(),
      JSON.stringify({ reason, at: Date.now(), webview2Args: getAdditionalBrowserArguments() }),
      "utf8",
    );
  } catch {
    // 写不进去最多是下次继续白屏，不能把启动带崩
  }
}

/** 首帧正常到达：清掉白屏标记，下次仍走快路径。 */
export function clearGpuFallback(): void {
  try {
    rmSync(fallbackMarkerPath(), { force: true });
  } catch {
    // 同上：清不掉只是多走一次默认渲染路径
  }
}

if (process.platform === "win32" && IN_PROCESS_GPU_REQUESTED) {
  try {
    installGpuFix();
  } catch {
    // 环境变量写不进去最多是继续白屏，不该把启动带崩（非 Windows / FFI 不可用时也走这里）。
  }
}
