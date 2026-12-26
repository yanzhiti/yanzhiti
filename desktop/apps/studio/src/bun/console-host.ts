/**
 * Windows 控制台归属信息（只读记录 + 主动脱离）。
 *
 * 背景：dev 包由 `launcher.exe` 拉起，launcher 会 AttachConsole 到调用方的控制台；
 * 主进程和 watchdog 子进程都继承这个控制台。控制台宿主（console host）消失时，
 * 捕获到 CTRL_CLOSE 的进程会被系统结束 —— 实测 watchdog 先以 code=58 死、主进程
 * 紧接着走原生 quit（app.before_quit origin=null）。这条链路与业务无关，是托管环境
 * 的副作用，因此在启动时把归属关系写进日志，并让主进程主动脱离控制台；
 * watchdog 由 `detached: true` 拉起，不再继承控制台。
 *
 * 只用 `kernel32` / `user32` / `ntdll` 的少数只读符号，非 Windows 全部空转。
 */

import { dlopen, FFIType } from "bun:ffi";

type K32 = ReturnType<typeof openK32>;
type U32 = ReturnType<typeof openU32>;
type Ntdll = ReturnType<typeof openNtdll>;

let k32: K32 | null | undefined;
let u32: U32 | null | undefined;
let ntdll: Ntdll | null | undefined;

function openK32() {
  return dlopen("kernel32.dll", {
    GetConsoleWindow: { args: [], returns: FFIType.ptr },
    GetConsoleProcessList: { args: [FFIType.ptr, FFIType.u32], returns: FFIType.u32 },
    GetCurrentProcessId: { args: [], returns: FFIType.u32 },
    GetCurrentProcess: { args: [], returns: FFIType.ptr },
    FreeConsole: { args: [], returns: FFIType.bool },
  });
}

function openU32() {
  return dlopen("user32.dll", {
    GetWindowThreadProcessId: { args: [FFIType.ptr, FFIType.ptr], returns: FFIType.u32 },
  });
}

function openNtdll() {
  return dlopen("ntdll.dll", {
    NtQueryInformationProcess: {
      args: [FFIType.ptr, FFIType.u32, FFIType.ptr, FFIType.u32, FFIType.ptr],
      returns: FFIType.i32,
    },
  });
}

function libs(): { k32: K32; u32: U32 } | null {
  if (process.platform !== "win32") return null;
  if (k32 === undefined) {
    try {
      k32 = openK32();
    } catch {
      k32 = null;
    }
  }
  if (u32 === undefined) {
    try {
      u32 = openU32();
    } catch {
      u32 = null;
    }
  }
  if (!k32 || !u32) return null;
  return { k32, u32 };
}

/** 父进程 pid：ProcessBasicInformation 里 `InheritedFromUniqueProcessId`（x64 偏移 40）。 */
function readParentPid(k: K32): number | null {
  if (ntdll === undefined) {
    try {
      ntdll = openNtdll();
    } catch {
      ntdll = null;
    }
  }
  if (!ntdll) return null;
  try {
    // PROCESS_BASIC_INFORMATION（x64，48 字节）：
    // 0 ExitStatus, 8 PebBaseAddress, 16 AffinityMask, 24 BasePriority,
    // 32 UniqueProcessId, 40 InheritedFromUniqueProcessId
    const buf = new Int32Array(12);
    const ret = new Int32Array(1);
    const status = ntdll.symbols.NtQueryInformationProcess(
      k.symbols.GetCurrentProcess(),
      0,
      buf,
      48,
      ret,
    );
    if (status !== 0) return null;
    const pid = buf[10]!;
    return pid > 0 ? pid : null;
  } catch {
    return null;
  }
}

export type ConsoleHostInfo = {
  pid: number;
  /** 当前进程是否还挂在一个控制台上。 */
  attached: boolean;
  /** 同一控制台上的进程 pid 列表（含自身）。 */
  consolePids: number[];
  /** 控制台窗口所属进程（Win11 上通常是创建控制台的那个宿主进程）。 */
  windowOwnerPid: number | null;
  /** 父进程 pid（launcher.exe / bun 直接拉起时的 shell）。 */
  parentPid: number | null;
};

export function readConsoleHost(): ConsoleHostInfo | null {
  const l = libs();
  if (!l) return null;
  try {
    const pid = Number(l.k32.symbols.GetCurrentProcessId());
    const hwnd = l.k32.symbols.GetConsoleWindow();
    const attached = Boolean(hwnd);
    const pids: number[] = [];
    if (attached) {
      const list = new Int32Array(32);
      const n = l.k32.symbols.GetConsoleProcessList(list, 32);
      for (let i = 0; i < n && i < 32; i += 1) pids.push(list[i]!);
    }
    let windowOwnerPid: number | null = null;
    if (attached) {
      const owner = new Int32Array(1);
      l.u32.symbols.GetWindowThreadProcessId(hwnd as never, owner);
      windowOwnerPid = owner[0]! > 0 ? owner[0]! : null;
    }
    return { pid, attached, consolePids: pids, windowOwnerPid, parentPid: readParentPid(l.k32) };
  } catch {
    return null;
  }
}

/**
 * 主动脱离控制台。成功后再有控制台关闭事件就不会送到本进程，stdout/stderr 也随之
 * 失效（日志本来就写 app.log，不依赖终端）。未挂控制台时调用是安全的空操作。
 */
export function detachFromConsole(): boolean {
  const l = libs();
  if (!l) return false;
  try {
    const ok = Boolean(l.k32.symbols.FreeConsole());
    return ok;
  } catch {
    return false;
  }
}
