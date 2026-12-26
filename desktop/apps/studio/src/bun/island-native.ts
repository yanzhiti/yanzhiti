/**
 * 灵动岛窗口的原生修饰（仅 Windows）。
 *
 * 三件事，全部只作用在岛自己的 HWND 上，不碰主 UI：
 *   1. 岛形裁剪：`CreatePolygonRgn` + `SetWindowRgn` —— 轮廓来自
 *      `shared/island.ts` 的 `islandOutline()`（与参考实现同一份 sections 算法），
 *      所以「画出来的形状」和「点得到的区域」不可能错位（`passthrough: true`
 *      在 Windows 是空操作，阶段 0 已实测）。
 *   2. 点击不激活：`WS_EX_NOACTIVATE` —— 点岛上的按钮不会把主窗口/岛抢到前台。
 *   3. 不出现在任务栏与 Alt+Tab：`WS_EX_TOOLWINDOW` + 清 `WS_EX_APPWINDOW`。
 *
 * 为什么用 `bun:ffi` 而不是改 devkit：Electrobun 没有暴露这几个 ex-style /
 * region API，而它们对「常驻桌面小窗」是硬需求。ffi 只在这一个模块里用，
 * 非 Windows 平台全部空转（岛功能本身也只在 Windows 上验证过）。
 *
 * macOS 补齐（2026-11）：窗口修饰仍仅 Windows，但拖拽链路依赖的「全局光标 /
 * 物理左键」在 darwin 走 Electrobun Screen 的跨平台实现
 * （getCursorScreenPoint 逻辑坐标 = setFrame / workArea 同域；
 * getMouseButtons bit0 = 左键）。没有它，islandDragStep 每帧拿不到光标
 * （岛拖不动）、releasePetFromIsland 直接 no_cursor（宠物拖不出来）。
 */

import { join } from "node:path";
import { dlopen, FFIType, type Pointer } from "bun:ffi";
// 只引 Screen 这一层（proc/native，dlopen 失败有守卫），不走 electrobun/bun
// 主入口 —— BrowserWindow 等在 import 时就调 ffi，测试进程没有原生库会直接抛。
import { Screen } from "electrobun/bun/native";
import { spawn } from "./proc";
import { islandOutline, type IslandDock } from "../shared/island";
import { PET_RESERVE_H, PET_SPRITE, petSpriteOffset, petWinSize } from "../shared/pet";
import { logEvent } from "./app-log";

/**
 * 跨平台光标适配层（darwin 用；win32 仍走 GetCursorPos 物理像素）。
 * 真实 Screen 依赖原生 FFI，单测经 screenInputAdapter 注入替身。
 */
export const screenInputAdapter = {
  /** Electrobun 逻辑屏幕坐标；拿不到有效坐标时返回 null（与 win32 路径语义一致）。 */
  getCursorScreenPoint(): { x: number; y: number } | null {
    try {
      const p = Screen.getCursorScreenPoint();
      if (!p || !Number.isFinite(p.x) || !Number.isFinite(p.y)) return null;
      return { x: p.x, y: p.y };
    } catch {
      return null;
    }
  },
  /** 全局按键位掩码（bit0 = 左键）；拿不到时返回 null（fail-open）。 */
  getMouseButtons(): bigint | null {
    try {
      return Screen.getMouseButtons();
    } catch {
      return null;
    }
  },
};

// ---------------------------------------------------------------------------
// macOS 窗口层级（规范 island-anchor-spec.md §A5）。
// ElectroBun 的 setAlwaysOnTop(true) 在 darwin 落到的 NSWindow level 低于
// 菜单栏（NSMainMenuWindowLevel=24）：frame.y=0 虽已贴顶，但半透明菜单栏
// 盖住顶部切片，视觉上「没有贴边」。这里用 libobjc 把岛窗抬到
// NSStatusWindowLevel(25)。win.ptr 可能是 NSWindow* 也可能是 NSView*，
// 用 object_getClassName + respondsToSelector: 判定；判定不出来 fail-open。
// ---------------------------------------------------------------------------

/** NSWindow.Level：NSMainMenuWindowLevel=24（菜单栏），NSStatusWindowLevel=25。 */
export const ISLAND_DARWIN_LEVEL = 25;

/**
 * 是否执行 borderless 解钳制段（§A5.7）。默认 true（保留既有行为）；
 * 仅当显式设置 YANZHITI_ISLAND_SKIP_BORDERLESS=1 时跳过——该段在新系统
 * 真机上会在 styleMask 读取处 trap，用于实地观测岛窗落点时临时绕开。
 */
export function shouldRunIslandBorderless(
  env: Record<string, string | undefined> = process.env,
): boolean {
  return env.YANZHITI_ISLAND_SKIP_BORDERLESS !== "1";
}

/**
 * 是否执行整个 macOS 升层链路（§A5）。值 "raise" 之外一律执行。
 * 设 YANZHITI_ISLAND_SKIP_BORDERLESS=raise 可让升层整段空转——用于实地
 * 观测「未抬层级时岛窗真实落点」，绕开当前目标 NSWindow 指针的 trap 崩溃。
 */
export function shouldRunIslandMenuBarRaise(
  env: Record<string, string | undefined> = process.env,
): boolean {
  const v = env.YANZHITI_ISLAND_SKIP_BORDERLESS;
  return v !== "raise" && v !== "borderless";
}

/**
 * 是否在升层关闭时用原生 setFrame 重发贴顶（实验开关）。
 * 值 "reframe" 时启用：岛窗建窗时已是 borderless（styleMask Titled:false），
 * 理论上 constrainFrameRect 不再钳制，延迟重发一次 setFrame(y=bounds.y)
 * 可能无需任何 objc FFI 就贴顶。默认 false，不动现网行为。
 */
export function shouldNativeReframeForTopDock(
  env: Record<string, string | undefined> = process.env,
): boolean {
  const v = env.YANZHITI_ISLAND_SKIP_BORDERLESS;
  return v === "reframe" || v === "borderless";
}

/**
 * 是否用真正 borderless 样式建窗（实验开关，值 "borderless" 启用）。
 * 建窗时设 NSWindowStyleMaskBorderless(0)，理论上 AppKit 不再用
 * constrainFrameRect 把 y=0 钳到菜单栏高度——纯原生贴顶，零 objc FFI。
 */
export function shouldBuildIslandBorderless(
  env: Record<string, string | undefined> = process.env,
): boolean {
  return env.YANZHITI_ISLAND_SKIP_BORDERLESS === "borderless";
}

type ObjcLibs = {
  // bun:ffi 的 ptr 实参不接受 JS 字符串 —— C 字符串一律经 cstr() 转 Buffer。
  sel_registerName: (name: Buffer) => number;
  getClass: (name: Buffer) => number;
  msgSendBool: (id: number, sel: number, selArg: number) => number;
  msgSendId: (id: number, sel: number) => number;
  // -(id)objectForKey:(id) —— id 返回 + id 实参（CGWindowList 字典走
  // toll-free bridged NSDictionary，绕开 bun:ffi 下 CFDictionaryGetValue
  // 返回值被转坏的问题）。
  msgSendIdArg: (id: number, sel: number, objArg: number) => number;
  // -(NSInteger)windowNumber —— i64 返回（raw BigInt，调用侧自行归一/比较）。
  msgSendI64: (id: number, sel: number) => bigint;
  msgSendSetLevel: (id: number, sel: number, level: number | bigint) => void;
};

/** CFNumberGetValue 的类型码：kCFNumberSInt64Type。 */
const CF_NUM_SINT64 = 4;

/** 文件拖放注册需要的扩展签名（getClass / NSArray / NSString）。 */
type ObjcLibsFull = ObjcLibs & {
  getClass: (name: Buffer) => number;
  // -(void)addObject:(id) / -(void)registerForDraggedTypes:(NSArray *) —— void + id 实参。
  msgSendVoidArg: (id: number, sel: number, objArg: number) => void;
  // -(NSUInteger)count —— usize 语义。
  msgSendCount: (id: number, sel: number) => number;
  // -(id)objectAtIndex:(NSUInteger)。
  msgSendObjAt: (id: number, sel: number, idx: number) => number;
  // +[NSString stringWithUTF8String:(const char *)] —— id 返回 + char* 实参
  // （bun:ffi ptr 实参同时接受 Buffer 与 number）。
  msgSendStr: (id: number, sel: number, cstrArg: Buffer | number) => number;
};

let objc: ObjcLibs | null | undefined;
let objcFull: ObjcLibsFull | null | undefined;

function openObjc(): ObjcLibs | null {
  if (objc !== undefined) return objc;
  try {
    // objc_msgSend 按 Objective-C 惯例没有统一签名：同名符号按用途绑定多份
    // 返回/参数类型（dlopen 对同一动态库幂等）。libobjc.A.dylib 在新系统上
    // 只存在于 dyld 共享缓存，dlopen 按 install name 解析。
    const base = dlopen("/usr/lib/libobjc.A.dylib", {
      objc_getClass: { args: ["ptr"], returns: "ptr" },
      sel_registerName: { args: ["ptr"], returns: "ptr" },
    });
    const boolSig = dlopen("/usr/lib/libobjc.A.dylib", {
      // BOOL respondsToSelector:(SEL) —— msgSend 以 bool 语义绑定。
      objc_msgSend: { args: ["ptr", "ptr", "ptr"], returns: "bool" },
    });
    const idSig = dlopen("/usr/lib/libobjc.A.dylib", {
      // -(id)window —— msgSend 以 id 返回绑定。
      objc_msgSend: { args: ["ptr", "ptr"], returns: "ptr" },
    });
    const idArgSig = dlopen("/usr/lib/libobjc.A.dylib", {
      // -(id)objectForKey:(id) —— msgSend 以 id 返回 + id 实参绑定。
      objc_msgSend: { args: ["ptr", "ptr", "ptr"], returns: "ptr" },
    });
    const i64Sig = dlopen("/usr/lib/libobjc.A.dylib", {
      // -(NSInteger)windowNumber —— msgSend 以 i64 返回绑定（BigInt）。
      objc_msgSend: { args: ["ptr", "ptr"], returns: "i64" },
    });
    const levelSig = dlopen("/usr/lib/libobjc.A.dylib", {
      // -(void)setLevel:(NSInteger) —— msgSend 以 void + i64 实参绑定。
      objc_msgSend: { args: ["ptr", "ptr", "i64"], returns: "void" },
    });
    objc = {
      sel_registerName: base.symbols.sel_registerName as unknown as ObjcLibs["sel_registerName"],
      getClass: base.symbols.objc_getClass as unknown as ObjcLibs["getClass"],
      msgSendBool: boolSig.symbols.objc_msgSend as unknown as ObjcLibs["msgSendBool"],
      msgSendId: idSig.symbols.objc_msgSend as unknown as ObjcLibs["msgSendId"],
      msgSendIdArg: idArgSig.symbols.objc_msgSend as unknown as ObjcLibs["msgSendIdArg"],
      msgSendI64: i64Sig.symbols.objc_msgSend as unknown as ObjcLibs["msgSendI64"],
      msgSendSetLevel: levelSig.symbols.objc_msgSend as unknown as ObjcLibs["msgSendSetLevel"],
    };
  } catch {
    objc = null;
  }
  return objc;
}

/**
 * 拖放注册专用：在 base 之上追加 getClass / NSArray / NSString 签名。
 * 独立缓存与独立 dlopen，避免触碰 openObjc 旧绑定（ensureWindowAboveMenuBar
 * 原路径保持字节级不变）。
 */
function openObjcFull(): ObjcLibsFull | null {
  if (objcFull !== undefined) return objcFull;
  const base = openObjc();
  if (!base) return null;
  try {
    const clsSig = dlopen("/usr/lib/libobjc.A.dylib", {
      objc_getClass: { args: ["ptr"], returns: "ptr" },
    });
    const voidArgSig = dlopen("/usr/lib/libobjc.A.dylib", {
      // -(void)addObject:(id) 等 —— msgSend 以 void + id 实参绑定。
      objc_msgSend: { args: ["ptr", "ptr", "ptr"], returns: "void" },
    });
    const countSig = dlopen("/usr/lib/libobjc.A.dylib", {
      // -(NSUInteger)count —— msgSend 以 usize 返回绑定。
      objc_msgSend: { args: ["ptr", "ptr"], returns: "usize" },
    });
    const objAtSig = dlopen("/usr/lib/libobjc.A.dylib", {
      // -(id)objectAtIndex:(NSUInteger) —— msgSend 以 id 返回 + usize 实参绑定。
      objc_msgSend: { args: ["ptr", "ptr", "usize"], returns: "ptr" },
    });
    const strSig = dlopen("/usr/lib/libobjc.A.dylib", {
      // +[NSString stringWithUTF8String:] —— id 返回 + char* 实参绑定。
      objc_msgSend: { args: ["ptr", "ptr", "ptr"], returns: "ptr" },
    });
    objcFull = {
      ...base,
      getClass: clsSig.symbols.objc_getClass as unknown as ObjcLibsFull["getClass"],
      msgSendVoidArg: voidArgSig.symbols.objc_msgSend as unknown as ObjcLibsFull["msgSendVoidArg"],
      msgSendCount: countSig.symbols.objc_msgSend as unknown as ObjcLibsFull["msgSendCount"],
      msgSendObjAt: objAtSig.symbols.objc_msgSend as unknown as ObjcLibsFull["msgSendObjAt"],
      msgSendStr: strSig.symbols.objc_msgSend as unknown as ObjcLibsFull["msgSendStr"],
    };
  } catch {
    objcFull = null;
  }
  return objcFull;
}

/**
 * 层级目标决策（纯函数）：响应 setLevel: → self；否则不安全，外部不应继续。
 */
export function islandDarwinLevelTarget(responds: {
  setLevel: boolean;
  window: boolean;
}): "self" | "via-window" | null {
  if (responds.setLevel) return "self";
  if (responds.window) return "via-window";
  return null;
}

/** CGWindowList 单条记录的扁平化结果（逻辑坐标，与 setFrame 同域）。 */
export type CGWindowEntry = {
  number: number;
  pid: number;
  x: number;
  y: number;
  width: number;
  height: number;
};

/**
 * CGWindowList 安全匹配（纯函数，规范 §A5.3.1）：owner pid 相同且 bounds
 * 与岛 frame 误差 ≤ 2pt（CGWindow 与 setFrame 取整差异）；y 轴容差可放宽
 * （yTol，默认 2）——AppKit constrainFrameRect 会把 titled 窗口钳到
 * y≈菜单栏高度（§A5.7），识别窗口身份不该被这个位移否决。x/宽高仍严格。
 * 多条命中取第一条；无命中 null。绝不用 win.ptr 盲发 objc_msgSend
 * （真机陷阱崩实测）。
 */
export function pickIslandCGWindow(
  entries: CGWindowEntry[],
  pid: number,
  frame: { x: number; y: number; width: number; height: number },
  yTol = 2,
): number | null {
  const near = (a: number, b: number, tol: number) => Math.abs(a - b) <= tol;
  for (const e of entries) {
    if (e.pid !== pid) continue;
    if (!near(e.x, frame.x, 2)) continue;
    if (!near(e.y, frame.y, yTol)) continue;
    if (!near(e.width, frame.width, 2) || !near(e.height, frame.height, 2)) continue;
    return e.number;
  }
  return null;
}

type CfLibs = {
  listCopyWindowInfo: (option: number, relativeTo: number) => number;
  arrayGetCount: (arr: number) => number;
  arrayGetValueAtIndex: (arr: number, idx: number) => number;
  numberGetValue: (num: number, type: number | bigint, out: Buffer) => boolean;
  makeRect: (dict: number, out: Buffer) => boolean;
  /** CFGetTypeID —— 值类型探测（识别 CFNumber / CFDictionary）。 */
  typeId: (obj: number) => number;
  numberTypeId: () => number;
  dictTypeId: () => number;
};

let cf: CfLibs | null | undefined;

function openCf(): CfLibs | null {
  if (cf !== undefined) return cf;
  try {
    const CF = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation";
    const CG = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics";
    const cfl = dlopen(CF, {
      CFArrayGetCount: { args: ["ptr"], returns: "i64" },
      // idx 用 i32：CGWindowList 条目数远小于 2^31；bun:ffi 的 i64 实参必须
      // 传 BigInt，误传 JS number 会把 f64 位当整数解释 → 垃圾指针 → 段错误
      // （真机陷阱崩实测，规范 §A5.6）。
      CFArrayGetValueAtIndex: { args: ["ptr", "i32"], returns: "ptr" },
      // CFNumberType 形参是 64 位 CFIndex：按 i32 绑定会让 arm64 上高 32 位成
      // 垃圾值，CoreFoundation 收到非法枚举抛 C++ 异常。i64 + BigInt。
      CFNumberGetValue: { args: ["ptr", "i64", "ptr"], returns: "bool" },
      CFGetTypeID: { args: ["ptr"], returns: "i64" },
      CFNumberGetTypeID: { args: [], returns: "i64" },
      CFDictionaryGetTypeID: { args: [], returns: "i64" },
    });
    const cg = dlopen(CG, {
      CGWindowListCopyWindowInfo: { args: ["u32", "u32"], returns: "ptr" },
      // CGRectMakeWithDictionaryRepresentation(dict, &CGRect)：kCGWindowBounds
      // 字典直接转 CGRect（4 个 f64），免手解 CFNumber。
      CGRectMakeWithDictionaryRepresentation: { args: ["ptr", "ptr"], returns: "bool" },
    });
    // i64 返回一律 Number() 归一（比较 / 循环要用 number）。
    const getTypeID = cfl.symbols.CFGetTypeID as unknown as (obj: number) => bigint;
    const numTypeID = cfl.symbols.CFNumberGetTypeID as unknown as () => bigint;
    const dictTypeID = cfl.symbols.CFDictionaryGetTypeID as unknown as () => bigint;
    cf = {
      listCopyWindowInfo: cg.symbols.CGWindowListCopyWindowInfo as unknown as CfLibs["listCopyWindowInfo"],
      arrayGetCount: cfl.symbols.CFArrayGetCount as unknown as CfLibs["arrayGetCount"],
      arrayGetValueAtIndex: cfl.symbols.CFArrayGetValueAtIndex as unknown as CfLibs["arrayGetValueAtIndex"],
      numberGetValue: cfl.symbols.CFNumberGetValue as unknown as CfLibs["numberGetValue"],
      makeRect: cg.symbols.CGRectMakeWithDictionaryRepresentation as unknown as CfLibs["makeRect"],
      typeId: (obj) => Number(getTypeID(obj)),
      numberTypeId: () => Number(numTypeID()),
      dictTypeId: () => Number(dictTypeID()),
    };
  } catch {
    cf = null;
  }
  return cf;
}

/**
 * 最近一次升层尝试的阶段诊断（§A5.4 观测）。ensureWindowAboveMenuBar 失败
 * 返回 null 是静默的，调度器凭这个对象把「卡在哪一步」落日志。
 */
export const menuBarRaiseDiag: { stage: string; detail: string } = {
  stage: "none",
  detail: "",
};

/**
 * 把岛窗抬到 NSStatusWindowLevel(25)，使顶部 0~菜单栏高度切片可见、可点击
 * （§A5.1）。**安全路径**（§A5.3）：不从 win.ptr 出发（真机陷阱崩实测）——
 * 用 CGWindowList（纯 C API）按 owner pid + frame 匹配出岛的 CGWindowList
 * 条目，再遍历本进程自己的 NSWindow 列表交叉定位岛的 NSWindow*（全程只对
 * 系统保证有效的对象发消息），最后 respondsToSelector: + setLevel:。
 *
 * 字典内容一律不走 CFDictionaryGetValue：bun 1.3.14 下其返回值被转坏（f64
 * 位模式乱值，CFGetTypeID=1 实测），且 macOS 27 的 CGWindowList key 文本与
 * 常量名不一致（自建 key objectForKey: 查 nil 实测）。改用 toll-free 桥接
 * 的 NSDictionary 消息（allKeys / objectForKey:）+ 值类型探测：CFNumber →
 * 数值集合（pid / windowNumber 混在一起，无需区分），CFDictionary → bounds。
 *
 * expectedFrame 是岛的目标 frame（逻辑坐标）。返回执行路径；失败返回 null
 * （fail-open，绝不崩进程）。
 */
export function ensureWindowAboveMenuBar(expectedFrame: {
  x: number;
  y: number;
  width: number;
  height: number;
}): "cg-window" | null {
  const diag = (stage: string, detail = "") => {
    menuBarRaiseDiag.stage = stage;
    menuBarRaiseDiag.detail = detail;
  };
  if (process.platform !== "darwin") {
    diag("platform");
    return null;
  }
  if (
    !expectedFrame ||
    !(expectedFrame.width > 0 && expectedFrame.height > 0) ||
    !Number.isFinite(expectedFrame.x + expectedFrame.y)
  ) {
    diag("guard", JSON.stringify(expectedFrame));
    return null;
  }
  const l = openObjc();
  const f = openCf();
  if (!l || !f) {
    diag("libs", `objc=${l ? "ok" : "null"} cf=${f ? "ok" : "null"}`);
    return null;
  }
  try {
    const cstr = (s: string) => Buffer.from(`${s}\0`, "utf8");
    const sel = (name: string) => l.sel_registerName(cstr(name));
    const TID_NUMBER = f.numberTypeId();
    const TID_DICT = f.dictTypeId();

    // kCGWindowListOptionAll = 0（建窗瞬间可能尚未上屏，不能只取 OnScreen），
    // kCGNullWindowID = 0。
    const list = f.listCopyWindowInfo(0, 0);
    if (!list) {
      diag("cglist-empty");
      return null;
    }
    const count = Number(f.arrayGetCount(list));
    const numBuf = Buffer.alloc(8);
    const rectBuf = Buffer.alloc(32);

    let islandNumbers: Set<bigint> | null = null;
    let pidHits = 0;
    let rectHits = 0;
    let nearHits = 0;
    const pidRects: string[] = [];
    for (let i = 0; i < count; i += 1) {
      const dict = f.arrayGetValueAtIndex(list, i);
      if (!dict) continue;
      const keys = l.msgSendId(dict, sel("allKeys"));
      if (!keys) continue;
      const kCount = Number(f.arrayGetCount(keys));
      const numbers = new Set<bigint>();
      let rect: {
        x: number;
        y: number;
        width: number;
        height: number;
      } | null = null;
      for (let j = 0; j < kCount; j += 1) {
        const key = f.arrayGetValueAtIndex(keys, j);
        if (!key) continue;
        const val = l.msgSendIdArg(dict, sel("objectForKey:"), key);
        if (!val) continue;
        const tid = f.typeId(val);
        if (tid === TID_NUMBER) {
          if (f.numberGetValue(val, BigInt(CF_NUM_SINT64), numBuf)) {
            numbers.add(numBuf.readBigInt64LE(0));
          }
        } else if (tid === TID_DICT && !rect) {
          if (f.makeRect(val, rectBuf)) {
            rect = {
              x: rectBuf.readDoubleLE(0),
              y: rectBuf.readDoubleLE(8),
              width: rectBuf.readDoubleLE(16),
              height: rectBuf.readDoubleLE(24),
            };
          }
        }
      }
      // 属主必须是本进程，且 bounds 与岛 frame 误差 ≤2pt（§A5.3.1）。
      if (!rect) continue;
      rectHits += 1;
      if (!numbers.has(BigInt(process.pid))) continue;
      pidHits += 1;
      if (pidRects.length < 8) {
        pidRects.push(
          `${Math.round(rect.x)},${Math.round(rect.y)} ${Math.round(rect.width)}x${Math.round(rect.height)}`,
        );
      }
      if (
        pickIslandCGWindow(
          [{ number: 0, pid: process.pid, ...rect }],
          process.pid,
          expectedFrame,
          48,
        ) === null
      ) {
        continue;
      }
      nearHits += 1;
      islandNumbers = numbers;
      break;
    }
    if (!islandNumbers) {
      diag(
        "no-match",
        `entries=${count} rectOk=${rectHits} pidOk=${pidHits} nearOk=${nearHits} pidRects=[${pidRects.join("; ")}] frame=${JSON.stringify(expectedFrame)}`,
      );
      return null;
    }

    // 岛的 NSWindow 定位不猜字典里哪个数是 windowNumber —— 遍历
    // [NSApp windows]（NSArray 与 CFArray toll-free 桥接，可复用 CFArray
    // 访问器），windowNumber 落在上面集合里的就是岛窗；命中多个说明定位
    // 不可信（集合里的杂值撞上真实 windowNumber），fail-open。
    const app = l.msgSendId(l.getClass(cstr("NSApplication")), sel("sharedApplication"));
    if (!app) {
      diag("no-app");
      return null;
    }
    const wins = l.msgSendId(app, sel("windows"));
    if (!wins) {
      diag("no-windows");
      return null;
    }
    const wCount = Number(f.arrayGetCount(wins));
    const SEL_RESPONDS = sel("respondsToSelector:");
    const SEL_SET_LEVEL = sel("setLevel:");
    let target: number | null = null;
    for (let i = 0; i < wCount; i += 1) {
      const w = f.arrayGetValueAtIndex(wins, i);
      if (!w) continue;
      if (!islandNumbers.has(l.msgSendI64(w, sel("windowNumber")))) continue;
      if (target !== null) {
        diag("multi-hit");
        return null;
      }
      target = w;
    }
    if (!target) {
      diag(
        "no-window-number-match",
        `wins=${wCount} set=${islandNumbers.size}`,
      );
      return null;
    }
    // §A5.7：先解除 AppKit constrainFrameRect 钳制（titled 窗口被钳到
    // y>=菜单栏高度，setFrame y=0 实落 y=30），borderless 后调用方重发
    // setFrame 才能真正贴顶。setStyleMask: 与 setLevel: 同为 void+i64 形参，
    // 复用同一绑定；不响应该选择器则跳过（fail-open，只升层不贴顶）。
    // 分段落日志：本段是唯一新增的 objc 调用，trap 时凭最后一条 stage 定位崩点。
    const SEL_SET_STYLE = sel("setStyleMask:");
    logEvent({
      level: "info",
      source: "app",
      event: "island.raise_stage",
      message: "升层分段：pre-responds-style",
      detail: {},
    });
    const respondsStyle = l.msgSendBool(target, SEL_RESPONDS, SEL_SET_STYLE);
    logEvent({
      level: "info",
      source: "app",
      event: "island.raise_stage",
      message: "升层分段：post-responds-style",
      detail: { respondsStyle },
    });
    if (respondsStyle !== 0 && shouldRunIslandBorderless()) {
      // 二分定位 setStyleMask 陷阱：读当前 mask → 写回同值 → 写 256
      // （fullSizeContentView，非零且去掉 titled → constrainFrameRect 不再钳制）。
      const SEL_STYLE_MASK = sel("styleMask");
      const curMask = l.msgSendI64(target, SEL_STYLE_MASK);
      logEvent({
        level: "info",
        source: "app",
        event: "island.raise_stage",
        message: "升层分段：cur-style-mask",
        detail: { curMask: Number(curMask) },
      });
      l.msgSendSetLevel(target, SEL_SET_STYLE, curMask);
      logEvent({
        level: "info",
        source: "app",
        event: "island.raise_stage",
        message: "升层分段：style-same-done",
        detail: {},
      });
      l.msgSendSetLevel(target, SEL_SET_STYLE, BigInt(256));
      logEvent({
        level: "info",
        source: "app",
        event: "island.raise_stage",
        message: "升层分段：style-done",
        detail: {},
      });
    }
    logEvent({
      level: "info",
      source: "app",
      event: "island.raise_stage",
      message: "升层分段：pre-level",
      detail: {},
    });
    if (l.msgSendBool(target, SEL_RESPONDS, SEL_SET_LEVEL) === 0) {
      diag("no-setLevel");
      return null;
    }
    l.msgSendSetLevel(target, SEL_SET_LEVEL, BigInt(ISLAND_DARWIN_LEVEL));
    diag("raised", `level=${ISLAND_DARWIN_LEVEL} borderless=applied`);
    return "cg-window";
  } catch (err) {
    diag("throw", String(err));
    return null;
  }
}

// ---------------------------------------------------------------------------
// macOS 文件拖放注册（规范 macos-island-file-drop-ffi/spec.md）。
// Electrobun 原生层从不调用 registerForDraggedTypes:（dylib 0 命中），
// macOS 上 Finder 拖文件到岛连 dragenter 都到不了 webview。这里用 libobjc
// 从岛窗 NSWindow 定位 WKWebView，把文件类型**追加**进它已注册的拖放类型
// （保留 WKWebView 自注册项，去重用 isEqualToString:，规避 CString 解码），
// WKWebView 收到受支持的拖放后会以标准 HTML5 事件转发给 DOM。
// ---------------------------------------------------------------------------

/** Finder 文件拖放需要的 UTI 集合（规范 §3）。 */
export const ISLAND_FILE_DROP_UTIS = [
  "public.file-url",
  "NSFilenamesPboardType",
  "public.item",
  "public.folder",
];

/** WKWebView 独有选择器（NSView 不响应），用于在视图树里定位 webview。 */
const SEL_WEBVIEW_PROBE = "loadHTMLString:baseURL:";
/** 递归 subviews 的节点上限（岛窗视图树很浅，防御性上限即可）。 */
const FILEDROP_WALK_LIMIT = 64;

/**
 * bun:ffi `usize` 返回值是 BigInt —— 与 number 混算（如 `existingN + added`、
 * `i < n` 循环）会抛 "Invalid mix of BigInt and other type"。统一归一成 number。
 */
export function asCount(v: number | bigint | null | undefined): number {
  if (v === null || v === undefined) return 0;
  return typeof v === "bigint" ? Number(v) : v;
}

/**
 * 拖放注册的根视图决策（纯函数）：win.ptr 可能是 NSWindow*（先取
 * contentView）也可能是 NSView*（本身就是根）。**必须先 respondsToSelector:
 * 探测再调用** —— NSView 没有 contentView:，直接 msgSend 会抛 ObjC
 * unrecognized selector 异常，穿透 bun:ffi 直接杀进程（不可 catch）。
 */
export function islandFileDropRootDecision(responds: {
  webview: boolean;
  contentView: boolean;
}): "self" | "content-view" | null {
  if (responds.webview) return "self";
  if (responds.contentView) return "content-view";
  return null;
}

/**
 * 给岛窗的 WKWebView 注册文件拖放类型（规范 §1/§2/§4）。rawPtr 是
 * BrowserWindow.ptr 的原生指针。失败返回 {ok:false}（fail-open，绝不崩）。
 */
export function registerIslandFileDrop(
  rawPtr: Pointer | unknown,
): { ok: true; existing: number; total: number } | { ok: false; reason: string } {
  // 指针校验放在平台检查之前：无效输入在任何平台都报 no-window，
  // 不让非 macOS 平台把「调用方传了坏指针」掩盖成 not-darwin。
  const p = typeof rawPtr === "number" ? rawPtr : Number(rawPtr);
  if (!p || p <= 0) return { ok: false, reason: "no-window" };
  if (process.platform !== "darwin") return { ok: false, reason: "not-darwin" };
  const l = openObjcFull();
  if (!l) return { ok: false, reason: "no-objc" };
  try {
    const cstr = (s: string) => Buffer.from(`${s}\0`, "utf8");
    const sel = (name: string) => l.sel_registerName(cstr(name));
    const responds = (id: number, name: string) =>
      l.msgSendBool(id, sel("respondsToSelector:"), sel(name)) !== 0;

    // 定位 webview：根视图决策先探测再调用（NSView 无 contentView:，裸调
    // 会抛 ObjC 异常杀进程，见 islandFileDropRootDecision）。BFS 走 subviews。
    const decision = islandFileDropRootDecision({
      webview: responds(p, SEL_WEBVIEW_PROBE),
      contentView: responds(p, "contentView"),
    });
    const root =
      decision === "self"
        ? p
        : decision === "content-view"
          ? l.msgSendId(p, sel("contentView"))
          : 0;
    if (!root) return { ok: false, reason: "no-root" };
    let webview = 0;
    const queue = [root];
    for (let visited = 0; visited < FILEDROP_WALK_LIMIT && queue.length > 0; visited++) {
      const v = queue.shift()!;
      if (responds(v, SEL_WEBVIEW_PROBE)) {
        webview = v;
        break;
      }
      const subs = l.msgSendId(v, sel("subviews"));
      if (!subs) continue;
      const n = asCount(l.msgSendCount(subs, sel("count")));
      for (let i = 0; i < n; i++) queue.push(l.msgSendObjAt(subs, sel("objectAtIndex:"), i));
    }
    if (!webview) return { ok: false, reason: "no-webview" };

    // 保留现有注册类型，追加缺失的文件类型（规范 §3）。
    const nsStringClass = l.getClass(cstr("NSString"));
    const mutArrClass = l.getClass(cstr("NSMutableArray"));
    if (!nsStringClass || !mutArrClass) return { ok: false, reason: "no-foundation" };
    const makeStr = (s: string) =>
      l.msgSendStr(nsStringClass, sel("stringWithUTF8String:"), cstr(s));
    const merged = l.msgSendId(mutArrClass, sel("array"));
    if (!merged) return { ok: false, reason: "no-array" };
    const registered = l.msgSendId(webview, sel("registeredDraggedTypes"));
    const existingN = registered
      ? asCount(l.msgSendCount(registered, sel("count")))
      : 0;
    for (let i = 0; i < existingN; i++) {
      l.msgSendVoidArg(
        merged,
        sel("addObject:"),
        l.msgSendObjAt(registered, sel("objectAtIndex:"), i),
      );
    }
    let added = 0;
    for (const uti of ISLAND_FILE_DROP_UTIS) {
      const s = makeStr(uti);
      if (!s) return { ok: false, reason: "no-string" };
      let dup = false;
      for (let i = 0; i < existingN; i++) {
        if (
          l.msgSendBool(
            l.msgSendObjAt(merged, sel("objectAtIndex:"), i),
            sel("isEqualToString:"),
            s,
          )
        ) {
          dup = true;
          break;
        }
      }
      if (!dup) {
        l.msgSendVoidArg(merged, sel("addObject:"), s);
        added++;
      }
    }
    l.msgSendVoidArg(webview, sel("registerForDraggedTypes:"), merged);
    return { ok: true, existing: existingN, total: existingN + added };
  } catch (e) {
    return { ok: false, reason: `throw:${e instanceof Error ? e.message : String(e)}` };
  }
}

const GWL_EXSTYLE = -20;
const WS_EX_TOOLWINDOW = 0x00000080;
/** 鼠标穿透：命中测试直接放行到下层窗口。挂载拖拽覆盖窗跟随光标，绝不能吃输入。 */
const WS_EX_TRANSPARENT = 0x00000020;
const WS_EX_APPWINDOW = 0x00040000;
const WS_EX_NOACTIVATE = 0x08000000;
const WS_EX_LAYERED = 0x00080000;
/** Win8+：无重定向表面，DComp 内容带 alpha 直通 DWM（透明窗正解，B30b）。 */
const WS_EX_NOREDIRECTIONBITMAP = 0x00200000;

const SWP_NOSIZE = 0x0001;
const SWP_NOMOVE = 0x0002;
const SWP_NOZORDER = 0x0004;
const SWP_NOACTIVATE = 0x0010;
const SWP_FRAMECHANGED = 0x0020;

/** 多边形填充模式：WINDING（轮廓是单调闭合的，两种模式结果一致，取更严格的一种）。 */
const RGN_WINDING = 2;

type User32 = ReturnType<typeof openUser32>;
type Gdi32 = ReturnType<typeof openGdi32>;
type Dwmapi = ReturnType<typeof openDwmapi>;

let user32: User32 | null | undefined;
let gdi32: Gdi32 | null | undefined;
let dwmapi: Dwmapi | null | undefined;

function openDwmapi() {
  return dlopen("dwmapi.dll", {
    // DWMWA_BORDER_COLOR = 34，颜色 COLORREF(0x00BBGGRR)；DWMWA_COLOR_NONE
    // = 0xFFFFFFFE 表示「不画边框」。Win11 会给顶层窗口画 1px 系统边框 +
    // 圆角高亮，region 裁形窗口上正好在圆角处露出一圈纯白弧线（B30b）。
    DwmSetWindowAttribute: {
      args: [FFIType.ptr, FFIType.u32, FFIType.ptr, FFIType.u32],
      returns: FFIType.i32,
    },
  });
}

/** DWMWA_BORDER_COLOR：无边框（DWMWA_COLOR_NONE）。 */
const DWMWA_BORDER_COLOR = 34;
const DWMWA_COLOR_NONE = 0xfffffffe;
/** DWMWA_WINDOW_CORNER_PREFERENCE = 33，DWMWCP_DONOTROUND = 1。 */
const DWMWA_WINDOW_CORNER_PREFERENCE = 33;
const DWMWCP_DONOTROUND = 1;

/**
 * 关掉 DWM 给岛窗画的 1px 系统边框与圆角高亮（B30b「触碰后圆角出现白边」）。
 *
 * 根因：Win11 DWM 给所有顶层窗口描 1px 边框，焦点/非焦点色都接近白；岛窗是
 * region 裁形 + 深色桌面，直边段被裁形裁掉看不见，**圆角段**的边框线保留在
 * 裁剪边缘内侧，呈纯白 (255,255,255) 弧线。触碰（hover 展开再收起）会触发
 * DWM 重绘边框，所以表现为「碰一次就出现」。CSS 描边是 8% 透明白，到不了
 * 纯白，与抓屏数值（lum=255）对得上的是 DWM 边框。
 * 返回 false 不致命：旧系统没有这两个属性时 DWMWA_E_UNSUPPORTED，边框行为
 * 退回系统默认。
 */
export function disableDwmBorder(hwnd: Pointer | unknown): boolean {
  if (process.platform !== "win32") return false;
  if (dwmapi === undefined) {
    try {
      dwmapi = openDwmapi();
    } catch {
      dwmapi = null;
    }
  }
  if (!dwmapi || !hwnd) return false;
  const h = hwnd as Pointer;
  try {
    // bun:ffi 接受 TypedArray 本体（与上面 GetWindowRect 直接传 Int32Array 同法）。
    const none = new Int32Array([DWMWA_COLOR_NONE]);
    dwmapi.symbols.DwmSetWindowAttribute(h, DWMWA_BORDER_COLOR, none, 4);
    const pref = new Int32Array([DWMWCP_DONOTROUND]);
    dwmapi.symbols.DwmSetWindowAttribute(h, DWMWA_WINDOW_CORNER_PREFERENCE, pref, 4);
    return true;
  } catch {
    return false;
  }
}

function openUser32() {
  return dlopen("user32.dll", {
    GetWindowLongW: { args: [FFIType.ptr, FFIType.i32], returns: FFIType.i32 },
    SetWindowLongW: { args: [FFIType.ptr, FFIType.i32, FFIType.i32], returns: FFIType.i32 },
    // 64 位进程的正确变体（GWL_EXSTYLE 在部分路径上要求 Ptr 变体才能写入）。
    SetWindowLongPtrW: { args: [FFIType.ptr, FFIType.i32, FFIType.i64], returns: FFIType.i64 },
    GetWindowLongPtrW: { args: [FFIType.ptr, FFIType.i32], returns: FFIType.i64 },
    SetWindowRgn: { args: [FFIType.ptr, FFIType.ptr, FFIType.bool], returns: FFIType.i32 },
    SetWindowPos: {
      args: [
        FFIType.ptr,
        FFIType.ptr,
        FFIType.i32,
        FFIType.i32,
        FFIType.i32,
        FFIType.i32,
        FFIType.u32,
      ],
      returns: FFIType.bool,
    },
    GetDpiForWindow: { args: [FFIType.ptr], returns: FFIType.u32 },
    GetWindowRect: { args: [FFIType.ptr, FFIType.ptr], returns: FFIType.bool },
    // nudgeIslandWebViewSize：容器窗口过程收到 WM_SIZE 才会把 WebView2 边界
    // 重排到当前客户区。实测删掉它之后岛窗连药丸头带的 pointerdown 都收不到
    // （diag_web 归零），所以这条不是可省的「性能补丁」，是输入面的必要触发。
    GetClientRect: { args: [FFIType.ptr, FFIType.ptr], returns: FFIType.bool },
    SendMessageW: {
      args: [FFIType.ptr, FFIType.u32, FFIType.u64, FFIType.u64],
      returns: FFIType.i64,
    },
    GetCursorPos: { args: [FFIType.ptr], returns: FFIType.bool },
    // 挂载拖拽覆盖窗：遍历子 HWND（WebView2 子窗链）逐个挂 WS_EX_TRANSPARENT。
    FindWindowExW: {
      args: [FFIType.ptr, FFIType.ptr, FFIType.ptr, FFIType.ptr],
      returns: FFIType.ptr,
    },
    // 拖岛守卫用：物理按键状态是「webview 丢了 pointerup」唯一可靠信号。
    GetAsyncKeyState: { args: [FFIType.i32], returns: FFIType.i16 },
    GetForegroundWindow: { args: [], returns: FFIType.ptr },
    GetWindowThreadProcessId: { args: [FFIType.ptr, FFIType.ptr], returns: FFIType.u32 },
    GetShellWindow: { args: [], returns: FFIType.ptr },
    GetClassNameW: { args: [FFIType.ptr, FFIType.ptr, FFIType.i32], returns: FFIType.i32 },
    MonitorFromWindow: { args: [FFIType.ptr, FFIType.u32], returns: FFIType.ptr },
    GetMonitorInfoW: { args: [FFIType.ptr, FFIType.ptr], returns: FFIType.bool },
    IsIconic: { args: [FFIType.ptr], returns: FFIType.bool },
    IsWindowVisible: { args: [FFIType.ptr], returns: FFIType.bool },
    // 会话锁屏判定：锁屏时输入桌面切到 Winlogon，OpenInputDesktop 拿不到句柄
    // 并返回 ERROR_ACCESS_DENIED。只用于退出时刻的现场记录，不改变任何行为。
    OpenInputDesktop: { args: [FFIType.u32, FFIType.bool, FFIType.u32], returns: FFIType.ptr },
    CloseDesktop: { args: [FFIType.ptr], returns: FFIType.bool },
  });
}

function openGdi32() {
  return dlopen("gdi32.dll", {
    CreatePolygonRgn: {
      // POINT[] 由 Int32Array（x,y 交替）直接传指针；点数 + 填充模式。
      args: [FFIType.ptr, FFIType.i32, FFIType.i32],
      returns: FFIType.ptr,
    },
    DeleteObject: { args: [FFIType.ptr], returns: FFIType.bool },
  });
}

function user32Lib(): User32 | null {
  if (process.platform !== "win32") return null;
  if (user32 === undefined) {
    try {
      user32 = openUser32();
    } catch {
      user32 = null;
    }
  }
  return user32;
}

function libs(): { user32: User32; gdi32: Gdi32 } | null {
  if (process.platform !== "win32") return null;
  const u = user32Lib();
  if (gdi32 === undefined) {
    try {
      gdi32 = openGdi32();
    } catch {
      gdi32 = null;
    }
  }
  if (!u || !gdi32) return null;
  return { user32: u, gdi32 };
}

let kernel32: { symbols: { GetLastError: () => number } } | null | undefined;

function lastError(): number | null {
  if (kernel32 === undefined) {
    try {
      kernel32 = dlopen("kernel32.dll", {
        GetLastError: { args: [], returns: FFIType.u32 },
      });
    } catch {
      kernel32 = null;
    }
  }
  if (!kernel32) return null;
  try {
    return Number(kernel32.symbols.GetLastError());
  } catch {
    return null;
  }
}

/** 当平台不支持 / 加载 DLL 失败时返回 false，调用方应如实降级（不假装成功）。 */
export function isIslandNativeAvailable(): boolean {
  return libs() !== null;
}

const ERROR_ACCESS_DENIED = 5;
const DESKTOP_READOBJECTS = 0x0001;

/**
 * 当前用户会话是否处于锁屏状态。
 *
 * 锁屏时输入桌面切到 Winlogon 安全桌面，`OpenInputDesktop` 返回 NULL 且
 * `GetLastError() == ERROR_ACCESS_DENIED`；桌面可访问时拿到句柄（随即关闭）。
 * 其他错误一律返回 `null`（未知），避免把偶发失败当成「锁屏」误导排查。
 *
 * 退出链用它记录「退出那一刻是否锁屏」——无人值守退出是否与 OS 会话事件相关，
 * 这条是唯一能在进程内采到的证据。
 */
export function isSessionLocked(): boolean | null {
  const u = user32Lib();
  if (!u) return null;
  try {
    const desk = u.symbols.OpenInputDesktop(0, false, DESKTOP_READOBJECTS);
    if (desk) {
      u.symbols.CloseDesktop(desk);
      return false;
    }
    return lastError() === ERROR_ACCESS_DENIED ? true : null;
  } catch {
    return null;
  }
}

/**
 * 给岛窗口设置 ex-style 并按岛形轮廓裁剪。
 *
 * @param hwnd  岛窗口的 HWND（`BrowserWindow.ptr`）
 * @param dock / bodyWidth / bodyHeight / progress 决定轮廓（与 webview 同一套常量）；
 *   内部按窗口 DPI 换算成物理像素（SetWindowRgn 用物理坐标，Electrobun 的
 *   setFrame 是 DIPs）。
 */
/**
 * ex-style 修补（NOACTIVATE + TOOLWINDOW、清 APPWINDOW、挂 NOREDIRECTIONBITMAP）+ SWP_FRAMECHANGED。
 *
 * `clearLayered` 只给岛窗用，做两件事：
 * 1. 清 `WS_EX_LAYERED`：Electrobun 的 `transparent: true` 会给窗口挂 LAYERED，
 *    但整条链路从不调用 `UpdateLayeredWindow`——内容是 WebView2 子窗合成的，
 *    layered 通道里只有一份「窗口创建时刻」的 alpha 快照。Windows 对 layered
 *    窗口的鼠标命中走这份快照，窗口后来从收起态 176×32 放大到展开态 440×240，
 *    快照不跟着更新，于是展开体（y>32）的点击被判定落在「快照之外」整体穿透
 *    到下层窗口——视觉全对、几何全对、唯独真实鼠标进不来（「看得见、点不到」）。
 *    实测摘掉 LAYERED 后真实点击立刻恢复。
 * 2. 挂 `WS_EX_NOREDIRECTIONBITMAP`（B30b）：B30 染色实验证明摘掉 LAYERED 后
 *    父窗口的重定向表面不再保留子窗 DComp 内容的 alpha——页面透明像素全部
 *    变成白衬底，region 与 CSS clip 之间任何缝隙（含 clip AA 边缘的半透明
 *    像素）都渲成纯白，即用户报的「边缘白线/毛刺」。宠物窗保留 LAYERED 时
 *    抠图透明一直正常，反证 per-pixel alpha 在这套框架里依赖 layered 通道。
 *    Win8+ 的正解是 NOREDIRECTIONBITMAP：窗口没有重定向表面，子窗 DComp 内容
 *    带 alpha 直通 DWM，透明恢复；且不存在 alpha 快照，命中回归窗口 region
 *    （SetWindowRgn），B28 的点击 bug 不会复发。Chromium 透明窗同款方案。
 * 宠物窗必须保留 LAYERED：B28 抠图精灵 PNG 依赖 per-pixel alpha 与桌面混合，
 * 且窗口尺寸固定不 resize，不存在快照过期问题。
 */
function patchExStyle(
  l: User32,
  h: Pointer,
  clearLayered: boolean,
  diag?: {
    before: number;
    afterWrite: number;
    afterFrame: number;
    __prev?: number;
    __err?: number;
    __err2?: number;
  },
): boolean {
  try {
    const ex = Number(l.symbols.GetWindowLongW(h, GWL_EXSTYLE));
    const next = clearLayered
      ? (ex & ~WS_EX_APPWINDOW & ~WS_EX_LAYERED) |
        WS_EX_NOREDIRECTIONBITMAP |
        WS_EX_TOOLWINDOW |
        WS_EX_NOACTIVATE
      : (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE;
    if (diag) diag.before = ex;
    // 64 位进程用 SetWindowLongPtrW（SetWindowLongW 在 64 位下是历史别名，
    // 部分窗口句柄/会话状态下写入被静默拒绝；Ptr 变体是文档指定的正确 API）。
    let prev = Number(l.symbols.SetWindowLongPtrW(h, GWL_EXSTYLE, BigInt(next)));
    if (prev === 0) {
      // Ptr 变体失败时退回 W 变体再试一次（兼容非标准宿主）。
      const errPtr = lastError();
      prev = Number(l.symbols.SetWindowLongW(h, GWL_EXSTYLE, next));
      if (diag) {
        diag.__prev = -2;
        diag.__err = errPtr ?? -1;
      }
    } else if (diag) {
      diag.__prev = prev;
    }
    if (diag) {
      diag.afterWrite = Number(l.symbols.GetWindowLongPtrW(h, GWL_EXSTYLE));
      diag.__err2 = lastError() ?? -1;
    }
    // 样式改完要 SWP_FRAMECHANGED 才会真正生效；同时确保不改位置/大小/层级。
    l.symbols.SetWindowPos(
      h,
      null as unknown as Pointer,
      0,
      0,
      0,
      0,
      SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    );
    if (diag) diag.afterFrame = Number(l.symbols.GetWindowLongPtrW(h, GWL_EXSTYLE));
    return true;
  } catch {
    if (diag) diag.afterFrame = -1;
    return false;
  }
}

/**
 * B34 岛窗 ex-style 自愈门禁：只读校验，漂移时 spawn 外部 worker 修复。
 *
 * 判据收窄到「岛是否会出现在任务栏 / Alt+Tab / 任务视图」本身：
 * TOOLWINDOW + NOACTIVATE 在位、APPWINDOW 不在位即健康。
 * B30d/B34 实测结论：应用内 SetWindowLongPtrW 写 ex-style 被系统拒绝
 * （err=87——读写正常、独立进程/跨进程/同进程跨线程写入均成功、user32
 * 代码页未被 hook，失败被收窄到「Electrobun 运行时进程内」且根因在框架
 * 内部无法修复），NOREDIRECTIONBITMAP 只能在 CreateWindowEx 时给——
 * 这两位不再作为健康判据（透明 / 白边问题已在 B30d 用「删 CSS clip-path
 * + region 硬裁」根治，不依赖它们）。
 *
 * 修复路径 = 外部 worker（window-style-worker.ts，应用自带 bun 以独立进程
 * spawn）：外部进程写入实测有效且样式落定后框架不改写（B34 实测 10min+
 * 无漂移）。in-app 的 patchExStyle 只保留给创建期尝试（无害的尽力而为），
 * 不再作为门禁的修复手段。
 */
export function ensureIslandWindowStyle(hwnd: Pointer | unknown): "ok" | "repaired" | "failed" {
  const l = libs();
  if (!l || !hwnd) return "failed";
  try {
    const h = hwnd as Pointer;
    const ex = Number(l.user32.symbols.GetWindowLongW(h, GWL_EXSTYLE));
    if (isExStyleHealthy(ex)) return "ok";
    const spawned = spawnExStyleFixWorker(h, "island", "island-style-gate");
    return spawned ? "repaired" : "failed";
  } catch {
    return "failed";
  }
}

/** 健康判据：TOOLWINDOW + NOACTIVATE 在位、APPWINDOW 不在位（B34 收窄）。 */
function isExStyleHealthy(ex: number): boolean {
  return (
    (ex & WS_EX_TOOLWINDOW) !== 0 && (ex & WS_EX_NOACTIVATE) !== 0 && (ex & WS_EX_APPWINDOW) === 0
  );
}

/** 门禁用外部修复 worker 的冷却间隔：漂移源是离散事件，冷却防 spawn 洪流。 */
const EXSTYLE_WORKER_COOLDOWN_MS = 10_000;
let lastWorkerSpawnAt = 0;

/**
 * 以独立进程 spawn ex-style 修补 worker（外部进程写入实测有效，见
 * ensureIslandWindowStyle 顶注）。hwnd 传十进制地址字符串，worker 自己
 * 读当前样式算目标（主进程不用重复维护 mask 规则）。返回是否成功启动。
 */
export function spawnExStyleFixWorker(
  hwnd: Pointer | unknown,
  mode: "island" | "pet",
  source: string,
): boolean {
  if (process.platform !== "win32" || !hwnd) return false;
  const now = Date.now();
  if (now - lastWorkerSpawnAt < EXSTYLE_WORKER_COOLDOWN_MS) return true;
  const addr = typeof hwnd === "bigint" ? hwnd.toString() : String(Number(hwnd));
  const addrNum = Number(addr);
  if (!Number.isFinite(addrNum) || addrNum <= 0) return false;
  lastWorkerSpawnAt = now;
  try {
    const proc = spawn(
      [process.execPath, join(import.meta.dir, "window-style-worker.ts"), String(addr), mode],
      { stdin: "ignore", stdout: "ignore", stderr: "ignore" },
    );
    lastStyleDiag = `worker_spawned pid=${proc.pid} hwnd=${addr} mode=${mode} source=${source}`;
    logEvent({
      level: "info",
      source: "app",
      event: "island.style_worker",
      message: "ex-style 漂移，已 spawn 外部修补 worker",
      detail: { pid: proc.pid, hwnd: String(addr), mode, source },
    });
    // 异步记退出码：失败（写入被拒 / 校验不过）在 app.log 留痕，便于排查。
    // catch 兜底：proc.exited 若 reject（如进程异常终止），避免未捕获的 unhandledRejection。
    void proc.exited
      .then((code) => {
        if (code !== 0) {
          logEvent({
            level: "warn",
            source: "app",
            event: "island.style_worker",
            message: "外部 ex-style 修补 worker 非零退出",
            detail: { code, hwnd: String(addr), mode, source },
          });
        }
      })
      .catch((e) => {
        logEvent({
          level: "warn",
          source: "app",
          event: "island.style_worker",
          message: "外部 ex-style 修补 worker 退出信号异常",
          detail: { error: String(e), hwnd: String(addr), mode, source },
        });
      });
    return true;
  } catch (e) {
    lastStyleDiag = `worker_spawn_failed ${String(e)}`;
    logEvent({
      level: "warn",
      source: "app",
      event: "island.style_worker",
      message: "外部 ex-style 修补 worker 启动失败",
      detail: { error: String(e), hwnd: String(addr), mode, source },
    });
    return false;
  }
}

/** 读取窗口当前 ex-style（诊断用；非 Windows / 加载失败 / 无句柄返回 null）。 */
export function readWindowExStyle(hwnd: Pointer | unknown): number | null {
  const l = libs();
  if (!l || !hwnd) return null;
  try {
    return Number(l.user32.symbols.GetWindowLongW(hwnd as Pointer, GWL_EXSTYLE));
  } catch {
    return null;
  }
}

/** 宠物窗门禁：同款健康判据（LAYERED 允许在位，宠物抠图依赖它），漂移 spawn worker。 */
export function ensurePetWindowStyle(hwnd: Pointer | unknown): "ok" | "repaired" | "failed" {
  const l = libs();
  if (!l || !hwnd) return "failed";
  try {
    const ex = Number(l.user32.symbols.GetWindowLongW(hwnd as Pointer, GWL_EXSTYLE));
    const healthy =
      (ex & WS_EX_TOOLWINDOW) !== 0 &&
      (ex & WS_EX_NOACTIVATE) !== 0 &&
      (ex & WS_EX_APPWINDOW) === 0;
    if (healthy) return "ok";
    return spawnExStyleFixWorker(hwnd as Pointer, "pet", "pet-style-gate") ? "repaired" : "failed";
  } catch {
    return "failed";
  }
}

/** B31 诊断：最近一次样式自愈的分阶段 ex-style 记录（供门禁日志输出）。 */
export let lastStyleDiag = "";

export function styleIslandWindow(
  hwnd: Pointer | unknown,
  dock: IslandDock,
  bodyWidth: number,
  bodyHeight: number,
  progress: number,
): boolean {
  const l = libs();
  if (!l || !hwnd) return false;
  const h = hwnd as Pointer;
  const ok = patchExStyle(l.user32, h, true);
  return applyIslandRegion(h, dock, bodyWidth, bodyHeight, progress) && ok;
}

/**
 * 系统光标位置 + 是否落在岛窗口矩形内（物理像素，`cushion` 为向外缓冲）。
 *
 * 为什么需要坐标而不只是布尔值：离开意图要按光标速度/方向分档（快速移走或
 * 明确朝岛外走 = 真离开，短延迟；沿边慢移 / 贴边停滞 = 可能又回来，保留长
 * 延迟）。坐标只在主进程每帧读一次，不引入额外轮询。
 */
export type IslandCursorState = {
  x: number;
  y: number;
  inside: boolean;
  /** 光标已在窗外时，最近一条边的外法线单位向量；在窗内为 null。 */
  outward: { x: number; y: number } | null;
};

/**
 * 把 Electrobun Screen.getCursorScreenPoint 在 macOS 返回的坐标转成
 * setFrame 同域的「左上原点逻辑坐标」。
 *
 * 实测（2026-11-24，1920×1080）：getCursorScreenPoint 返回 CoreGraphics 坐标
 * （左下原点，屏幕顶边 y=height=1080），而 Display.bounds / setFrame 用左上
 * 原点。SDK 注释声称「逻辑屏幕坐标」是错的——直接使用会让 hover 判定把光标
 * y=1064 当成远在岛窗（y=0~32）下方，inside 恒 false（点一下才有反应的根因）。
 * 换算：logicalY = bounds.height - cgY；x 两系同向左原点，不变。
 * 主屏水平排列的多屏场景同样成立；垂直排列副屏的边缘情况暂以主屏高度换算。
 */
export function cgPointToLogical(
  point: { x: number; y: number },
  bounds: { height: number; x?: number; y?: number; width?: number },
): { x: number; y: number } {
  return { x: point.x, y: bounds.height - point.y };
}

/**
 * 光标点是否落在岛窗矩形内（逻辑坐标，darwin hover 用），含向外缓冲。
 * 与 Windows 的 readCursorState 内的判定同源，但矩形来源由调用方给
 * （darwin 拿不到 user32 GetWindowRect，改用自算 frame），坐标系须与光标一致。
 * 纯函数，便于跨平台单测。
 */
export function cursorInsideFrame(
  cursor: { x: number; y: number },
  frame: { x: number; y: number; width: number; height: number },
  cushion = 2,
): { inside: boolean; outward: { x: number; y: number } | null } {
  const left = frame.x;
  const top = frame.y;
  const right = frame.x + frame.width;
  const bottom = frame.y + frame.height;
  const { x, y } = cursor;
  let best = 0;
  let ox = 0;
  let oy = 0;
  const dl = left - x;
  const dr = x - right;
  const dt = top - y;
  const db = y - bottom;
  if (dl > best) { best = dl; ox = -1; oy = 0; }
  if (dr > best) { best = dr; ox = 1; oy = 0; }
  if (dt > best) { best = dt; ox = 0; oy = -1; }
  if (db > best) { best = db; ox = 0; oy = 1; }
  const inside =
    x >= left - cushion && x <= right + cushion && y >= top - cushion && y <= bottom + cushion;
  return { inside, outward: best > 0 ? { x: ox, y: oy } : null };
}

export function readCursorState(hwnd: Pointer | unknown, cushion = 2): IslandCursorState | null {
  const l = libs();
  if (!l || !hwnd) return null;
  const h = hwnd as Pointer;
  try {
    const rect = new Int32Array(4);
    if (!l.user32.symbols.GetWindowRect(h, rect)) return null;
    const point = new Int32Array(2);
    if (!l.user32.symbols.GetCursorPos(point)) return null;
    const x = point[0]!;
    const y = point[1]!;
    const left = rect[0]!;
    const top = rect[1]!;
    const right = rect[2]!;
    const bottom = rect[3]!;
    // 最近边的外法线：取超出量最大的那条边（角落离开时按较快穿出的方向算）。
    let best = 0;
    let ox = 0;
    let oy = 0;
    const dl = left - x;
    const dr = x - right;
    const dt = top - y;
    const db = y - bottom;
    if (dl > best) {
      best = dl;
      ox = -1;
      oy = 0;
    }
    if (dr > best) {
      best = dr;
      ox = 1;
      oy = 0;
    }
    if (dt > best) {
      best = dt;
      ox = 0;
      oy = -1;
    }
    if (db > best) {
      best = db;
      ox = 0;
      oy = 1;
    }
    return {
      x,
      y,
      inside:
        x >= left - cushion && x <= right + cushion && y >= top - cushion && y <= bottom + cushion,
      outward: best > 0 ? { x: ox, y: oy } : null,
    };
  } catch {
    return null;
  }
}

const MONITOR_DEFAULTTONEAREST = 2;

/**
 * 前台窗口是否独占整个显示器（全屏 / 无边框全屏）。
 *
 * 判定用「窗口矩形 == 显示器物理矩形」：最大化的普通窗口只铺满工作区（留出任务栏），
 * 不会命中；浏览器 F11、视频播放器、游戏这些会精确覆盖显示器。
 * 自己进程的窗口一律不算（主窗口最大化不是全屏），返回 `null` 表示平台不支持。
 *
 * 桌面壁纸宿主必须显式排除：点击桌面空白处会让 `Progman`（或壁纸轮换时的
 * `WorkerW`）成为前台窗口，它的矩形恰好铺满整个显示器 —— 不排除的话会被
 * 误判成「前台全屏」，岛在点桌面的瞬间消失、切到任何普通窗口又弹回来
 * （实测 app.log 里表现为连续 island.auto_hide / island.auto_show）。
 */
export function isForegroundFullscreen(): boolean | null {
  const l = libs();
  if (!l) return null;
  try {
    const fg = l.user32.symbols.GetForegroundWindow();
    // 没有前台窗口（锁屏 / 桌面切换的瞬间）不能当成「非全屏」：锁屏期间
    // GetForegroundWindow 会在锁屏窗口与 NULL 之间来回跳，返回 false 会让
    // updateFullscreenVisibility 每 1–3 秒 hide/show 抖一次（实测 app.log 里
    // 连续 auto_hide/auto_show）。返回 null 表示「不确定，保持现状」。
    if (!fg) return null;
    // 前台是 shell 桌面（Progman）时直接不算全屏 —— GetShellWindow 是系统
    // 给出的桌面窗口句柄，比类名匹配更可靠。
    if (fg === l.user32.symbols.GetShellWindow()) return false;
    if (isDesktopHostWindow(l.user32, fg)) return false;
    const pid = new Int32Array(1);
    l.user32.symbols.GetWindowThreadProcessId(fg, pid);
    if (pid[0] === process.pid) return false;
    if (l.user32.symbols.IsIconic(fg)) return false;
    if (!l.user32.symbols.IsWindowVisible(fg)) return false;
    const monitor = l.user32.symbols.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST);
    if (!monitor) return false;
    // MONITORINFO：cbSize + rcMonitor(4) + rcWork(4) + dwFlags，共 40 字节。
    const info = new Int32Array(10);
    info[0] = 40;
    if (!l.user32.symbols.GetMonitorInfoW(monitor, info)) return false;
    const rect = new Int32Array(4);
    if (!l.user32.symbols.GetWindowRect(fg, rect)) return false;
    const tolerance = 2;
    return (
      Math.abs(rect[0]! - info[1]!) <= tolerance &&
      Math.abs(rect[1]! - info[2]!) <= tolerance &&
      Math.abs(rect[2]! - info[3]!) <= tolerance &&
      Math.abs(rect[3]! - info[4]!) <= tolerance
    );
  } catch {
    return null;
  }
}

/** 桌面壁纸宿主的窗口类名（WorkerW 出现在壁纸轮换 / 某些 Shell 替换场景）。 */
const DESKTOP_HOST_CLASSES = new Set(["Progman", "WorkerW"]);

function isDesktopHostWindow(l: User32, hwnd: Pointer | bigint | unknown): boolean {
  try {
    // 类名缓冲：256 个 UTF-16 码元足够（系统类名都很短）。
    const buf = new Uint16Array(256);
    const n = Number(l.symbols.GetClassNameW(hwnd as Pointer, buf, buf.length));
    if (n <= 0) return false;
    const name = String.fromCharCode(...buf.subarray(0, n));
    return DESKTOP_HOST_CLASSES.has(name);
  } catch {
    return false;
  }
}

/**
 * 按当前弹簧尺寸更新岛形区域（动画期间逐帧调用）。
 *
 * **试过降频，实测不行**：改成「固定最终轮廓 / 只在离散帧重设」后，Windows
 * 会把区域钉在设置那一刻的窗口矩形上 —— 窗口随后从 176×32 长到 440×240，
 * 区域不跟着长，展开后连头带的 pointerdown 都收不到（`island.diag_web`
 * 计数归零，比修之前更糟）。所以 region 必须跟着 bodyWidth/bodyHeight/
 * progress 走。
 *
 * 真正决定「看得见、点不到」的不是 region 重设频率，而是 WebView2 的内容 /
 * 输入面有没有跟上窗口放大：`island-window.ts` 每次 setFrame 后的
 * `nudgeIslandWebViewSize()` 合成 WM_SIZE 是必要触发，落位后的 setFrame
 * 重发与页面视口对账门禁是兜底（见 `webview-bounds.ts` 根因注释）。
 *
 * `SetWindowRgn` 成功时区域所有权转给系统，不能再 DeleteObject；失败才删。
 *
 * **B30d：region 是唯一的岛形裁剪，贴着轮廓硬裁**。曾有两条裁剪（region +
 * 页面 CSS clip-path）分层负责可见边与命中面，但 WebView2 背景是白，CSS clip
 * 的 AA 过渡带（0<alpha<255）全部被渲成纯白——用户看到的边缘白线/白环
 * （B30 的「毛刺」、B30b 的「白边」是同一根因的不同表现形式）。B30 曾让
 * region 外扩 2px 给 AA 带让位，结果只是把 1px 白晕放大成 2px 白环。
 * 最终方案：页面去掉一切 CSS 裁剪（stage 背景不透明铺满窗口矩形），
 * region 贴轮廓硬裁——region 外是桌面，region 内全不透明，白边物理消失。
 */
export function applyIslandRegion(
  hwnd: Pointer | unknown,
  dock: IslandDock,
  bodyWidth: number,
  bodyHeight: number,
  progress: number,
  /**
   * 逻辑 → 物理的缩放。多显示器混接时，Electrobun 按哪台显示器的 DPI 折算
   * frame 并不由我们控制：直接用「实际窗口像素宽 / 请求的逻辑宽」推出来的
   * 比例最可靠。传 null / 省略时退回窗口自身的 `GetDpiForWindow`。
   */
  scaleOverride?: number | null,
  /** 透传 SetWindowRgn 的 fRedraw。逐帧调用时恒为 true，让 DWM 连命中面一起重建。 */
  redraw?: boolean,
): boolean {
  const l = libs();
  if (!l || !hwnd) return false;
  const h = hwnd as Pointer;
  try {
    const outline = islandOutline(dock, bodyWidth, bodyHeight, progress);
    if (outline.length < 3) return false;
    const dpi = Number(l.user32.symbols.GetDpiForWindow(h)) || 96;
    const scale = scaleOverride && scaleOverride > 0 ? scaleOverride : dpi / 96;
    // 先换算物理像素（不取整），再落到 Int32 栅格（见下方 B30d 注释）。
    const phys = new Float64Array(outline.length * 2);
    for (let i = 0; i < outline.length; i += 1) {
      phys[i * 2] = outline[i]!.x * scale;
      phys[i * 2 + 1] = outline[i]!.y * scale;
    }
    // 物理像素直接落到 Int32 栅格，不再外扩。B30 时代外扩是为了把 CSS clip
    // 的 AA 过渡带让进 region；B30d 起页面不再有任何 CSS 裁剪（stage 背景
    // 不透明铺满窗口矩形，造型完全由 region 决定），半透明边界像素已不存在，
    // 外扩反而会在岛四周留一圈可见的深色环（stage 背景透出），故去掉。
    const pts = new Int32Array(outline.length * 2);
    for (let i = 0; i < outline.length; i += 1) {
      pts[i * 2] = Math.round(phys[i * 2]!);
      pts[i * 2 + 1] = Math.round(phys[i * 2 + 1]!);
    }
    const rgn = l.gdi32.symbols.CreatePolygonRgn(pts, outline.length, RGN_WINDING);
    if (!rgn) return false;
    const ok = l.user32.symbols.SetWindowRgn(h, rgn, redraw !== false) !== 0;
    if (!ok) {
      try {
        l.gdi32.symbols.DeleteObject(rgn);
      } catch {
        // ignore
      }
    }
    return ok;
  } catch {
    return false;
  }
}

/**
 * WebView2 内容 / 输入面尺寸自愈（与主窗 `nudgeWebViewResize` 同一手法）。
 *
 * Windows 上框架的 `setFrame` 只改窗口几何，WebView2 子窗的边界由容器窗口
 * 过程收到 WM_SIZE 时另行重排。岛展开动画以 60fps 连续 setFrame 时，这条
 * 链路可能停在中间某帧尺寸不再追上 —— DComp 视觉层照常渲染完整岛面，鼠标
 * 却只落在旧矩形内（「看得见、点不到」）。向容器窗合成一条 WM_SIZE（lParam
 * 携带 `GetClientRect` 的真实客户区尺寸，与系统真实 resize 等价），容器窗口
 * 过程据此把 webview 边界重新铺满客户区。
 *
 * **实测不能删**：本轮曾判断「WM_SIZE 绕开了 setFrame 路径」而移除它，结果
 * 岛窗连药丸头带的 pointerdown 都收不到（`island.diag_web` 计数归零，比修
 * 之前更糟）。它不是可省的性能补丁，而是输入面的必要触发；落位后的
 * setFrame 重发与页面视口对账门禁是它的兜底，不是替代品。幂等：子窗已
 * 同步时是零成本空操作。
 */
export function nudgeIslandWebViewSize(hwnd: Pointer | unknown): boolean {
  const l = libs();
  if (!l || !hwnd) return false;
  const h = hwnd as Pointer;
  try {
    const rect = new Int32Array(4); // left, top, right, bottom
    if (!l.user32.symbols.GetClientRect(h, rect)) return false;
    const w = rect[2]! - rect[0]!;
    const hgt = rect[3]! - rect[1]!;
    if (w <= 0 || hgt <= 0 || w > 0xffff || hgt > 0xffff) return false;
    // WM_SIZE(0x0005)，wParam=0（SIZE_RESTORED），lParam=MAKELONG(w, h)。
    // BigInt 打包避免 JS 32 位有符号移位把高位变负（与主窗 packWmSizeLParam 同因）。
    const WM_SIZE = 0x0005;
    const lParam = Number((BigInt(hgt) << 16n) | (BigInt(w) & 0xffffn));
    l.user32.symbols.SendMessageW(h, WM_SIZE, 0, lParam);
    return true;
  } catch {
    return false;
  }
}

/**
 * 用「实际窗口物理宽 / 请求的逻辑宽」推当前缩放。
 *
 * `setFrame` 是 Electrobun 的逻辑坐标，但窗口落在哪台显示器、原生层用哪份
 * DPI 折算，混接场景下不一定等于 `GetDpiForWindow`。按实际像素反推可以保证
 * `SetWindowRgn` 的裁剪永远贴合真实窗口 —— 否则区域和窗口会差一个缩放系数，
 * 表现为岛被裁掉一角或四周留出空白。取不到 / 明显异常时返回 null，退回 DPI API。
 */
export function islandFrameScale(hwnd: Pointer | unknown, logicalWidth: number): number | null {
  const l = libs();
  if (!l || !hwnd || !(logicalWidth > 0)) return null;
  try {
    const rect = new Int32Array(4);
    if (!l.user32.symbols.GetWindowRect(hwnd as Pointer, rect)) return null;
    const actual = rect[2]! - rect[0]!;
    if (!(actual > 0)) return null;
    const scale = actual / logicalWidth;
    return scale >= 0.5 && scale <= 4 ? scale : null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// 独立宠物窗（岛宠一体 B6，docs/dynamic-island-pet-design.md §2）
// 与岛同一套硬约束：passthrough 在 Windows 是空操作 → 命中区一律 SetWindowRgn；
// NOACTIVATE / TOOLWINDOW 与岛完全同款。窗口是固定的 T 形：
// 顶部全宽气泡预留带 ∪ 底部居中精灵盒。
// ---------------------------------------------------------------------------

/**
 * 系统光标位置。宠物窗拖拽循环每帧读它，不依赖 webview 事件。
 * win32：GetCursorPos，**物理像素**（消费方按 islandFrameScale 换算）。
 * darwin：Screen.getCursorScreenPoint，**Electrobun 逻辑坐标**（与
 * setFrame / workArea 同域，消费方 scale=1 直接可用）。
 */
export function readCursorPoint(): { x: number; y: number } | null {
  if (process.platform !== "win32") {
    try {
      const p = screenInputAdapter.getCursorScreenPoint();
      if (!p || !Number.isFinite(p.x) || !Number.isFinite(p.y)) return null;
      return p;
    } catch {
      return null;
    }
  }
  const l = libs();
  if (!l) return null;
  try {
    const point = new Int32Array(2);
    if (!l.user32.symbols.GetCursorPos(point)) return null;
    return { x: point[0]!, y: point[1]! };
  } catch {
    return null;
  }
}

/**
 * 物理左键是否按下（VK_LBUTTON=0x01，高位 = 按下）。null = 判不了
 * （FFI 失败），调用方自行回落旧行为。
 * 拖岛守卫用它识别「webview 丢了 pointerup」：按键物理上已松开但拖拽态还在，
 * 就是丢了 up —— 比按「光标静止 20s」精确（按住不动犹豫放哪不会被误杀）。
 * darwin：Screen.getMouseButtons 的 bit0；其余非 win32 平台维持 null（fail-open）。
 */
export function isMouseLeftDown(): boolean | null {
  if (process.platform === "darwin") {
    try {
      const buttons = screenInputAdapter.getMouseButtons();
      if (buttons == null) return null;
      return (Number(buttons) & 1) === 1;
    } catch {
      return null;
    }
  }
  if (process.platform !== "win32") return null;
  const l = libs();
  if (!l) return null;
  try {
    return (Number(l.user32.symbols.GetAsyncKeyState(0x01)) & 0x8000) !== 0;
  } catch {
    return null;
  }
}

/**
 * 宠物窗命中区域：默认 T 形并集（8 点轮廓，WINDING 填充）——
 * 顶部气泡预留带全宽可点（气泡出现时整条都该接得住），精灵盒居中贴底。
 * `bubbleBand === false` 时只留精灵盒（4 点矩形）：无气泡的预留带是桌面上的
 * 「隐形区域」，会吞掉用户的桌面右键/点击；气泡出现时再临时扩回 T 形。
 * 坐标换算与岛一致：逻辑 → 物理（实际窗口像素宽 / 请求的逻辑宽优先）。
 */
export function applyPetRegion(
  hwnd: Pointer | unknown,
  scaleOverride?: number | null,
  bubbleBand = true,
): boolean {
  const l = libs();
  if (!l || !hwnd) return false;
  const h = hwnd as Pointer;
  try {
    const size = petWinSize();
    const off = petSpriteOffset();
    const spriteRight = off.x + PET_SPRITE.w;
    const bottom = PET_RESERVE_H + PET_SPRITE.h;
    const pts2d: Array<[number, number]> = bubbleBand
      ? [
          [0, 0],
          [size.width, 0],
          [size.width, PET_RESERVE_H],
          [spriteRight, PET_RESERVE_H],
          [spriteRight, bottom],
          [off.x, bottom],
          [off.x, PET_RESERVE_H],
          [0, PET_RESERVE_H],
        ]
      : [
          [off.x, PET_RESERVE_H],
          [spriteRight, PET_RESERVE_H],
          [spriteRight, bottom],
          [off.x, bottom],
        ];
    const dpi = Number(l.user32.symbols.GetDpiForWindow(h)) || 96;
    const scale = scaleOverride && scaleOverride > 0 ? scaleOverride : dpi / 96;
    const pts = new Int32Array(pts2d.length * 2);
    for (let i = 0; i < pts2d.length; i += 1) {
      pts[i * 2] = Math.round(pts2d[i]![0] * scale);
      pts[i * 2 + 1] = Math.round(pts2d[i]![1] * scale);
    }
    const rgn = l.gdi32.symbols.CreatePolygonRgn(pts, pts2d.length, RGN_WINDING);
    if (!rgn) return false;
    const ok = l.user32.symbols.SetWindowRgn(h, rgn, true) !== 0;
    if (!ok) {
      try {
        l.gdi32.symbols.DeleteObject(rgn);
      } catch {
        // ignore
      }
    }
    return ok;
  } catch {
    return false;
  }
}

/** 宠物窗原生修饰：ex-style（NOACTIVATE / TOOLWINDOW）+ 命中区域（随气泡带开关）。 */
export function stylePetWindow(
  hwnd: Pointer | unknown,
  scaleOverride?: number | null,
  bubbleBand = true,
): boolean {
  const l = libs();
  if (!l || !hwnd) return false;
  const ok = patchExStyle(l.user32, hwnd as Pointer, false);
  return applyPetRegion(hwnd, scaleOverride, bubbleBand) && ok;
}

// ---------------------------------------------------------------------------
// 挂载文件「拖出销毁」覆盖窗（mount-drag-overlay.ts 的原生面）。
// 覆盖窗跟随光标，必须鼠标全穿透（WS_EX_TRANSPARENT）——否则它会吃掉松手时
// 落在桌面/其他窗口上的 mouseup，拖拽域永远等不到释放信号。NOACTIVATE /
// TOOLWINDOW 与岛、宠物窗同款；LAYERED 保留（固定尺寸窗 alpha 正常，宠物窗先例）。
// ---------------------------------------------------------------------------

/** 窗口矩形（物理像素；GetWindowRect 直出）。读不到时返回 null。 */
export function windowRectPhys(hwnd: Pointer | unknown): {
  left: number;
  top: number;
  right: number;
  bottom: number;
} | null {
  const l = libs();
  if (!l || !hwnd) return null;
  try {
    const rect = new Int32Array(4);
    if (!l.user32.symbols.GetWindowRect(hwnd as Pointer, rect)) return null;
    return { left: rect[0]!, top: rect[1]!, right: rect[2]!, bottom: rect[3]! };
  } catch {
    return null;
  }
}

/** 按物理像素移动窗口（不改大小 / 层级 / 激活态）。覆盖窗跟随光标用，零 DPI 换算误差。 */
export function moveWindowPhys(hwnd: Pointer | unknown, x: number, y: number): boolean {
  const l = libs();
  if (!l || !hwnd) return false;
  try {
    return (
      l.user32.symbols.SetWindowPos(
        hwnd as Pointer,
        null as unknown as Pointer,
        Math.round(x),
        Math.round(y),
        0,
        0,
        SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
      ) === true
    );
  } catch {
    return false;
  }
}

/**
 * 递归给一个 HWND 及其全部后代挂 WS_EX_TRANSPARENT（WebView2 的子窗链会自己
 * 做命中测试，顶层 HTTRANSPARENT 理论上足够，子窗也挂是双保险；跨进程写
 * ex-style 实测有效）。FindWindowExW(parent, prev, null, null) 枚举直接子窗，
 * 不需要字符串参数也就不需要 UTF-16 编码。
 */
function makeSubtreeTransparent(l: User32, h: Pointer, depth: number): void {
  if (depth > 6) return; // WebView2 子窗链实测不超过 3 层，兜底防环。
  try {
    let prev: Pointer | null = null;
    for (;;) {
      const child = l.symbols.FindWindowExW(h, prev, null, null) as Pointer | null;
      if (!child) break;
      try {
        const ex = Number(l.symbols.GetWindowLongW(child, GWL_EXSTYLE));
        if ((ex & WS_EX_TRANSPARENT) === 0) {
          l.symbols.SetWindowLongPtrW(child, GWL_EXSTYLE, BigInt(ex | WS_EX_TRANSPARENT));
        }
      } catch {
        // 子窗样式写不进去不致命：顶层穿透通常已足够。
      }
      makeSubtreeTransparent(l, child, depth + 1);
      prev = child;
    }
  } catch {
    // 枚举失败同上，不致命。
  }
}

/** 挂载拖拽覆盖窗原生修饰：穿透 + 不进任务栏 / 不抢焦点（含全部子 HWND）。 */
export function styleMountDragOverlay(hwnd: Pointer | unknown): boolean {
  const l = libs();
  if (!l || !hwnd) return false;
  const h = hwnd as Pointer;
  try {
    const ex = Number(l.user32.symbols.GetWindowLongW(h, GWL_EXSTYLE));
    const next =
      (ex & ~WS_EX_APPWINDOW) |
      WS_EX_TOOLWINDOW |
      WS_EX_NOACTIVATE |
      WS_EX_TRANSPARENT |
      WS_EX_LAYERED;
    let ok = false;
    try {
      ok = Number(l.user32.symbols.SetWindowLongPtrW(h, GWL_EXSTYLE, BigInt(next))) !== 0;
    } catch {
      ok = false;
    }
    if (!ok) {
      // Ptr 变体失败退回 W 变体（与 patchExStyle 同款兼容路径）。
      l.user32.symbols.SetWindowLongW(h, GWL_EXSTYLE, next);
    }
    l.user32.symbols.SetWindowPos(
      h,
      null as unknown as Pointer,
      0,
      0,
      0,
      0,
      SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    );
    makeSubtreeTransparent(l.user32, h, 0);
    return true;
  } catch {
    return false;
  }
}
