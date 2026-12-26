/**
 * Windows WebView2 Runtime 自检与自愈。
 *
 * ## 症状
 * Win10 部分版本 / Windows Server / 干净 LTSC 上安装后打开窗口全白：
 * 窗口、标题栏都在，内容区纯白，无任何报错提示。app.log 里每次启动都刷
 * `ERROR: WebView2 runtime is not available. Please install Microsoft Edge
 * WebView2 Runtime`，之后持续 `Cannot evaluate JavaScript on a webview that
 * failed creation`。
 *
 * ## 根因
 * Electrobun 的窗口宿主在 Windows 上用 **Microsoft Edge WebView2 Runtime**
 * 渲染 webview，它是独立于 Edge 浏览器之外安装的系统组件（装了 Edge ≠ 有
 * WebView2）。未预装的机器上 WebView2 环境创建失败，Electrobun 只把 ERROR
 * 写进 app.log，窗口照常创建 —— 于是「能打开、全白、不知道为什么」。
 *
 * ## 对策（两条腿）
 * 1. **安装期（首选）**：NSIS 安装器检测注册表，缺失时执行随包的官方
 *    Evergreen Bootstrapper 静默安装（构建期由 build-installer.mjs 下载嵌入）。
 * 2. **启动期（兜底）**：本模块在建第一个窗口之前检测；缺失时弹**原生**
 *    MessageBox（此时 webview 已不可用，只能用 Win32 对话框），引导用户
 *    一键自动安装（随包 bootstrapper / 断网时现场下载）或打开官方下载页。
 *    用户拒绝或安装失败则明确退出 —— 绝不让「全白窗口」默默出现在桌面上。
 *
 * ## 检测依据（微软官方口径）
 * 注册表三处任一命中即已安装（`pv` 非空且不为占位 `0.0.0.0`）：
 *   HKLM\SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}
 *   HKLM\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{…}（32 位视图）
 *   HKCU\SOFTWARE\Microsoft\EdgeUpdate\Clients\{…}（per-user 安装）
 * 并兜底扫文件系统（Program Files (x86)/Program Files 下的 EdgeWebView\Application）。
 *
 * ## 为什么用 FFI 而不是子进程
 * 与 webview-gpu-fix.ts 同理：advapi32!RegGetValueW / user32!MessageBoxW /
 * shell32!ShellExecuteW 都是进程内系统调用，无子进程开销，也不会受 PATH /
 * PowerShell 可用性影响。运行时所有失败路径都降级（绝不把启动带崩到弹框本身）。
 */
import { dlopen, FFIType, ptr } from "bun:ffi";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { tmpdir } from "node:os";
import { logEvent } from "./app-log";
import { spawnSync } from "./proc";

/** WebView2 Runtime 在 EdgeUpdate 注册表下的固定产品 GUID。 */
const CLIENT_KEY = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
/** 官方 Evergreen Bootstrapper 固定下载链接（重定向到最新版；1.7MB 量级）。
 *  注意别换成 2124701 —— 那是 280MB 的 Evergreen 独立离线安装包。已实测两者体积。 */
export const BOOTSTRAP_URL = "https://go.microsoft.com/fwlink/?linkid=2124703";
/** 官方下载页（引导用户手动安装时打开）。 */
export const DOWNLOAD_PAGE_URL = "https://developer.microsoft.com/microsoft-edge/webview2/";

const HKLM = 0x80000002;
const HKCU = 0x80000001;

const wide = (s: string) => Buffer.from(`${s}\0`, "utf16le");

// ---------- FFI（全部惰性加载，任何失败都降级，不阻塞启动） ----------

type Advapi32 = ReturnType<typeof dlopenAdvapi32>;
type User32 = ReturnType<typeof dlopenUser32>;
type Shell32 = ReturnType<typeof dlopenShell32>;

function dlopenAdvapi32() {
  return dlopen("advapi32.dll", {
    RegGetValueW: {
      args: [
        FFIType.u32, // hkey
        FFIType.ptr, // lpSubKey
        FFIType.ptr, // lpValue
        FFIType.u32, // dwFlags (RRF_RT_REG_SZ = 2)
        FFIType.ptr, // pdwType（可空，这里给缓冲）
        FFIType.ptr, // pvData
        FFIType.ptr, // pcbData
      ],
      returns: FFIType.u32, // ERROR_SUCCESS = 0
    },
  });
}

function dlopenUser32() {
  return dlopen("user32.dll", {
    MessageBoxW: {
      args: [
        FFIType.ptr, // hWnd（0 = 桌面）
        FFIType.ptr, // lpText
        FFIType.ptr, // lpCaption
        FFIType.u32, // uType
      ],
      returns: FFIType.i32, // IDYES=6 / IDNO=7
    },
  });
}

function dlopenShell32() {
  return dlopen("shell32.dll", {
    ShellExecuteW: {
      args: [
        FFIType.ptr, // hwnd
        FFIType.ptr, // lpVerb ("open")
        FFIType.ptr, // lpFile / URL
        FFIType.ptr, // lpParameters
        FFIType.ptr, // lpDirectory
        FFIType.i32, // nShowCmd (SW_SHOWNORMAL = 1)
      ],
      returns: FFIType.ptr, // HINSTANCE（>32 成功；现代语义只判非零）
    },
  });
}

let advapi32: Advapi32 | null = null;
let user32: User32 | null = null;
let shell32: Shell32 | null = null;

function openAdvapi32(): Advapi32 | null {
  if (advapi32) return advapi32;
  try {
    advapi32 = dlopenAdvapi32();
    return advapi32;
  } catch {
    return null;
  }
}

function openUser32(): User32 | null {
  if (user32) return user32;
  try {
    user32 = dlopenUser32();
    return user32;
  } catch {
    return null;
  }
}

function openShell32(): Shell32 | null {
  if (shell32) return shell32;
  try {
    shell32 = dlopenShell32();
    return shell32;
  } catch {
    return null;
  }
}

// ---------- 检测 ----------

/**
 * `pv` 注册表值判断：非空且不是微软的占位值 `0.0.0.0` 才算已安装。
 * （微软口径：尚未就绪的安装项会留下 `0.0.0.0` 占位。）
 */
export function pvLooksInstalled(pv: string | null | undefined): boolean {
  if (!pv) return false;
  const v = pv.trim();
  return v.length > 0 && v !== "0.0.0.0";
}

/** 读一次 REG_SZ（返回 null = 键不存在 / FFI 不可用 / 任何异常）。 */
function regGetString(root: number, subkey: string, value: string): string | null {
  const api = openAdvapi32();
  if (!api) return null;
  try {
    // Buffer 必须先落局部变量再取指针（GC 保活），同 webview-gpu-fix.ts 的教训。
    const sk = wide(subkey);
    const v = wide(value);
    const type = Buffer.alloc(4);
    const buf = Buffer.alloc(2048);
    const size = Buffer.alloc(4);
    size.writeUInt32LE(buf.length);
    const rc = api.symbols.RegGetValueW(
      root, ptr(sk), ptr(v), 0x2, ptr(type), ptr(buf), ptr(size),
    );
    if (rc !== 0) return null;
    const len = size.readUInt32LE();
    if (len < 2) return "";
    return buf.toString("utf16le", 0, len - 2);
  } catch {
    return null;
  }
}

/** 三处注册表任一命中即已安装。 */
export function findWebView2RegistryPv(): string | null {
  const key = `SOFTWARE\\Microsoft\\EdgeUpdate\\Clients\\${CLIENT_KEY}`;
  for (const [root, sub] of [
    [HKLM, key],
    [HKLM, `SOFTWARE\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\${CLIENT_KEY}`],
    [HKCU, key],
  ] as const) {
    const pv = regGetString(root, sub, "pv");
    if (pvLooksInstalled(pv)) return pv;
  }
  return null;
}

/** 文件系统兜底：EdgeWebView\Application\<ver>\msedgewebview2.exe 任一存在即已安装。 */
export function findWebView2Directory(): string | null {
  for (const base of [
    "C:\\Program Files (x86)\\Microsoft\\EdgeWebView\\Application",
    "C:\\Program Files\\Microsoft\\EdgeWebView\\Application",
  ]) {
    try {
      if (!existsSync(base)) continue;
      for (const entry of readdirSync(base)) {
        const exe = join(base, entry, "msedgewebview2.exe");
        if (existsSync(exe)) return exe;
      }
    } catch {
      // 目录读不到换下一个
    }
  }
  return null;
}

/** WebView2 Runtime 是否可用（注册表 + 文件系统双重证据）。 */
export function isWebView2RuntimeAvailable(): boolean {
  if (findWebView2RegistryPv()) return true;
  if (findWebView2Directory()) return true;
  return false;
}

// ---------- 安装引导 ----------

/** 随包 bootstrapper：安装器把官方引导程序放在 Resources\ 下（bin\ 的上一级）。 */
export function findBundledBootstrapper(): string | null {
  try {
    const candidates = [
      join(dirname(process.execPath), "..", "Resources", "MicrosoftEdgeWebview2Setup.exe"),
      join(dirname(process.execPath), "Resources", "MicrosoftEdgeWebview2Setup.exe"),
    ];
    for (const p of candidates) if (existsSync(p)) return p;
  } catch {
    // execPath 异常等极端情况
  }
  return null;
}

/**
 * 现场下载官方 bootstrapper 到临时目录（同步，用 Win10 1803+ 自带的 curl.exe，
 * 保证整条启动链无 await —— 弹框与安装期间绝不能让启动继续去建白窗口）。
 * 校验 PE 头（MZ）+ 最小体积，防止把错误页存成 exe。
 */
function downloadBootstrapperSync(dest: string): void {
  const proc = spawnSync({
    cmd: ["curl.exe", "-L", "--fail", "--max-time", "300", "-o", dest, BOOTSTRAP_URL],
    stdout: "pipe",
    stderr: "pipe",
    timeout: 330_000,
  });
  if (proc.exitCode !== 0) {
    throw new Error(`curl 退出码 ${proc.exitCode}（网络不可达或被代理拦截）`);
  }
  const buf = readFileSync(dest);
  if (buf.length < 512 * 1024) throw new Error(`体积异常：${buf.length} bytes`);
  if (buf[0] !== 0x4d || buf[1] !== 0x5a) throw new Error("不是 PE 可执行文件（缺 MZ 头）");
}

export type WebView2InstallResult = {
  ok: boolean;
  via: "bundled" | "downloaded" | "none";
  error?: string;
};

/**
 * 执行 WebView2 Runtime 静默安装（同步等待完成，含用户在 UAC 上的停留时间）。
 * bootstrapper manifest 为 asInvoker：非管理员启动时它内部自己弹 UAC；
 * `/silent` 只静默安装界面，不静默权限确认。
 */
export function installWebView2Runtime(): WebView2InstallResult {
  const bundled = findBundledBootstrapper();
  let exePath = bundled;
  let via: WebView2InstallResult["via"] = "bundled";

  if (!exePath) {
    try {
      exePath = join(tmpdir(), "yanzhiti-webview2-bootstrapper.exe");
      downloadBootstrapperSync(exePath);
      via = "downloaded";
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      logEvent({
        level: "error",
        source: "app",
        event: "webview2.bootstrapper_download_failed",
        message: `WebView2 bootstrapper 下载失败：${msg}`,
      });
      return { ok: false, via: "none", error: `下载失败：${msg}` };
    }
  }

  try {
    logEvent({
      level: "info",
      source: "app",
      event: "webview2.install_started",
      message: `开始静默安装 WebView2 Runtime（${via}）：${exePath}`,
    });
    const proc = spawnSync({
      cmd: [exePath, "/silent", "/install"],
      stdout: "pipe",
      stderr: "pipe",
      timeout: 600_000,
    });
    const ok = isWebView2RuntimeAvailable();
    logEvent({
      level: ok ? "info" : "error",
      source: "app",
      event: ok ? "webview2.install_ok" : "webview2.install_failed",
      message: ok
        ? "WebView2 Runtime 安装成功"
        : `WebView2 安装后复检未通过（退出码 ${proc.exitCode}）。用户可能拒绝了 UAC，或网络不可用。`,
      detail: { exitCode: proc.exitCode, via },
    });
    return ok ? { ok: true, via } : { ok: false, via, error: `退出码 ${proc.exitCode}` };
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "error",

      source: "app",
      event: "webview2.install_failed",
      message: `WebView2 安装执行失败：${msg}`,
      detail: { via },
    });
    return { ok: false, via, error: msg };
  }
}

// ---------- 原生 UI（此时 webview 不可用，只能 Win32 对话框） ----------

const MB_YESNO = 0x4;
const MB_ICONWARNING = 0x30;
const MB_TOPMOST = 0x40000;
const MB_SETFOREGROUND = 0x10000;
const IDYES = 6;

function nativeMessageBox(text: string, caption: string): number {
  const api = openUser32();
  if (!api) return 0;
  try {
    const t = wide(text);
    const c = wide(caption);
    return api.symbols.MessageBoxW(
      ptr(Buffer.alloc(8)), ptr(t), ptr(c), MB_YESNO | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND,
    );
  } catch {
    return 0;
  }
}

/** 打开官方下载页（ShellExecute "open"；失败只记日志）。 */
export function openDownloadPage(): void {
  const api = openShell32();
  const url = wide(DOWNLOAD_PAGE_URL);
  const verb = wide("open");
  try {
    if (api) api.symbols.ShellExecuteW(ptr(Buffer.alloc(8)), ptr(verb), ptr(url), null, null, 1);
  } catch {
    // 打不开浏览器就只能在弹框文本里让用户自己复制链接
  }
}

// ---------- 启动兜底入口 ----------

const DIALOG_TEXT = [
  "YANZHITI DESK 检测到这台电脑缺少 Microsoft Edge WebView2 运行时，",
  "缺少它窗口只能显示空白页面（这是启动无内容的直接原因）。",
  "",
  "点「是」：立即自动安装（需联网，约 1-2 分钟，请在弹出的权限确认中选择「是」）；",
  "点「否」：打开微软官方下载页，手动安装完成后重新打开本应用。",
].join("\n");

/**
 * 启动兜底：WebView2 缺失时弹原生对话框引导安装/下载；无法满足时明确退出。
 * **同步阻塞**（必须如此）：在第一个 `new BrowserWindow()` 之前（index.ts 模块体
 * 最前面）调用，检测/弹框/安装全程不放出事件循环 —— 否则启动会继续跑下去把
 * 全白窗口建出来，兜底就失去意义。装好即直接返回放行，零开销。
 */
export function ensureWebView2RuntimeOrExit(): void {
  if (process.platform !== "win32") return;
  if (isWebView2RuntimeAvailable()) return;

  logEvent({
    level: "error",
    source: "app",
    event: "webview2.runtime_missing",
    message: "WebView2 Runtime 缺失：弹原生对话框引导安装（否则窗口全白无提示）",
    detail: {
      bundledBootstrapper: findBundledBootstrapper() ?? "(无随包引导程序)",
    },
  });

  const choice = nativeMessageBox(DIALOG_TEXT, "YANZHITI DESK — 缺少 WebView2 运行时");
  if (choice === IDYES) {
    const result = installWebView2Runtime();
    if (result.ok) return; // 装好了，继续正常启动
  }

  // 安装失败 / 用户选否：打开下载页 + 明确退出（绝不让全白窗口留在桌面）
  openDownloadPage();
  const refused = choice !== IDYES;
  if (!refused) {
    nativeMessageBox(
      "自动安装没有成功（可能拒绝了权限确认或网络不可用）。\n" +
        "已为你打开微软官方下载页：下载「Evergreen Bootstrapper / 独立安装程序」安装后，重新打开 YANZHITI DESK 即可。",
      "YANZHITI DESK — WebView2 安装未完成",
    );
  }
  process.exit(1);
}