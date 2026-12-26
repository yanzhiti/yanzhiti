/**
 * macOS 拖拽光标支持回归。
 *
 * 背景：island-native 的 readCursorPoint / isMouseLeftDown 此前是 Windows
 * 专属 user32 FFI，非 win32 一律 null —— macOS 上岛拖不动（islandDragStep
 * 每帧拿不到光标）、宠物拖不出来（releasePetFromIsland no_cursor 直接失败）。
 * 修复：darwin 走 Electrobun Screen 的跨平台 API（逻辑屏幕坐标，与
 * setFrame / workArea 同域）。真实 Screen 依赖原生 FFI，测试经
 * screenInputAdapter 注入替身。
 * 规范见 .trae/specs/macos-drag-cursor-support/spec.md。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import {
  ISLAND_DARWIN_LEVEL,
  ensureWindowAboveMenuBar,
  isMouseLeftDown,
  islandDarwinLevelTarget,
  menuBarRaiseDiag,
  pickIslandCGWindow,
  readCursorPoint,
  screenInputAdapter,
  shouldRunIslandBorderless,
  shouldRunIslandMenuBarRaise,
  shouldNativeReframeForTopDock,
  shouldBuildIslandBorderless,
  cursorInsideFrame,
  cgPointToLogical,
} from "./island-native";

/** 测试机是 macOS 才跑 darwin 分支用例（Windows CI 上跳过，回归保护靠 typecheck）。 */
const describeDarwin = process.platform === "darwin" ? describe : describe.skip;

const origAdapter = {
  getCursorScreenPoint: screenInputAdapter.getCursorScreenPoint,
  getMouseButtons: screenInputAdapter.getMouseButtons,
};

beforeEach(() => {
  screenInputAdapter.getCursorScreenPoint = origAdapter.getCursorScreenPoint;
  screenInputAdapter.getMouseButtons = origAdapter.getMouseButtons;
});

describeDarwin("readCursorPoint（darwin）", () => {
  test("透传 Screen 逻辑坐标", () => {
    screenInputAdapter.getCursorScreenPoint = () => ({ x: 512, y: 384 });
    expect(readCursorPoint()).toEqual({ x: 512, y: 384 });
  });

  test("Screen 返回非有限值：null 不抛错", () => {
    screenInputAdapter.getCursorScreenPoint = () => ({
      x: Number.NaN,
      y: Number.NaN,
    });
    expect(readCursorPoint()).toBeNull();
  });

  test("Screen 抛错：null 不抛错", () => {
    screenInputAdapter.getCursorScreenPoint = () => {
      throw new Error("no ffi");
    };
    expect(() => readCursorPoint()).not.toThrow();
    expect(readCursorPoint()).toBeNull();
  });
});

describeDarwin("isMouseLeftDown（darwin）", () => {
  test("bit0 置位：左键按下", () => {
    screenInputAdapter.getMouseButtons = () => 1n;
    expect(isMouseLeftDown()).toBe(true);
  });

  test("bit0 清零：左键未按下（其余按键不影响）", () => {
    screenInputAdapter.getMouseButtons = () => 2n;
    expect(isMouseLeftDown()).toBe(false);
    screenInputAdapter.getMouseButtons = () => 3n;
    expect(isMouseLeftDown()).toBe(true);
  });

  test("Screen 抛错：null（fail-open，不误判松手）", () => {
    screenInputAdapter.getMouseButtons = () => {
      throw new Error("no ffi");
    };
    expect(isMouseLeftDown()).toBeNull();
  });
});

describe("islandDarwinLevelTarget（darwin 窗口层级决策，规范 §A5）", () => {
  test("常量：NSStatusWindowLevel=25，高于菜单栏 MainMenu=24", () => {
    expect(ISLAND_DARWIN_LEVEL).toBe(25);
    expect(ISLAND_DARWIN_LEVEL).toBeGreaterThan(24);
  });

  test("响应 setLevel:（NSWindow）→ 直接 self", () => {
    expect(islandDarwinLevelTarget({ setLevel: true, window: true })).toBe("self");
    expect(islandDarwinLevelTarget({ setLevel: true, window: false })).toBe("self");
  });

  test("不响应 setLevel: 但响应 window（NSView）→ via-window", () => {
    expect(islandDarwinLevelTarget({ setLevel: false, window: true })).toBe("via-window");
  });

  test("两个选择器都不响应 → null（fail-open，绝不崩进程）", () => {
    expect(islandDarwinLevelTarget({ setLevel: false, window: false })).toBeNull();
  });
});

describeDarwin("ensureWindowAboveMenuBar（darwin 真实 FFI，守卫路径）", () => {
  test("frame 无效：null 不抛错，绝不触碰 objc，诊断记录 guard", () => {
    expect(ensureWindowAboveMenuBar({ x: 0, y: 0, width: 0, height: 0 })).toBeNull();
    expect(menuBarRaiseDiag.stage).toBe("guard");
    expect(ensureWindowAboveMenuBar({ x: Number.NaN, y: 0, width: 176, height: 32 })).toBeNull();
    expect(menuBarRaiseDiag.stage).toBe("guard");
  });
  test("非 darwin 平台：诊断记录 platform", () => {
    if (process.platform === "darwin") return;
    expect(ensureWindowAboveMenuBar({ x: 0, y: 0, width: 176, height: 32 })).toBeNull();
    expect(menuBarRaiseDiag.stage).toBe("platform");
  });
});

describe("pickIslandCGWindow（规范 §A5.3.1：CGWindowList 安全匹配）", () => {
  const FRAME = { x: 872, y: 0, width: 176, height: 32 };
  const entries = (arr: Array<{ n: number; pid: number } & Partial<Record<"x" | "y" | "w" | "h", number>>>) =>
    arr.map((e) => ({
      number: e.n,
      pid: e.pid,
      x: e.x ?? FRAME.x,
      y: e.y ?? FRAME.y,
      width: e.w ?? FRAME.width,
      height: e.h ?? FRAME.height,
    }));

  test("pid + frame 精确命中 → 返回该 CGWindowID", () => {
    const hit = pickIslandCGWindow(entries([{ n: 11, pid: 99 }, { n: 22, pid: 7191 }]), 7191, FRAME);
    expect(hit).toBe(22);
  });

  test("frame 容差 ≤2pt 命中（CGWindow 取整差异）", () => {
    const hit = pickIslandCGWindow(
      [{ number: 33, pid: 7191, x: 873, y: 1, width: 175, height: 31 }],
      7191,
      FRAME,
    );
    expect(hit).toBe(33);
  });

  test("frame 差 >2pt：不命中（防误伤主窗/宠物窗）", () => {
    expect(
      pickIslandCGWindow([{ number: 44, pid: 7191, x: 872, y: 6, width: 176, height: 32 }], 7191, FRAME),
    ).toBeNull();
  });

  test("pid 不符：不命中（其他应用的窗口）", () => {
    expect(pickIslandCGWindow(entries([{ n: 55, pid: 4242 }]), 7191, FRAME)).toBeNull();
  });

  test("多条命中取第一条（稳定序）", () => {
    expect(
      pickIslandCGWindow(entries([{ n: 66, pid: 7191 }, { n: 77, pid: 7191 }]), 7191, FRAME),
    ).toBe(66);
  });

  test("y 轴放宽（§A5.7 AppKit 钳制位移）：y=30 命中 y=0 期望", () => {
    const hit = pickIslandCGWindow(
      [{ number: 88, pid: 7191, x: 872, y: 30, width: 176, height: 32 }],
      7191,
      FRAME,
      48,
    );
    expect(hit).toBe(88);
  });

  test("y 放宽不松动 x/宽高：宽差 >2pt 仍不命中", () => {
    expect(
      pickIslandCGWindow(
        [{ number: 99, pid: 7191, x: 872, y: 30, width: 190, height: 32 }],
        7191,
        FRAME,
        48,
      ),
    ).toBeNull();
  });
});

describe("shouldRunIslandBorderless（实测开关：默认保留解钳制逻辑）", () => {
  test("默认未设开关 → 执行 borderless 解钳制（行为不变）", () => {
    expect(shouldRunIslandBorderless({})).toBe(true);
  });
  test("设了跳过开关 → 不执行 borderless 解钳制（实测绕开崩溃点）", () => {
    expect(shouldRunIslandBorderless({ YANZHITI_ISLAND_SKIP_BORDERLESS: "1" })).toBe(false);
  });
});

describe("shouldRunIslandMenuBarRaise（总开关：默认执行升层）", () => {
  test("默认 → 执行升层链路（行为不变）", () => {
    expect(shouldRunIslandMenuBarRaise({})).toBe(true);
  });
  test("值为 raise → 升层整段空转（实测未抬层级落点）", () => {
    expect(shouldRunIslandMenuBarRaise({ YANZHITI_ISLAND_SKIP_BORDERLESS: "raise" })).toBe(false);
  });
  test("值为 1 → borderless 跳过但升层仍执行", () => {
    expect(shouldRunIslandMenuBarRaise({ YANZHITI_ISLAND_SKIP_BORDERLESS: "1" })).toBe(true);
  });
  test("值为 borderless → 升层也跳过（纯原生路径）", () => {
    expect(shouldRunIslandMenuBarRaise({ YANZHITI_ISLAND_SKIP_BORDERLESS: "borderless" })).toBe(false);
  });
});

describe("shouldNativeReframeForTopDock（原生重发 setFrame 贴顶：默认关）", () => {
  test("默认 → 不启用（行为不变，避免影响现网）", () => {
    expect(shouldNativeReframeForTopDock({})).toBe(false);
  });
  test("设 reframe → 启用（实测原生 setFrame 能否贴顶）", () => {
    expect(shouldNativeReframeForTopDock({ YANZHITI_ISLAND_SKIP_BORDERLESS: "reframe" })).toBe(true);
  });
  test("设 borderless → 也重发（配合 borderless 建窗）", () => {
    expect(shouldNativeReframeForTopDock({ YANZHITI_ISLAND_SKIP_BORDERLESS: "borderless" })).toBe(true);
  });
});

describe("shouldBuildIslandBorderless（borderless 建窗：默认关）", () => {
  test("默认 → 保持现有 styleMask（行为不变）", () => {
    expect(shouldBuildIslandBorderless({})).toBe(false);
  });
  test("设 borderless → 启用（实测 borderless 能否贴顶）", () => {
    expect(shouldBuildIslandBorderless({ YANZHITI_ISLAND_SKIP_BORDERLESS: "borderless" })).toBe(true);
  });
});

describe("cursorInsideFrame（darwin hover：光标是否落在岛窗逻辑 frame 内）", () => {
  const FRAME = { x: 814, y: 0, width: 176, height: 32 };
  test("光标在岛内 → inside=true，outward=null", () => {
    const s = cursorInsideFrame({ x: 900, y: 16 }, FRAME);
    expect(s.inside).toBe(true);
    expect(s.outward).toBeNull();
  });
  test("光标在岛外左侧 → inside=false，外法线指向左", () => {
    const s = cursorInsideFrame({ x: 800, y: 16 }, FRAME);
    expect(s.inside).toBe(false);
    expect(s.outward).toEqual({ x: -1, y: 0 });
  });
  test("光标在岛外上方 → inside=false，外法线指向上", () => {
    const s = cursorInsideFrame({ x: 900, y: -5 }, FRAME);
    expect(s.inside).toBe(false);
    expect(s.outward).toEqual({ x: 0, y: -1 });
  });
  test("cushion 缓冲：边缘外 2pt 内仍算 inside（防抖）", () => {
    expect(cursorInsideFrame({ x: 991, y: 16 }, FRAME, 2).inside).toBe(true);
    expect(cursorInsideFrame({ x: 995, y: 16 }, FRAME, 2).inside).toBe(false);
  });
});

describe("cgPointToLogical（darwin 光标坐标：CG 左下原点 → Electrobun 左上原点）", () => {
  const BOUNDS = { x: 0, y: 0, width: 1920, height: 1080 };
  test("CG y=1064（屏幕高 1080）→ 逻辑 y=16，与 setFrame 同域", () => {
    expect(cgPointToLogical({ x: 902, y: 1064 }, BOUNDS)).toEqual({ x: 902, y: 16 });
  });
  test("CG y=1080（屏幕顶边）→ 逻辑 y=0", () => {
    expect(cgPointToLogical({ x: 100, y: 1080 }, BOUNDS)).toEqual({ x: 100, y: 0 });
  });
  test("CG y=580（屏幕中部）→ 逻辑 y=500", () => {
    expect(cgPointToLogical({ x: 300, y: 580 }, BOUNDS)).toEqual({ x: 300, y: 500 });
  });
  test("带原点的副屏 bounds（x/y 非零）也要正确换算", () => {
    expect(cgPointToLogical({ x: 2000, y: 500 }, { x: 1920, y: 0, width: 1920, height: 1080 })).toEqual({ x: 2000, y: 580 });
  });
});
