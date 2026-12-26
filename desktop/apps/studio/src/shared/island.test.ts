import { describe, expect, test } from "bun:test";

import {
  ISLAND_BAR,
  ISLAND_DOCK_SNAP_PX,
  ISLAND_MOTION,
  ISLAND_PANEL,
  ISLAND_SHAPE,
  ISLAND_WORLD,
  categorizeTool,
  deriveAlbum,
  deriveIslandWorld,
  dragDockPick,
  dragOffsetPct,
  displayForPoint,
  islandOutline,
  islandAnchorRect,
  islandPlacement,
  islandShapeParams,
  islandWindowSize,
  islandWanderLegMs,
  isMountDragArmed,
  MOUNT_DRAG_ARM_CUSHION,
  pickIslandWanderTarget,
  smoothstep,
} from "./island";
import { isNightAt, solarDaylight } from "./solar";

function bbox(points: Array<{ x: number; y: number }>) {
  const xs = points.map((p) => p.x);
  const ys = points.map((p) => p.y);
  return {
    left: Math.min(...xs),
    right: Math.max(...xs),
    top: Math.min(...ys),
    bottom: Math.max(...ys),
  };
}

describe("灵动岛几何（YANZHITI DESK 自有尺寸与动效）", () => {
  test("常量按本项目字号/图标体系定值，不沿用参考项目", () => {
    expect(ISLAND_BAR).toEqual({ width: 168, height: 32 });
    expect(ISLAND_PANEL).toEqual({ width: 420, height: 240 });
    expect(ISLAND_MOTION.hoverIntent).toBe(0.16);
    expect(ISLAND_MOTION.leaveDelay).toBe(0.1);
    expect(ISLAND_MOTION.leaveDelayFast).toBe(0.04);
    // 离开意图：速度档 + 法向分量档（慢速但明确朝岛外走也算真离开）。
    expect(ISLAND_MOTION.leaveSpeedThreshold).toBe(160);
    expect(ISLAND_MOTION.leaveEscapeSpeed).toBe(24);
    expect(ISLAND_MOTION.interruptProgress).toBe(0.92);
    expect(ISLAND_MOTION.swellW).toBe(1.04);
    expect(ISLAND_MOTION.swellH).toBe(1.06);
    // 展开 / 收起都走临界阻尼（不过冲），靠 settleEps 吸附收尾。
    expect(ISLAND_MOTION.openW).toEqual({ stiffness: 660, zeta: 1 });
    expect(ISLAND_MOTION.openH).toEqual({ stiffness: 660, zeta: 1 });
    expect(ISLAND_MOTION.close).toEqual({ stiffness: 660, zeta: 1 });
    expect(ISLAND_MOTION.settleEps).toEqual({ open: 2.5, close: 2 });
    // 收起 4/6/16；展开 10/12/20（面板圆角 20）
    expect(islandShapeParams(ISLAND_BAR.width, 0)).toEqual({
      flare: 4,
      flareH: 6,
      radius: 16,
    });
    expect(islandShapeParams(ISLAND_PANEL.width, 1)).toEqual({
      flare: 10,
      flareH: 12,
      radius: 20,
    });
  });

  test("窗口 = 轮廓包围盒（视觉与 SetWindowRgn 同源）", () => {
    const collapsed = islandWindowSize("top", ISLAND_BAR.width, ISLAND_BAR.height, 0);
    const expanded = islandWindowSize("top", ISLAND_PANEL.width, ISLAND_PANEL.height, 1);
    expect(collapsed).toEqual({ width: 176, height: 32 });
    expect(expanded.width).toBeCloseTo(420 + 10 * 2, 5);
    expect(expanded.height).toBe(240);

    for (const [dock, bodyW, bodyH, p] of [
      ["top", ISLAND_BAR.width, ISLAND_BAR.height, 0],
      ["top", ISLAND_PANEL.width, ISLAND_PANEL.height, 1],
      ["left", ISLAND_BAR.width, ISLAND_BAR.height, 0],
      ["right", ISLAND_PANEL.width, ISLAND_PANEL.height, 1],
    ] as const) {
      const size = islandWindowSize(dock, bodyW, bodyH, p);
      const box = bbox(islandOutline(dock, bodyW, bodyH, p));
      expect(box.left).toBeCloseTo(0, 5);
      expect(box.top).toBeCloseTo(0, 5);
      expect(box.right).toBeCloseTo(size.width, 5);
      expect(box.bottom).toBeCloseTo(size.height, 5);
    }
  });

  test("收起态：顶部肩宽 4、底部圆角 16、无多余外扩", () => {
    const pts = islandOutline("top", ISLAND_BAR.width, ISLAND_BAR.height, 0);
    const box = bbox(pts);
    // 窗口最宽行就是第 0 行（肩最外），body 左右各 4
    expect(box.right).toBeCloseTo(ISLAND_BAR.width + 4 * 2, 5);
    const atBodyTop = pts.filter((p) => p.y === 0);
    expect(Math.min(...atBodyTop.map((p) => p.x))).toBe(0);
    // body 直边落在 x=4..168（肩在 y=flareH 处收敛到 body 宽度）
    const straight = pts.filter((p) => p.y === ISLAND_SHAPE.flareHMin && p.x < 100);
    expect(Math.min(...straight.map((p) => p.x))).toBeCloseTo(4, 5);
  });

  test("停靠左右：厚度 = bodyHeight，长边 = bodyWidth + 两侧肩宽", () => {
    expect(islandWindowSize("left", 168, 32, 0)).toEqual({ width: 32, height: 176 });
    expect(islandWindowSize("right", 420, 240, 1)).toEqual({
      width: 240,
      height: 420 + 10 * 2,
    });
  });

  test("内容显现用 smoothstep，不是线性/ease-in-out", () => {
    expect(smoothstep(0.55, 0.98, 0)).toBe(0);
    expect(smoothstep(0.55, 0.98, 1)).toBe(1);
    const mid = smoothstep(0.55, 0.98, 0.765);
    expect(mid).toBeCloseTo(0.5, 5);
    expect(smoothstep(0.55, 0.98, 0.25)).toBeLessThan(0.25 / (0.98 - 0.55) + 1e-6);
  });
});

describe("B15 拖岛换位（dragDockPick / dragOffsetPct：几何纯函数）", () => {
  const WA = { x: 0, y: 0, width: 1920, height: 1040 };

  test("顶部停靠：中心在工作区中央 → 偏移 0；拖到两翼按百分比递增", () => {
    expect(dragOffsetPct("top", { x: 960, y: 20 }, WA)).toBe(0);
    // 中心右移四分之一屏 → +25%；逆变换：offset = pct/100 × wa.width。
    expect(dragOffsetPct("top", { x: 960 + 960 / 2, y: 20 }, WA)).toBeCloseTo(25, 5);
    expect(dragOffsetPct("top", { x: 960 - 960 / 2, y: 20 }, WA)).toBeCloseTo(-25, 5);
    // 超出 ±50 的位置一律夹回边界（computeFrame 还有工作区兜底钳制）。
    expect(dragOffsetPct("top", { x: -200, y: 20 }, WA)).toBe(-50);
    expect(dragOffsetPct("top", { x: 3000, y: 20 }, WA)).toBe(50);
  });

  test("左右停靠：偏移沿高度轴换算（与 computeFrame 的正变换互逆）", () => {
    expect(dragOffsetPct("left", { x: 20, y: 520 }, WA)).toBe(0);
    // 中心下移四分之一工作区高 → +25%；顶到边 → ±50 封顶。
    expect(dragOffsetPct("right", { x: 1900, y: 520 + 520 / 2 }, WA)).toBeCloseTo(25, 5);
    expect(dragOffsetPct("left", { x: 20, y: 0 }, WA)).toBe(-50);
  });

  test("停靠边选择：左右优先于顶部（top 停靠的岛中心恒在顶部阈值内）", () => {
    expect(dragDockPick({ x: 960, y: 20 }, WA)).toBe("top");
    expect(dragDockPick({ x: ISLAND_DOCK_SNAP_PX - 5, y: 20 }, WA)).toBe("left");
    expect(dragDockPick({ x: 1920 - ISLAND_DOCK_SNAP_PX + 5, y: 20 }, WA)).toBe("right");
  });

  test("吸附带回差：停靠后岛中心仍落在该边阈值内，不会立刻弹回（防抖）", () => {
    // 收起岛 ~52px 宽：贴左后中心 ≈ 26px，仍在 36px 阈值内 → 保持 left。
    const edge = { x: 26, y: 520 };
    expect(dragDockPick(edge, WA)).toBe("left");
    // 拖离阈值外才回顶部。
    expect(dragDockPick({ x: 120, y: 520 }, WA)).toBe("top");
  });

  test("跨屏拖动：按点就近选屏（包含优先，出界取中心距最近）", () => {
    const primary = {
      id: "a",
      isPrimary: true,
      workArea: { x: 0, y: 0, width: 1920, height: 1040 },
    };
    const second = { id: "b", workArea: { x: 1920, y: 0, width: 2560, height: 1440 } };
    // 空列表兜底。
    expect(displayForPoint({ x: 960, y: 20 }, [])).toBeNull();
    // 包含优先：两点各自命中所在屏。
    expect(displayForPoint({ x: 960, y: 20 }, [primary, second])?.id).toBe("a");
    expect(displayForPoint({ x: 3000, y: 700 }, [primary, second])?.id).toBe("b");
    // 拖出边界外：取工作区中心距该点最近的屏（中心距按 hypot 实算）。
    // (2400,-300)：距副屏中心(3200,720)≈1295 < 距主屏中心(960,520)≈1658 → b。
    expect(displayForPoint({ x: 2400, y: -300 }, [primary, second])?.id).toBe("b");
    // (1500,-300)：距主屏中心≈981 < 距副屏中心≈1982 → a。
    expect(displayForPoint({ x: 1500, y: -300 }, [primary, second])?.id).toBe("a");
  });
});

describe("岛贴边锚定（island-anchor-spec.md：macOS 菜单栏语义）", () => {
  // 本机（mac 外接屏 1920×990 逻辑分辨率）island.created 实测值：
  // workArea 顶部挖掉菜单栏 30pt，底部挖掉 Dock。
  const WA = { x: 0, y: 30, width: 1920, height: 960 };
  const BOUNDS = { x: 0, y: 0, width: 1920, height: 990 };
  const BAR = { width: 176, height: 32 }; // islandWindowSize("top", 168, 32, 0)

  test("A1.1 darwin+top：锚定矩形顶边 = 屏幕物理顶边，水平仍取 workArea", () => {
    const a = islandAnchorRect("darwin", "top", { bounds: BOUNDS, workArea: WA });
    expect(a.y).toBe(0);
    expect(a.x).toBe(WA.x);
    expect(a.width).toBe(WA.width);
    // 垂直范围覆盖整块屏幕（钳制基准），底边 = bounds 底边。
    expect(a.y + a.height).toBe(990);
  });

  test("A1.3 darwin+top bounds 缺失 / 异常 → 回退 workArea 锚定", () => {
    expect(islandAnchorRect("darwin", "top", { workArea: WA })).toEqual(WA);
    expect(
      islandAnchorRect("darwin", "top", {
        bounds: { x: 0, y: 0, width: 0, height: 0 },
        workArea: WA,
      }),
    ).toEqual(WA);
    expect(islandAnchorRect("darwin", "top", { bounds: null, workArea: WA })).toEqual(WA);
    expect(
      islandAnchorRect("darwin", "top", {
        bounds: { x: 0, y: 0, width: 1920, height: -5 },
        workArea: WA,
      }),
    ).toEqual(WA);
  });

  test("A1.2 darwin+left/right 与 win32/linux+top 维持 workArea 锚定（防静默退化）", () => {
    expect(islandAnchorRect("darwin", "left", { bounds: BOUNDS, workArea: WA })).toEqual(WA);
    expect(islandAnchorRect("darwin", "right", { bounds: BOUNDS, workArea: WA })).toEqual(WA);
    expect(islandAnchorRect("win32", "top", { bounds: BOUNDS, workArea: WA })).toEqual(WA);
    expect(islandAnchorRect("linux", "top", { bounds: BOUNDS, workArea: WA })).toEqual(WA);
    // windows 上即便框架给了 bounds 也一律 workArea（任务栏语义，历史行为不变）。
    expect(islandAnchorRect("win32", "left", { bounds: BOUNDS, workArea: WA })).toEqual(WA);
  });

  test("A1.1+A2 正变换：mac 顶部停靠 frame.y 贴屏幕顶边（实测机器复现：旧实现 y=30）", () => {
    const f = islandPlacement(BAR, "darwin", "top", 0, { bounds: BOUNDS, workArea: WA });
    expect(f.y).toBe(0);
    expect(f.x).toBe((1920 - 176) / 2);
    // Windows 同数据：维持 workArea 语义（任务栏在顶部的屏也照旧）。
    const w = islandPlacement(BAR, "win32", "top", 0, { bounds: BOUNDS, workArea: WA });
    expect(w.y).toBe(30);
  });

  test("A2.1 pct 偏移沿锚定宽度换算；mac top 锚定宽 = workArea 宽，历史 pct 值免迁移", () => {
    const f = islandPlacement(BAR, "darwin", "top", 25, { bounds: BOUNDS, workArea: WA });
    // offset = 25/100 × 1920 = 480；居中基准 872 不变。
    expect(f.x).toBe((1920 - 176) / 2 + 480);
    expect(f.y).toBe(0);
  });

  test("A2.2 钳制不翻转：岛比锚定区还大时夹回下界，不推出屏幕外", () => {
    const big = { width: 3000, height: 1200 };
    const f = islandPlacement(big, "darwin", "top", 0, { bounds: BOUNDS, workArea: WA });
    expect(f.x).toBe(0);
    expect(f.y).toBe(0);
    // 左右停靠同理。
    const l = islandPlacement(big, "darwin", "left", 0, { bounds: BOUNDS, workArea: WA });
    expect(l.x).toBe(0);
    expect(l.y).toBe(30);
  });

  test("A3.3 多显示器：副屏 bounds/workArea 同坐标系，锚定贴副屏自己的顶边", () => {
    const wa2 = { x: 1920, y: 30, width: 2560, height: 1387 };
    const b2 = { x: 1920, y: 0, width: 2560, height: 1440 };
    const f = islandPlacement(BAR, "darwin", "top", 0, { bounds: b2, workArea: wa2 });
    expect(f.y).toBe(0);
    expect(f.x).toBe(1920 + (2560 - 176) / 2);
  });
});

describe("挂载文件拖出销毁（isMountDragArmed：出岛武装判定）", () => {
  // 岛窗矩形（物理像素语义，主进程 GetWindowRect 直出）。
  const RECT = { left: 100, top: 0, right: 540, bottom: 240 };

  test("岛内任意位置未武装；越出矩形 cushion 外才武装", () => {
    expect(isMountDragArmed({ x: 320, y: 120 }, RECT)).toBe(false);
    expect(isMountDragArmed({ x: 100, y: 0 }, RECT)).toBe(false);
    expect(isMountDragArmed({ x: 540, y: 240 }, RECT)).toBe(false);
    // 越界 1px：在 cushion 缓冲内，不武装（贴合边缘不算拖出）。
    expect(isMountDragArmed({ x: 540 + 1, y: 120 }, RECT)).toBe(false);
    // 越出 cushion：武装。
    expect(isMountDragArmed({ x: 540 + MOUNT_DRAG_ARM_CUSHION + 1, y: 120 }, RECT)).toBe(true);
    expect(isMountDragArmed({ x: 320, y: 240 + MOUNT_DRAG_ARM_CUSHION + 1 }, RECT)).toBe(true);
    expect(isMountDragArmed({ x: 100 - MOUNT_DRAG_ARM_CUSHION - 1, y: 120 }, RECT)).toBe(true);
    expect(isMountDragArmed({ x: 320, y: -MOUNT_DRAG_ARM_CUSHION - 1 }, RECT)).toBe(true);
  });

  test("cushion 参数可覆盖默认缓冲", () => {
    expect(isMountDragArmed({ x: 540 + 8, y: 120 }, RECT, 10)).toBe(false);
    expect(isMountDragArmed({ x: 540 + 12, y: 120 }, RECT, 10)).toBe(true);
  });

  test("退化矩形（读不到窗口）按「已出岛」处理，避免永远无法武装", () => {
    expect(isMountDragArmed({ x: 320, y: 120 }, null)).toBe(true);
  });
});

describe("B33 草坡溜达（pickIslandWanderTarget / islandWanderLegMs）", () => {
  const { wanderMinDx: lo, wanderMaxDx: hi, wanderMinLegPx } = ISLAND_WORLD;

  test("位移范围守在草坡可站立区：左不出坡缘、右不撞树干/火山", () => {
    // 精灵盒 52 宽、家（身体中心 64）时占 38..90：右端 90+hi=108 < 104 树干
    // 不撞、< 114 火山不撞；左端 38+lo=24 仍在草坡多边形内（站线以下才落海）。
    expect(lo).toBeLessThan(0);
    expect(hi).toBeGreaterThan(0);
    expect(90 + hi).toBeLessThanOrEqual(108);
    expect(38 + lo).toBeGreaterThanOrEqual(24);
    // 范围要容得下最小步长，折返逻辑才有意义。
    expect(hi - lo).toBeGreaterThan(wanderMinLegPx * 2);
  });

  test("目标恒在范围内，且与当前位置至少隔 wanderMinLegPx（不原地小碎步）", () => {
    for (let i = 0; i < 300; i++) {
      const cur = lo + Math.random() * (hi - lo);
      const target = pickIslandWanderTarget(cur, Math.random());
      expect(target).toBeGreaterThanOrEqual(lo);
      expect(target).toBeLessThanOrEqual(hi);
      expect(Math.abs(target - cur)).toBeGreaterThanOrEqual(wanderMinLegPx);
    }
  });

  test("落点贴着当前位置时折返对侧端点（来回溜达，不原地打转）", () => {
    const mid = (lo + hi) / 2;
    // 恰在中点：折返判等用 cur > mid，取右端。
    expect(pickIslandWanderTarget(mid, 0.5)).toBe(hi);
    // 过中点一丝丝：贴身落点触发折返 → 左端。
    expect(pickIslandWanderTarget(mid + 1e-9, 0.5)).toBe(lo);
    // 贴边时随机落点必折返（随机点距端点 < minLeg 的概率区间全被 flip 接住）。
    expect(pickIslandWanderTarget(hi, 0.99)).toBeGreaterThanOrEqual(lo);
    expect(pickIslandWanderTarget(hi, 0.99)).toBeLessThanOrEqual(hi);
  });

  test("步长按步速换算时长；原地不动为 0", () => {
    expect(islandWanderLegMs(0, hi)).toBe(Math.round((hi / ISLAND_WORLD.wanderSpeedPxS) * 1000));
    expect(islandWanderLegMs(5, 5)).toBe(0);
  });
});

describe("岛民世界推导（deriveIslandWorld：无事件不渲染）", () => {
  const NOW = 1_000_000_000;
  function input(overrides: Partial<Parameters<typeof deriveIslandWorld>[0]> = {}) {
    return {
      agent: { running: false },
      turnCompleted: null,
      permission: null,
      server: { status: "stopped" as const },
      downloads: [],
      tasks: [],
      issues: [],
      kbDocCount: null,
      idleUnloadAt: null,
      // 默认给一段确定的白天，避免断言随运行机器的本地时区漂移。
      daylight: { sunriseAt: NOW - 3_600_000, sunsetAt: NOW + 3_600_000 },
      ...overrides,
    };
  }

  test("全空快照 = 全空世界：船/云/飞机/萤火虫都不渲染，火山熄灭、树无花、白泽平静", () => {
    expect(deriveIslandWorld(input(), NOW)).toEqual({
      pet: "calm",
      boat: null,
      rain: null,
      volcano: "off",
      flowers: 0,
      plane: null,
      fireflies: false,
      night: false,
      sky: { day: true, condition: null },
      activity: null,
    });
  });

  test("天空层：天气新鲜才给天象分类；过期/缺失只换昼夜天色（无事件不渲染）", () => {
    const base = input();
    // 无天气数据：昼夜照画，天象 null。
    expect(deriveIslandWorld(base, NOW).sky).toEqual({ day: true, condition: null });
    // 新鲜天气：天象分类来自取数适配层算好的 category。
    expect(
      deriveIslandWorld(
        { ...base, weather: { tempC: 23, code: 296, category: "rain", fetchedAt: NOW - 60_000 } },
        NOW,
      ).sky,
    ).toEqual({ day: true, condition: "rain" });
    // 过期（>2h）：视为没有数据。
    expect(
      deriveIslandWorld(
        {
          ...base,
          weather: { tempC: 23, code: 296, category: "rain", fetchedAt: NOW - 2 * 60 * 60_000 - 1 },
        },
        NOW,
      ).sky.condition,
    ).toBeNull();
    // 夜里天色翻转：night=true 时 day=false，天象分类不受昼夜影响。
    const nightInput = input({
      daylight: { sunriseAt: NOW + 3_600_000, sunsetAt: NOW - 3_600_000 },
    });
    expect(deriveIslandWorld(nightInput, NOW).night).toBe(true);
    expect(deriveIslandWorld(nightInput, NOW).sky).toEqual({ day: false, condition: null });
    expect(
      deriveIslandWorld(
        { ...nightInput, weather: { tempC: 5, code: 326, category: "snow", fetchedAt: NOW } },
        NOW,
      ).sky,
    ).toEqual({ day: false, condition: "snow" });
    // 适配层认不出的码（category=null）不渲染天象。
    expect(
      deriveIslandWorld(
        { ...base, weather: { tempC: 20, code: 114, category: null, fetchedAt: NOW } },
        NOW,
      ).sky.condition,
    ).toBeNull();
  });

  test("表情优先级：失败(惊讶) > 回合完成(开心) > 运行中(专注) > 萤火虫(睡) > 平静", () => {
    const base = input();
    expect(deriveIslandWorld({ ...base, issues: [{ id: "x" }] }, NOW).pet).toBe("surprised");
    expect(
      deriveIslandWorld(
        { ...base, turnCompleted: { at: NOW - 1000 }, agent: { running: true } },
        NOW,
      ).pet,
    ).toBe("focus");
    expect(deriveIslandWorld({ ...base, turnCompleted: { at: NOW - 1000 } }, NOW).pet).toBe(
      "happy",
    );
    expect(
      deriveIslandWorld({ ...base, idleUnloadAt: NOW - 1000, server: { status: "stopped" } }, NOW)
        .pet,
    ).toBe("sleep");
  });

  test("船帆：蓝(运行) > 绿(回合完成) > 红(失败)；三者皆无不渲染船", () => {
    const base = input();
    expect(deriveIslandWorld({ ...base, agent: { running: true } }, NOW).boat).toEqual({
      sail: "blue",
    });
    expect(
      deriveIslandWorld({ ...base, agent: { running: true }, turnCompleted: { at: NOW } }, NOW)
        .boat,
    ).toEqual({ sail: "blue" });
    expect(deriveIslandWorld({ ...base, turnCompleted: { at: NOW } }, NOW).boat).toEqual({
      sail: "green",
    });
    expect(deriveIslandWorld({ ...base, tasks: [{ status: "failed" }] }, NOW).boat).toEqual({
      sail: "red",
    });
    expect(
      deriveIslandWorld({ ...base, downloads: [{ status: "failed", percent: 40 }] }, NOW).boat,
    ).toEqual({ sail: "red" });
    expect(deriveIslandWorld(base, NOW).boat).toBeNull();
  });

  test("云雨只认 downloading 任务；水位取第一个有百分比的任务，null = 不确定雨量", () => {
    const base = input();
    expect(deriveIslandWorld(base, NOW).rain).toBeNull();
    expect(
      deriveIslandWorld(
        {
          ...base,
          downloads: [
            { status: "paused", percent: 50 },
            { status: "queued", percent: 0 },
          ],
        },
        NOW,
      ).rain,
    ).toBeNull();
    expect(
      deriveIslandWorld(
        {
          ...base,
          downloads: [
            { status: "downloading", percent: null },
            { status: "downloading", percent: 62 },
          ],
        },
        NOW,
      ).rain,
    ).toEqual({ percent: 62 });
    expect(
      deriveIslandWorld({ ...base, downloads: [{ status: "downloading", percent: null }] }, NOW)
        .rain,
    ).toEqual({ percent: null });
  });

  test("火山：错误=火、运行/启动/下载中=烟、停止=熄灭", () => {
    const base = input();
    expect(deriveIslandWorld({ ...base, server: { status: "error" } }, NOW).volcano).toBe("fire");
    expect(deriveIslandWorld({ ...base, server: { status: "running" } }, NOW).volcano).toBe(
      "smoke",
    );
    expect(deriveIslandWorld({ ...base, server: { status: "starting" } }, NOW).volcano).toBe(
      "smoke",
    );
    expect(deriveIslandWorld({ ...base, server: { status: "downloading" } }, NOW).volcano).toBe(
      "smoke",
    );
    expect(deriveIslandWorld({ ...base, server: { status: "stopped" } }, NOW).volcano).toBe("off");
  });

  test("树花：每 10 篇文档一朵，封顶 6；null/0 篇 = 光树", () => {
    const base = input();
    expect(deriveIslandWorld({ ...base, kbDocCount: null }, NOW).flowers).toBe(0);
    expect(deriveIslandWorld({ ...base, kbDocCount: 0 }, NOW).flowers).toBe(0);
    expect(deriveIslandWorld({ ...base, kbDocCount: 9 }, NOW).flowers).toBe(0);
    expect(deriveIslandWorld({ ...base, kbDocCount: 10 }, NOW).flowers).toBe(1);
    expect(deriveIslandWorld({ ...base, kbDocCount: 55 }, NOW).flowers).toBe(5);
    expect(deriveIslandWorld({ ...base, kbDocCount: 10_000 }, NOW).flowers).toBe(6);
  });

  test("萤火虫：卸载后 TTL 内 + 无运行任务 + 服务已停才出现", () => {
    const base = input();
    expect(deriveIslandWorld({ ...base, idleUnloadAt: NOW - 1000 }, NOW).fireflies).toBe(true);
    // 超过 TTL
    expect(deriveIslandWorld({ ...base, idleUnloadAt: NOW - 5 * 60_000 - 1 }, NOW).fireflies).toBe(
      false,
    );
    // Agent 又在跑
    expect(
      deriveIslandWorld({ ...base, idleUnloadAt: NOW - 1000, agent: { running: true } }, NOW)
        .fireflies,
    ).toBe(false);
    // 服务又被手动启动
    expect(
      deriveIslandWorld({ ...base, idleUnloadAt: NOW - 1000, server: { status: "running" } }, NOW)
        .fireflies,
    ).toBe(false);
  });

  test("纸飞机：有待授权就出现并带上会话 id；没有就不渲染", () => {
    const base = input();
    expect(deriveIslandWorld(base, NOW).plane).toBeNull();
    expect(deriveIslandWorld({ ...base, permission: { conversationId: 42 } }, NOW).plane).toEqual({
      conversationId: 42,
    });
    expect(deriveIslandWorld({ ...base, permission: { conversationId: null } }, NOW).plane).toEqual(
      { conversationId: null },
    );
  });

  test("宠物离家（B6 拖出）：petAway = 白泽变 null（画空窝），其余世界元素不受影响", () => {
    const base = input();
    expect(deriveIslandWorld({ ...base, petAway: true }, NOW).pet).toBeNull();
    // 离家不吞掉业务状态：Agent 运行的船照常渲染（宠物不承担通知职责）。
    expect(
      deriveIslandWorld({ ...base, petAway: true, agent: { running: true } }, NOW).boat,
    ).toEqual({ sail: "blue" });
    expect(deriveIslandWorld({ ...base, petAway: false }, NOW).pet).toBe("calm");
  });

  // --- 皮影戏（B7 §1.B）与白泽图图鉴（B7 §1.C） ---

  test("皮影戏：activity 只在 Agent 真的在跑时透传（回合结束即收摊）", () => {
    const base = input();
    const act = { category: "edit" as const, toolName: "edit_file", startedAt: NOW };
    // Agent 没跑：activity 一律为 null（事件残留也不演）。
    expect(deriveIslandWorld({ ...base, activity: act }, NOW).activity).toBeNull();
    // Agent 在跑：透传给渲染层。
    expect(
      deriveIslandWorld({ ...base, agent: { running: true }, activity: act }, NOW).activity,
    ).toEqual(act);
    // 没有事件就没有道具。
    expect(
      deriveIslandWorld({ ...base, agent: { running: true }, activity: null }, NOW).activity,
    ).toBeNull();
  });

  // --- B11 烛龙夜间层（真实日出/日落；与桌宠 TTS 22–08 已解耦） ---

  test("夜间层：日出前 / 日落后为天黑，日出到日落之间为白天", () => {
    const daylight = { sunriseAt: NOW - 3_600_000, sunsetAt: NOW + 3_600_000 };
    expect(isNightAt(daylight.sunriseAt - 1, daylight)).toBe(true);
    expect(isNightAt(daylight.sunriseAt, daylight)).toBe(false);
    expect(isNightAt(NOW, daylight)).toBe(false);
    expect(isNightAt(daylight.sunsetAt, daylight)).toBe(true);
  });

  test("无位置信息：回退固定 6:00–18:00（6 点转白天 / 18 点转天黑）", () => {
    const at = (h: number) => new Date(2026, 10, 12, h, 0, 0).getTime();
    expect(isNightAt(at(5), null)).toBe(true);
    expect(isNightAt(at(6), null)).toBe(false);
    expect(isNightAt(at(17), null)).toBe(false);
    expect(isNightAt(at(18), null)).toBe(true);
    expect(isNightAt(at(23), null)).toBe(true);
  });

  test("极昼 / 极夜：太阳不落 = 全天白天，太阳不升 = 全天黑夜", () => {
    expect(isNightAt(NOW, { sunriseAt: -Infinity, sunsetAt: Infinity })).toBe(false);
    expect(isNightAt(NOW, { sunriseAt: Infinity, sunsetAt: -Infinity })).toBe(true);
  });

  test("真实日出/日落随季节变化（上海：11 月天黑比 6 月早约 2 小时）", () => {
    const at = (month: number) => new Date(2026, month, 12, 12, 0, 0).getTime();
    const nov = solarDaylight(at(10), 31.2304, 121.4737)!;
    const jun = solarDaylight(at(5), 31.2304, 121.4737)!;
    expect(nov.sunsetAt - nov.sunriseAt).toBeLessThan(jun.sunsetAt - jun.sunriseAt);
    // 比当日钟点（UTC+8），不比绝对 epoch（11 月的时间戳当然晚于 6 月）。
    const shanghaiHour = (ms: number) => new Date(ms + 8 * 3_600_000).getUTCHours();
    expect(shanghaiHour(nov.sunsetAt)).toBeLessThan(shanghaiHour(jun.sunsetAt));
    expect(shanghaiHour(nov.sunriseAt)).toBeGreaterThan(shanghaiHour(jun.sunriseAt));
  });

  test("夜间层（B11）：天黑没活儿 → 白泽打盹值守；天黑跑任务 → 照常专注（瞑为夜，有活儿睁眼）", () => {
    const base = input();
    const nightDaylight = { sunriseAt: NOW + 3_600_000, sunsetAt: NOW - 3_600_000 };
    // 天黑空 world：表情兜底睡（calm → sleep），夜间标记打开。
    const night = deriveIslandWorld({ ...base, daylight: nightDaylight }, NOW);
    expect(night.night).toBe(true);
    expect(night.pet).toBe("sleep");
    // 天黑有活儿：专注优先于夜间兜底睡。
    const nightBusy = deriveIslandWorld(
      { ...base, daylight: nightDaylight, agent: { running: true } },
      NOW,
    );
    expect(nightBusy.pet).toBe("focus");
    expect(nightBusy.night).toBe(true);
    // 天黑出事：惊讶优先（失败 > 夜间睡）。
    const nightFailed = deriveIslandWorld(
      { ...base, daylight: nightDaylight, issues: [{ id: "x" }] },
      NOW,
    );
    expect(nightFailed.pet).toBe("surprised");
    // 白天：夜间层不渲染，白泽平静；daylight 缺省走 6–18 兜底。
    expect(deriveIslandWorld(base, NOW).night).toBe(false);
    expect(typeof deriveIslandWorld({ ...base, daylight: null }, NOW).pet).toBe("string");
    // 萤火虫（空闲卸载）与夜间兜底同给睡——互不冲突。
    expect(
      deriveIslandWorld({ ...base, daylight: nightDaylight, idleUnloadAt: NOW - 1000 }, NOW).pet,
    ).toBe("sleep");
  });

  test("categorizeTool：设计稿 §1.B 的五类分镜各归其位；认不出的不演", () => {
    expect(categorizeTool("edit_file")).toBe("edit");
    expect(categorizeTool("write_file")).toBe("edit");
    expect(categorizeTool("browser_action")).toBe("browse");
    expect(categorizeTool("grep")).toBe("search");
    expect(categorizeTool("read_file")).toBe("search");
    expect(categorizeTool("kb_search")).toBe("search");
    expect(categorizeTool("task")).toBe("task");
    expect(categorizeTool("download_model")).toBe("download");
    // 保守匹配：bash / think / 交互类不发明动作。
    expect(categorizeTool("bash")).toBeNull();
    expect(categorizeTool("think")).toBeNull();
    expect(categorizeTool("")).toBeNull();
  });

  test("白泽图：本尊页永远解锁；其余页只随真实成果解锁", () => {
    const empty = deriveAlbum({ kbDocs: 0, successTurns: 0, serverIgnited: false });
    expect(empty.map((p) => p.id)).toEqual(["baize", "jingwei", "kunpeng", "bifang"]);
    expect(empty.map((p) => p.unlocked)).toEqual([true, false, false, false]);
    // 精卫页：知识库第一篇文档。
    expect(deriveAlbum({ kbDocs: 1, successTurns: 0, serverIgnited: false })[1]!.unlocked).toBe(
      true,
    );
    // 鲲鹏页：成功回合达到 ISLAND_WORLD.albumSuccessTurns 线。
    expect(deriveAlbum({ kbDocs: 0, successTurns: 9, serverIgnited: false })[2]!.unlocked).toBe(
      false,
    );
    expect(deriveAlbum({ kbDocs: 0, successTurns: 10, serverIgnited: false })[2]!.unlocked).toBe(
      true,
    );
    // 毕方页：真实点火旗标。
    expect(deriveAlbum({ kbDocs: 0, successTurns: 0, serverIgnited: true })[3]!.unlocked).toBe(
      true,
    );
    // 统计缺失（null）一律按 0 处理，不误解锁。
    expect(
      deriveAlbum({ kbDocs: null, successTurns: null, serverIgnited: false })[1]!.unlocked,
    ).toBe(false);
    expect(
      deriveAlbum({ kbDocs: null, successTurns: null, serverIgnited: false })[2]!.unlocked,
    ).toBe(false);
  });
});
