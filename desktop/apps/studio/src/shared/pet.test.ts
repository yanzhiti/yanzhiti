import { describe, expect, test } from "bun:test";

import {
  PET_CHEER_MS,
  PET_HOME_RADIUS,
  PET_NIGHT,
  PET_RESERVE_H,
  PET_SPRITE,
  PET_TTS,
  PET_WANDER,
  PET_WIN_W,
  TURN_COMPLETED_LINES,
  computePetBounds,
  cursorNearIsland,
  distanceToRect,
  dragFrame,
  isPetQuietHour,
  makePetState,
  nightWeights,
  resolvePetUiState,
  petSpriteCenter,
  petSpriteOffset,
  petWinSize,
  pickPetDisplay,
  pickTurnCompletedLine,
  pickWalkTarget,
  pickWanderBehavior,
  wanderDurationMs,
  type PetBehavior,
} from "./pet";

const WORK_AREA = { x: 0, y: 0, width: 1920, height: 1040 };

describe("宠物窗固定窗口模型（shared/pet.ts，Loomy 同款纯几何）", () => {
  test("窗口尺寸恒定：宽 = PET_WIN_W，高 = 气泡预留 + 精灵高", () => {
    expect(petWinSize()).toEqual({
      width: PET_WIN_W,
      height: PET_RESERVE_H + PET_SPRITE.h,
    });
  });

  test("精灵盒水平居中、垂直贴底（y 偏移 = 气泡预留高）", () => {
    const off = petSpriteOffset();
    expect(off.x).toBe(Math.round((PET_WIN_W - PET_SPRITE.w) / 2));
    expect(off.y).toBe(PET_RESERVE_H);
  });

  test("computePetBounds：保存位置夹在工作区内（精灵可见，预留区可出屏）", () => {
    // 正常位置：窗口左上角 = 精灵左上角 - 偏移。
    const off = petSpriteOffset();
    const sprite = { x: 500, y: 400 };
    expect(computePetBounds({ workArea: WORK_AREA, savedSprite: sprite })).toEqual({
      x: sprite.x - off.x,
      y: sprite.y - off.y,
    });
    // 保存点越界：夹回工作区边缘。
    const clamped = computePetBounds({
      workArea: WORK_AREA,
      savedSprite: { x: -999, y: 99_999 },
    });
    expect(clamped.x).toBeGreaterThanOrEqual(WORK_AREA.x - off.x);
    expect(clamped.y).toBeLessThanOrEqual(WORK_AREA.y + WORK_AREA.height - PET_SPRITE.h - off.y);
  });

  test("computePetBounds：无保存位置落到右下角（留边距）", () => {
    const bounds = computePetBounds({ workArea: WORK_AREA, savedSprite: null });
    const off = petSpriteOffset();
    const sx = bounds.x + off.x;
    const sy = bounds.y + off.y;
    expect(sx).toBe(WORK_AREA.width - PET_SPRITE.w - 24);
    expect(sy).toBe(WORK_AREA.height - PET_SPRITE.h - 24);
  });

  test("distanceToRect：内部为 0，外侧为最近边距离", () => {
    const rect = { x: 10, y: 10, width: 100, height: 50 };
    expect(distanceToRect({ x: 50, y: 30 }, rect)).toBe(0);
    expect(distanceToRect({ x: 5, y: 30 }, rect)).toBe(5);
    expect(distanceToRect({ x: 0, y: 0 }, rect)).toBe(Math.hypot(10, 10));
  });

  test("拖回命中：光标与岛 frame 距离 ≤ 半径；岛未创建（null）永不命中", () => {
    const island = { x: 800, y: 0, width: 420, height: 140 };
    // 岛内
    expect(cursorNearIsland({ x: 900, y: 60 }, island)).toBe(true);
    // 边缘外恰好半径内
    expect(cursorNearIsland({ x: 800 - PET_HOME_RADIUS, y: 60 }, island)).toBe(true);
    // 半径外
    expect(cursorNearIsland({ x: 800 - PET_HOME_RADIUS - 1, y: 60 }, island)).toBe(false);
    // 岛不存在
    expect(cursorNearIsland({ x: 900, y: 60 }, null)).toBe(false);
  });

  test("回岛判定必须用精灵中心（逻辑域）：物理光标在 DPI 缩放机器上永久错位", () => {
    // 200% 缩放实机场景（B22）：岛在顶部（逻辑 frame），用户把宠物拖到岛心松手。
    // 精灵左上角 = dragLogicalSprite 的值域（窗口 frame + petSpriteOffset）。
    const island = { x: 632, y: 0, width: 176, height: 32 };
    const islandCenter = { x: 632 + 88, y: 16 };
    const spriteTopLeft = {
      x: islandCenter.x - PET_SPRITE.w / 2,
      y: islandCenter.y - PET_SPRITE.h / 2,
    };
    // 精灵中心（逻辑域）还原出岛心 → 命中。
    expect(petSpriteCenter(spriteTopLeft)).toEqual(islandCenter);
    expect(cursorNearIsland(petSpriteCenter(spriteTopLeft), island, PET_HOME_RADIUS)).toBe(true);
    // 同一位置的系统光标（GetCursorPos，物理像素 = 逻辑 × 2）直接比逻辑岛 frame
    // → dx ≈ 700+，永不命中——这就是"拖到岛上回不了家"的根因，判定输入必须
    // 是精灵中心而非物理光标。
    const cursorPhysical = { x: islandCenter.x * 2, y: islandCenter.y * 2 };
    expect(cursorNearIsland(cursorPhysical, island, PET_HOME_RADIUS)).toBe(false);
  });

  test("dragFrame：精灵左上角（逻辑坐标）被钉住且夹在工作区内", () => {
    const frame = dragFrame({
      spriteTopLeft: { x: 100, y: 100 },
      workArea: WORK_AREA,
    });
    expect(frame.width).toBe(PET_WIN_W);
    expect(frame.height).toBe(PET_RESERVE_H + PET_SPRITE.h);
    // 精灵左上角 = 入参原样（在工作区内时不夹取）。
    const off = petSpriteOffset();
    expect(frame.x + off.x).toBe(100);
    expect(frame.y + off.y).toBe(100);
    // 极端拖出屏幕也不丢精灵。
    const corner = dragFrame({
      spriteTopLeft: { x: -500, y: -500 },
      workArea: WORK_AREA,
    });
    expect(corner.x + off.x).toBe(WORK_AREA.x);
    expect(corner.y + off.y).toBe(WORK_AREA.y);
  });

  test("pickPetDisplay：无参考点取主显示器；有点取最近；空列表为 null", () => {
    const primary = { workArea: { ...WORK_AREA }, isPrimary: true };
    const secondary = { workArea: { x: 1920, y: 0, width: 1920, height: 1040 } };
    expect(pickPetDisplay([primary, secondary], null)).toBe(primary);
    expect(pickPetDisplay([secondary, primary], null)).toBe(primary);
    expect(pickPetDisplay([primary, secondary], { x: 3000, y: 500 })).toBe(secondary);
    expect(pickPetDisplay([], null)).toBeNull();
  });
});

describe("语音开口 B8（shared/pet.ts 纯逻辑）", () => {
  test("isPetQuietHour：22–08 点静音，跨午夜两侧都算深夜", () => {
    expect(isPetQuietHour(22)).toBe(true);
    expect(isPetQuietHour(23.9)).toBe(true);
    expect(isPetQuietHour(0)).toBe(true);
    expect(isPetQuietHour(7)).toBe(true);
    expect(isPetQuietHour(8)).toBe(false);
    expect(isPetQuietHour(12)).toBe(false);
    expect(isPetQuietHour(21)).toBe(false);
    expect(isPetQuietHour(NaN)).toBe(false);
  });

  test("pickTurnCompletedLine：带标题填 {title}，空标题换无标题句式", () => {
    const line = pickTurnCompletedLine("修登录页", 0);
    expect(line).toContain("修登录页");
    expect(line).not.toContain("{title}");
    // roll=0 取第一条带标题话术；空标题走无标题句式集。
    expect(pickTurnCompletedLine("修登录页", 0)).toBe(
      TURN_COMPLETED_LINES[0]!.replaceAll("{title}", "修登录页"),
    );
    expect(pickTurnCompletedLine(null, 0)).not.toContain("{title}");
    expect(pickTurnCompletedLine("  ", 0)).not.toContain("{title}");
  });

  test("pickTurnCompletedLine：超长标题截 24 字符加省略号，不确定 roll 也稳定", () => {
    const long = "这是一个非常非常非常长的会话标题用来测试截断逻辑是否正确无误";
    const line = pickTurnCompletedLine(long, 0);
    expect(line).toContain("…");
    // 标题尾部被截掉（24 字符上限），省略号补位。
    expect(line).not.toContain("逻辑是否正确无误");
    // 同一 roll 结果确定（可复现）。
    expect(pickTurnCompletedLine(long, 0.5)).toBe(pickTurnCompletedLine(long, 0.5));
  });

  test("PET_TTS 常量：默认关、合成 1.8s 超时、深夜 22–08", () => {
    expect(PET_TTS.synthesizeTimeoutMs).toBe(1800);
    expect(PET_TTS.quietFromHour).toBe(22);
    expect(PET_TTS.quietToHour).toBe(8);
    expect(PET_TTS.islandBubbleMs).toBeGreaterThan(0);
  });
});

describe("闲逛行为集 B9（shared/pet.ts 纯调度）", () => {
  const ALL: PetBehavior[] = [
    "idle",
    "walk",
    "look",
    "chase",
    "stretch",
    "tail",
    "hop",
    "roll",
    "yawn",
    "sniff",
    "dig",
    "turn",
    "sneeze",
  ];

  test("pickWanderBehavior：绝不与上一个重复（连续两次同一动作 = 卡带）", () => {
    for (const prev of ALL) {
      for (let i = 0; i < 400; i++) {
        expect(pickWanderBehavior(prev, i / 400)).not.toBe(prev);
      }
      expect(pickWanderBehavior(prev, 0.999999)).not.toBe(prev);
    }
  });

  test("pickWanderBehavior：每个行为都可达（除 prev 外全池覆盖）", () => {
    const reachable = new Set<PetBehavior>();
    for (let i = 0; i < 2000; i++) {
      reachable.add(pickWanderBehavior(null, i / 2000));
    }
    for (const b of ALL) expect(reachable.has(b)).toBe(true);
  });

  test("pickWanderBehavior：roll 越界被夹取，结果确定可复现", () => {
    expect(pickWanderBehavior(null, -1)).toBe(pickWanderBehavior(null, 0));
    expect(pickWanderBehavior(null, 5)).toBe(pickWanderBehavior(null, 0.999999));
  });

  test("wanderDurationMs：chase 固定全程，其余落在 [min,max)", () => {
    expect(wanderDurationMs("chase", 0)).toBe(PET_WANDER.chaseMs);
    expect(wanderDurationMs("chase", 0.99)).toBe(PET_WANDER.chaseMs);
    for (const b of ALL) {
      if (b === "chase") continue;
      const lo = wanderDurationMs(b, 0);
      const hi = wanderDurationMs(b, 1);
      expect(lo).toBe(PET_WANDER.minMs);
      expect(hi).toBe(PET_WANDER.maxMs);
      expect(wanderDurationMs(b, 0.5)).toBeGreaterThanOrEqual(PET_WANDER.minMs);
      expect(wanderDurationMs(b, 0.5)).toBeLessThanOrEqual(PET_WANDER.maxMs);
    }
  });

  test("pickWalkTarget：走到哪侧就折返另一侧（折返散步，不走单边）", () => {
    expect(pickWalkTarget(15, 0.9, 0.5)).toBeLessThan(0);
    expect(pickWalkTarget(-15, 0.9, 0.5)).toBeGreaterThan(0);
    // 居中时随机起步：两个方向都可能，但一定有方向。
    const fromCenter = pickWalkTarget(0, 0.2, 0.5);
    expect(Math.abs(fromCenter)).toBeGreaterThan(0);
  });

  test("pickWalkTarget：摆幅不超 walkSwing——白泽身体始终在精灵盒（命中区）内", () => {
    for (let i = 0; i < 200; i++) {
      const t = pickWalkTarget(i % 2 === 0 ? 12 : -12, i / 200, (i * 7) / 200);
      expect(Math.abs(t)).toBeLessThanOrEqual(PET_WANDER.walkSwing);
      expect(Number.isInteger(t)).toBe(true);
    }
    // 常量级安全断言：摆幅上限由精灵盒几何推出（身体半宽 26 + 描边余量）。
    expect(PET_WANDER.walkSwing).toBeLessThanOrEqual((PET_SPRITE.w - 52) / 2);
  });

  test("B9.7 rollSwayDeg：旋转类动作头顶横移不越精灵盒（看得到就点得到的角度版）", () => {
    // 旋转以底部中心为轴：头顶（距轴 96px）横移 = 96·sin(θ)。
    // 头部轮廓半宽 22（鬃环），要求 96·sin(θ) + 22 ≤ 精灵盒半宽 48。
    const deg = (PET_WANDER.rollSwayDeg * Math.PI) / 180;
    const headShift = (PET_SPRITE.h - 8) * Math.sin(deg); // 轴在 y=100，头顶 y=4
    expect(headShift + 22).toBeLessThanOrEqual(PET_SPRITE.w / 2);
    // 与散步摆幅同一数量级的余量校验（防止以后悄悄调大）。
    expect(PET_WANDER.rollSwayDeg).toBeLessThanOrEqual(12);
  });

  test("B9.8 PET_CHEER_MS：庆祝时长为正且短（临时态，不该赖着不走）", () => {
    expect(PET_CHEER_MS).toBeGreaterThan(0);
    expect(PET_CHEER_MS).toBeLessThan(10_000);
  });

  test("B9.9 sneezeAfterSniff：行为链概率合法（0 < p < 1）", () => {
    const p = PET_WANDER.sneezeAfterSniff;
    expect(p).toBeGreaterThan(0);
    expect(p).toBeLessThan(1);
    // 喷嚏在池里也有保底权重（没闻过地也能打喷嚏）。
    expect(PET_WANDER.weights.sneeze).toBeGreaterThan(0);
  });
});

describe("夜间作息 B12（shared/pet.ts 纯逻辑）", () => {
  const BEHAVIORS: PetBehavior[] = [
    "idle",
    "walk",
    "look",
    "chase",
    "stretch",
    "tail",
    "hop",
    "roll",
    "yawn",
    "sniff",
    "dig",
    "turn",
    "sneeze",
  ];

  test("PET_NIGHT 常量：夜里更容易困、节奏更慢（桌宠/TTS 深夜窗口 22–08）", () => {
    expect(PET_NIGHT.paceScale).toBeGreaterThan(1);
    expect(PET_NIGHT.napAfterMs).toBeGreaterThan(0);
    // 夜里比白天快睡着（napAfterMs < 白天 45s）。
    expect(PET_NIGHT.napAfterMs).toBeLessThan(45_000);
    // isPetQuietHour 只管桌宠夜景 / TTS 静音 / 台词静音；岛昼夜已解耦到 shared/solar.ts。
    expect(isPetQuietHour(23)).toBe(true);
  });

  test("nightWeights：跑动类降权、静态类升权，原表不被改写，全部仍为正", () => {
    const night = nightWeights(PET_WANDER.weights);
    // 跑动类 ×0.4：夜间不撒欢。
    expect(night.walk).toBeCloseTo(PET_WANDER.weights.walk * 0.4);
    expect(night.chase).toBeCloseTo(PET_WANDER.weights.chase * 0.4);
    expect(night.hop).toBeCloseTo(PET_WANDER.weights.hop * 0.4);
    // 静态类 ×2.5：发呆/打哈欠变多。
    expect(night.idle).toBeCloseTo(PET_WANDER.weights.idle * 2.5);
    expect(night.yawn).toBeCloseTo(PET_WANDER.weights.yawn * 2.5);
    // 全 key 覆盖、全部为正（池不为空）。
    expect(Object.keys(night).sort()).toEqual([...BEHAVIORS].sort());
    for (const b of BEHAVIORS) expect(night[b]).toBeGreaterThan(0);
    // 原表不被改写（纯函数）。
    expect(PET_WANDER.weights.walk).toBe(3);
  });

  test("pickWanderBehavior：夜间权重池同样「不与上一个重复」且行为可达", () => {
    const night = nightWeights(PET_WANDER.weights);
    const prev: PetBehavior = "walk";
    // 跑遍整个 roll 域：结果永远 ≠ prev（不重复铁律在夜间池同样成立）。
    for (let i = 0; i < 200; i++) {
      const b = pickWanderBehavior(prev, i / 200, night);
      expect(b).not.toBe(prev);
      expect(BEHAVIORS).toContain(b);
    }
    // 池内除 prev 外全部可达（夜间只是改权重，不改池）。
    const reachable = new Set<PetBehavior>();
    for (let i = 0; i < 400; i++) reachable.add(pickWanderBehavior(null, i / 400, night));
    for (const b of BEHAVIORS) expect(reachable.has(b)).toBe(true);
  });
});

describe("B27 宠物状态契约：只有一只，没有第二形态", () => {
  test("makePetState 只产出 mood + kind，契约里不存在 form/peng", () => {
    const s = makePetState("drag", "kunpeng");
    expect(s).toEqual({ mood: "drag", kind: "kunpeng" });
    expect(Object.keys(s).sort()).toEqual(["kind", "mood"]);
  });

  test("拖拽 / 闲逛都不换身份：四只神兽在任意 mood 下仍是自己", () => {
    for (const kind of ["baize", "jingwei", "kunpeng", "zhulong"] as const) {
      expect(makePetState("drag", kind).kind).toBe(kind);
      expect(makePetState("wander", kind).kind).toBe(kind);
      expect(makePetState("cheer", kind).kind).toBe(kind);
    }
  });

  test("脏 kind 一律归一化回落 baize，非法值不进渲染层", () => {
    expect(makePetState("drag", null).kind).toBe("baize");
    expect(makePetState("drag", undefined).kind).toBe("baize");
    expect(makePetState("drag", "peng").kind).toBe("baize");
    expect(makePetState("drag", "KUNPENG").kind).toBe("baize");
  });

  test("状态重放：保留 mood，身份恒以当前设置为准（缓存带旧种类也不回放错宠）", () => {
    const stale = makePetState("drag", "baize");
    expect(resolvePetUiState(stale, "kunpeng")).toEqual({ mood: "drag", kind: "kunpeng" });
    expect(resolvePetUiState(stale, "zhulong", "nap")).toEqual({ mood: "drag", kind: "zhulong" });
  });

  test("状态重放：无缓存按 fallbackMood 起，不自带默认宠物身份", () => {
    expect(resolvePetUiState(null, "jingwei")).toEqual({ mood: "wander", kind: "jingwei" });
    expect(resolvePetUiState(undefined, "kunpeng", "nap")).toEqual({
      mood: "nap",
      kind: "kunpeng",
    });
  });

  test("状态重放：带 form/peng 的脏状态被清洗，旧形态字段进不了渲染层", () => {
    const dirty = { form: "peng", mood: "drag", kind: "baize" } as unknown as ReturnType<
      typeof makePetState
    >;
    expect(Object.keys(resolvePetUiState(dirty, "kunpeng")).sort()).toEqual(["kind", "mood"]);
  });
});
