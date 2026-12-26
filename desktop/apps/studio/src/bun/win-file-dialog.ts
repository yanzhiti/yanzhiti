// AI生成
/**
 * Windows 文件选择对话框（`GetOpenFileNameW`）—— 只负责**选文件**。
 *
 * 为什么不复用 ElectroBun 的 `Utils.openFileDialog`：它底层的
 * `nativeWrapper.cpp`（1.16.0）在构造 `COMDLG_FILTERSPEC` 时是这样写的：
 *
 *     for (const auto& ext : extensions) {
 *         filterPatterns.push_back(pattern);
 *         spec.pszSpec = filterPatterns.back().c_str();   // ← 循环内取 c_str()
 *         filterSpecs.push_back(spec);
 *     }
 *
 * 没有 `reserve()`，而且指针是在**每次 push_back 之前**取的。`*.txt` 只有 5 个
 * 字符，落在 MSVC `std::wstring` 的 SSO 缓冲里（≤7 字符存在对象自身内部），
 * 下一次 `push_back` 触发 vector 扩容就把旧元素搬走 —— `pszSpec` 从此指向失效
 * 内存，对话框里显示成乱码（实测 `txt files (h.tx圑彛)`）。而名字 `txt files`
 * 有 9 个字符走堆分配，堆块随移动一并易主、指针仍有效，所以**只有括号里的
 * 通配符烂掉**，名字完好 —— 与截图完全吻合。
 *
 * 上游 1.16.0 与 1.18.1（1.x 最新版）都还带着这个 bug，只有 2.0.2 修了
 * （`reserve()` + 拆成两个循环 + UTF-8 转换）；但 1.x → 2.0.2 是跨大版本
 * （Zig core、Windows WebView2 改造、一轮兼容性 backlog），不值得为一个文件
 * 对话框去动整条构建链。于是这里自己拼等价物：`GetOpenFileNameW` 的
 * `lpstrFilter` 就是 `名字\0通配\0名字\0通配\0\0` 这样的宽字符串，完全由我们
 * 控制，还能按类型分组显示（Text / Images / Documents / All files）。
 *
 * **选目录不走这里**：那需要 `IFileOpenDialog` 的 `FOS_PICKFOLDERS`，仍由
 * ElectroBun 负责 —— 而选目录时不带过滤器（见 rpc/index.ts 里对
 * `allowedFileTypes` 的省略），本来就不会触发上面那个 bug。
 */
import { dlopen, ptr } from "bun:ffi";
import { logEvent } from "./app-log";

// 两个 DLL 都**惰性**加载：本模块会被跨平台的 rpc/index.ts 静态 import，
// 顶层 dlopen 在 macOS/Linux 上会直接抛错，把整个 RPC 模块拖垮。
// 真正的调用只发生在 `process.platform === "win32"` 分支里，届时才首次加载。
//
// 这里显式声明符号签名，而不是用索引访问 dlopen 推导出来的表 —— 后者在
// `noUncheckedIndexedAccess` 下每个符号都是 `T | undefined`，调用处得挨个加
// 非空断言。参数类型放宽到 `unknown`：FFI 是外部边界，实参正确性由上面的
// 结构体布局与 Windows 文档保证，这里假装推导出精确类型只会是假精度。
type Comdlg = {
  symbols: {
    /** 非 0 = 用户确认；0 = 取消或出错，具体看 `CommDlgExtendedError()`。 */
    GetOpenFileNameW: (struct: unknown) => number;
    CommDlgExtendedError: () => number;
  };
};
type User32 = {
  symbols: {
    /**
     * 本进程的活动窗口；0 = 当前线程没有活动窗口。
     * 实测 bun:ffi 的 `ptr` 在句柄为 0 时返回的是 **null** 而不是 0，
     * 所以这里如实标成 `number | null`，调用处一律 `|| 0` 收口。
     */
    GetActiveWindow: () => number | null;
    /** 前台窗口（可能属于别的进程）；拿不到活动窗口时的兜底 owner。 */
    GetForegroundWindow: () => number | null;
  };
};

let comdlg: Comdlg | null = null;
let user32: User32 | null = null;

function comdlg32(): Comdlg {
  if (!comdlg) {
    comdlg = dlopen("comdlg32.dll", {
      GetOpenFileNameW: { args: ["ptr"], returns: "i32" },
      CommDlgExtendedError: { args: [], returns: "u32" },
    }) as unknown as Comdlg;
  }
  return comdlg;
}

function user32Dll(): User32 {
  if (!user32) {
    user32 = dlopen("user32.dll", {
      GetActiveWindow: { args: [], returns: "ptr" },
      GetForegroundWindow: { args: [], returns: "ptr" },
    }) as unknown as User32;
  }
  return user32;
}

/**
 * 对话框的 owner 窗口 —— 决定标题栏图标从谁那儿继承。
 *
 * 主窗口是自绘标题栏（HTML 画的），它的**窗口类图标**还是构建时 exe 里那份
 * `icon.ico`；把这个窗口挂成 owner，弹窗标题栏就和主窗口一致，而不是 Windows
 * 给无主对话框配的白纸图标。
 *
 * 先 `GetActiveWindow()`（一定是本进程的窗口），为 0 时退回
 * `GetForegroundWindow()` —— 触发导入时用户刚点过应用，前台通常就是主窗口；
 * 极端情况下它是别的进程，那也只是图标继承错了，模态与 Z 序仍是对的，比没有
 * owner（`Show(nullptr)`，即 electrobun 原来的做法）强。
 */
function ownerWindow(): number {
  const u = user32Dll();
  // 不能写成 `BigInt(...)` 直接吃返回值：ffi 的 ptr 在 0 句柄时给的是 null，
  // `BigInt(null)` 会抛 TypeError —— 那正好是「没有活动窗口」最可能出现的场合。
  return u.symbols.GetActiveWindow() || u.symbols.GetForegroundWindow() || 0;
}

// OPENFILENAME.Flags
const OFN_HIDEREADONLY = 0x00000004;
const OFN_NOCHANGEDIR = 0x00000008;
const OFN_ALLOWMULTISELECT = 0x00000200;
const OFN_PATHMUSTEXIST = 0x00000800;
const OFN_FILEMUSTEXIST = 0x00001000;
const OFN_EXPLORER = 0x00080000;
const OFN_NODEREFERENCELINKS = 0x00100000;
const OFN_DONTADDTORECENT = 0x02000000;

/** `CommDlgExtendedError()` 的常见错误码，转成人能看懂的话。 */
const EXT_ERRORS: Record<number, string> = {
  0x3001: "对话框内存不足",
  0x3002: "缓冲区太小，选中的路径放不下",
  0x3003: "缓冲区太小（FNERR_BUFFERTOOSMALL）",
  0x3004: "初始化失败（FNERR_INVALIDFILENAME）",
  0x3005: "已经打开过一个文件对话框",
  0x8000: "对话框参数无效（CDERR_INVALIDPARAMS）",
  0x8001: "注册表不可用（CDERR_NOHINSTANCE）",
  0x8003: "lStructSize 不被接受（CDERR_STRUCTSIZE）",
  0x8006: "对话框模板加载失败（CDERR_NOTEMPLATE）",
};

/**
 * 扩展名分组：给类型下拉做「一档一类」的显示。同一个扩展名只归第一组
 * （`webm` 既在音频也在视频，归音频后就不再重复出现）。
 */
const EXT_GROUPS: { label: string; exts: string[] }[] = [
  {
    label: "Text files",
    exts: [
      "txt",
      "md",
      "markdown",
      "json",
      "csv",
      "tsv",
      "log",
      "xml",
      "yml",
      "yaml",
      "html",
      "htm",
      "js",
      "jsx",
      "ts",
      "tsx",
      "py",
      "sh",
      "sql",
      "ini",
      "cfg",
      "conf",
      "toml",
      "srt",
      "vtt",
    ],
  },
  {
    label: "Images",
    exts: [
      "png",
      "jpg",
      "jpeg",
      "webp",
      "gif",
      "bmp",
      "tiff",
      "tif",
      "heic",
      "heif",
      "svg",
      "ico",
      "avif",
    ],
  },
  {
    label: "Audio",
    exts: ["mp3", "wav", "m4a", "aac", "flac", "ogg", "opus", "webm", "wma"],
  },
  { label: "Video", exts: ["mp4", "mov", "avi", "mkv", "m4v", "wmv"] },
  {
    label: "Documents",
    exts: ["pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "epub"],
  },
];

type FilterGroup = { label: string; pattern: string };

/**
 * 把调用方传的 `allowedFileTypes`（逗号分隔）变成若干组下拉项。
 *
 * 每组的 `pattern` 用**分号**合并同类通配符（`*.txt;*.md`），这是
 * `COMDLG_FILTERSPEC.pszSpec` 的标准写法；组与组之间才是下拉框里的独立条目。
 * 末尾永远补一档「所有文件」，避免用户拿不到想要的类型时无路可走。
 */
function buildGroups(allowedFileTypes?: string): FilterGroup[] {
  const exts = (allowedFileTypes ?? "")
    .split(",")
    .map((s) => s.trim().toLowerCase().replace(/^\./, ""))
    .filter((s) => s.length > 0 && /^[a-z0-9]+$/.test(s));
  if (exts.length === 0) return [];

  const groups: FilterGroup[] = [];
  const used = new Set<string>();
  // 第一档固定是「所有支持的文件」：nFilterIndex 默认选第 1 组，用户打开对话框
  // 看到的就是自己要的类型，而不是被某一类筛掉一大半。分组档只是补充。
  groups.push({ label: "所有支持的文件", pattern: exts.map((e) => `*.${e}`).join(";") });
  for (const group of EXT_GROUPS) {
    const hit = exts.filter((e) => group.exts.includes(e) && !used.has(e));
    if (hit.length === 0) continue;
    for (const e of hit) used.add(e);
    groups.push({ label: group.label, pattern: hit.map((e) => `*.${e}`).join(";") });
  }
  const rest = exts.filter((e) => !used.has(e));
  if (rest.length > 0) {
    groups.push({ label: "Files", pattern: rest.map((e) => `*.${e}`).join(";") });
  }
  // 单独一档「所有文件」——用户手头的文件万一不带扩展名也不至于被挡在门外。
  groups.push({ label: "All files", pattern: "*.*" });
  return groups;
}

/** JS 字符串 → NUL 结尾的 UTF-16 缓冲。`charCodeAt` 逐码元读，代理对天然成对。 */
function wide(s: string): ArrayBuffer {
  const buf = new ArrayBuffer((s.length + 1) * 2);
  const dv = new DataView(buf);
  for (let i = 0; i < s.length; i++) dv.setUint16(i * 2, s.charCodeAt(i), true);
  return buf;
}

/** 读回宽字符串缓冲，直到**连续两个 NUL**（或缓冲结尾）为止，返回各段。 */
function readWideList(buf: ArrayBuffer): string[] {
  const dv = new DataView(buf);
  const parts: string[] = [];
  let cur = "";
  for (let i = 0; i + 1 < buf.byteLength; i += 2) {
    const c = dv.getUint16(i, true);
    if (c !== 0) {
      cur += String.fromCharCode(c);
      continue;
    }
    if (cur.length === 0) break; // 连续第二个 NUL → 结束
    parts.push(cur);
    cur = "";
  }
  if (cur.length > 0) parts.push(cur);
  return parts;
}

/**
 * `OPENFILENAMEW` 在 x64 下的字段偏移（字段顺序取自 Windows SDK `commdlg.h`，
 * 对齐按 x64 ABI 推导 —— `DWORD lStructSize` 后补到 8，`nMaxFile` /
 * `nMaxFileTitle` 各自后面补 4 字节，`Flags`(4)+`nFileOffset`(2)+
 * `nFileExtension`(2) 正好凑满 8 无需补），总长 152 字节。
 * 写死偏移而不是依赖某个打包器的布局，是为了让这份布局可被逐行核对 ——
 * 也正因如此把它导出：验证脚本要用同一份偏移去试探 Windows 的结构体校验，
 * 偏移若真算错了，那条探针会当场报出来。
 */
export const OFN_SIZE = 152;
export const OFN = {
  lStructSize: 0,
  hwndOwner: 8,
  hInstance: 16,
  lpstrFilter: 24,
  lpstrCustomFilter: 32,
  nMaxCustFilter: 40,
  nFilterIndex: 44,
  lpstrFile: 48,
  nMaxFile: 56,
  lpstrFileTitle: 64,
  nMaxFileTitle: 72,
  lpstrInitialDir: 80,
  lpstrTitle: 88,
  Flags: 96,
  lpstrDefExt: 104,
  lCustData: 112,
  lpfnHook: 120,
  lpTemplateName: 128,
  pvReserved: 136,
  dwReserved: 144,
  FlagsEx: 148,
} as const;

/** 结果缓冲的字符数（含 NUL）。多选时返回「目录 + 各文件名」，要留足余量。 */
const FILE_BUF_CHARS = 65536;

export type PickFilesOptions = {
  /** 逗号分隔的扩展名，如 `"txt,md,pdf"`；缺省则不设过滤器。 */
  allowedFileTypes?: string;
  /** 默认允许多选。 */
  allowsMultipleSelection?: boolean;
  /** 初始目录（绝对路径），缺省用系统默认位置。 */
  startingFolder?: string;
};

/**
 * 打开文件对话框，返回选中的绝对路径。
 *
 * 用户点「取消」是**正常结果**，返回空数组、不抛错 —— 只有 `CommDlgExtendedError()`
 * 报出真实错误码时才带 `error` 回去，好让界面能显示一句人话（否则失败会完全静默）。
 */
export function pickFiles(opts: PickFilesOptions = {}): { paths: string[]; error?: string } {
  const groups = buildGroups(opts.allowedFileTypes);
  const multi = opts.allowsMultipleSelection !== false;

  // 传给 C 的缓冲必须在整个 GetOpenFileNameW 调用期间存活 —— 它们是同步使用的
  // 局部变量，作用域覆盖到函数返回，不会被 GC 提前回收。
  const keep: ArrayBuffer[] = [];

  let filterPtr = 0;
  if (groups.length > 0) {
    let filter = "";
    for (const g of groups) filter += `${g.label}\0${g.pattern}\0`;
    filter += "\0";
    const fb = wide(filter);
    keep.push(fb);
    filterPtr = ptr(fb);
  }

  const fileBuf = new ArrayBuffer(FILE_BUF_CHARS * 2);
  keep.push(fileBuf);

  let initialDirPtr = 0;
  if (opts.startingFolder) {
    const b = wide(opts.startingFolder);
    keep.push(b);
    initialDirPtr = ptr(b);
  }

  const struct = new ArrayBuffer(OFN_SIZE);
  keep.push(struct);
  const dv = new DataView(struct);
  dv.setUint32(OFN.lStructSize, OFN_SIZE, true);
  // hwndOwner：把对话框挂到主窗口上，这样标题栏图标继承主窗口（而不是落到
  // 系统默认的白纸图标上），模态层级也正确。两个都拿不到就留空，功能不受影响。
  const owner = ownerWindow();
  if (owner === 0) {
    logEvent({
      level: "debug",
      source: "app",
      event: "open-file-dialog-no-owner",
      message: "拿不到 owner 窗口，对话框将没有父窗口（图标不继承主窗口）",
    });
  }
  dv.setBigUint64(OFN.hwndOwner, BigInt(owner), true);
  dv.setBigUint64(OFN.lpstrFilter, BigInt(filterPtr), true);
  dv.setUint32(OFN.nFilterIndex, 1, true);
  dv.setBigUint64(OFN.lpstrFile, BigInt(ptr(fileBuf)), true);
  dv.setUint32(OFN.nMaxFile, FILE_BUF_CHARS, true);
  dv.setBigUint64(OFN.lpstrInitialDir, BigInt(initialDirPtr), true);
  dv.setUint32(
    OFN.Flags,
    OFN_EXPLORER |
      OFN_HIDEREADONLY |
      OFN_NOCHANGEDIR | // 别让对话框顺手改掉进程 cwd —— 下游的相对路径全会跟着错
      OFN_PATHMUSTEXIST |
      OFN_FILEMUSTEXIST |
      OFN_NODEREFERENCELINKS |
      OFN_DONTADDTORECENT |
      (multi ? OFN_ALLOWMULTISELECT : 0),
    true,
  );

  const ok = comdlg32().symbols.GetOpenFileNameW(ptr(struct));
  if (ok) {
    const parts = readWideList(fileBuf);
    if (parts.length === 0) return { paths: [] };
    // 多选时 Windows 返回「目录 + 各文件名」；单选直接给完整路径。若后续段里
    // 本身已带分隔符（某些系统配置会直接给完整路径），就原样使用不重复拼接。
    const laterHasSep = parts.length > 1 && /[\\/]/.test(parts[1] ?? "");
    if (parts.length === 1 || laterHasSep) return { paths: parts };
    const dir = parts[0];
    return { paths: parts.slice(1).map((f) => `${dir}\\${f}`) };
  }

  // 返回 0 有两种可能：用户点了「取消」（Err 为 0，正常），或真出错了。
  const err = comdlg32().symbols.CommDlgExtendedError() >>> 0;
  if (err === 0) return { paths: [] };

  const message = EXT_ERRORS[err] ?? `文件对话框错误 0x${err.toString(16)}`;
  logEvent({
    level: "warn",
    source: "app",
    event: "open-file-dialog-failed",
    message,
    detail: { code: `0x${err.toString(16)}`, groups: groups.length, multi },
  });
  return { paths: [], error: message };
}
