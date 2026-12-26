/**
 * 岛宠一体 B6：独立宠物窗的纯几何与状态推导。
 *
 * 设计稿 docs/dynamic-island-pet-design.md §2（拖拽进出）。窗口模型直接采用
 * Loomy pet-window 已验证的「固定窗口模型」：窗口尺寸恒定（精灵盒 + 上方气泡
 * 预留区），气泡只在渲染层显隐，不缩放窗口——根治「缩放帧竞争闪烁」。
 *
 * 全部纯函数：单测覆盖夹取 / 命中 / 最近显示器，主进程（pet-window.ts）只做
 * 副作用（建窗 / 拖拽循环 / 持久化），不散落魔法数。
 */

/** 精灵盒（设计稿 §1.5 规格：96×104，图集 cell 与绘制共同遵守）。 */
export const PET_SPRITE = { w: 96, h: 104 } as const;

/** 精灵上方为气泡预留的高度（气泡盒 + 呼吸间距）。 */
export const PET_RESERVE_H = 64;

/** 宠物窗宽：恒定，> 气泡最大宽；精灵水平居中、垂直贴底。 */
export const PET_WIN_W = 220;

/** 无保存位置时的默认落点离工作区边缘的边距。 */
export const PET_MARGIN = 24;

/** 拖回命中半径：光标与岛窗 frame 的距离 ≤ 它即「回家」。 */
export const PET_HOME_RADIUS = 72;

/** 拖拽安全超时：宠物窗丢了 mouseup 时自动落地（不永久挂在拖拽态）。 */
export const PET_DRAG_TIMEOUT_MS = 20_000;

/**
 * B21/B22 长按起拖：按住精灵/住民超过此时长才进入拖拽（「左键长按拖拽，松手
 * 放下」）。实机调优定 250ms（用户嫌 450ms 长）：比快速点按（80–150ms）明显
 * 长不与戳一戳打架，手感又是「即刻拎起」；再往下压（<200ms）戳一戳会误触发拖拽。
 * 按住后中途滑出 ≥ 8px 取消起拖。
 */
export const PET_LONG_PRESS_MS = 250;

/**
 * B27：宠物窗**没有第二形态**。B24 起四只都是 3D 实时模型，「白泽化鹏」只是
 * 2D SVG 时代的隐喻，留着 form="peng" 会让渲染层在拖拽态画出另一只/另一套
 * 身体（实机：选鲲鹏拖出来却先冒出白泽鹏，两个形态同屏）。身份只有 kind，
 * 姿态只有 mood —— 拖拽 = 同一只被拎起，绝不换身体。
 */

/**
 * 岛上住民的种类（B19 灵宠选择）：白泽（本尊化身）、精卫（衔石填海）、
 * 鲲鹏（九万里）、烛龙（瞑为夜）。B20 起种类同时决定「谁住在岛上」与
 * 「谁被拖出当跟身宠」——岛上住民与桌面精灵都跟随 ISLAND_PET_KIND，
 * 设置里切换时主进程实时重推（岛快照 + 宠物窗状态双通道）。
 * 持久化：ISLAND_PET_KIND（缺省 / 认不出的值一律回落 baize）。
 */
export type PetKind = "baize" | "jingwei" | "kunpeng" | "zhulong";

export const PET_KINDS: readonly PetKind[] = ["baize", "jingwei", "kunpeng", "zhulong"] as const;

export function normalizePetKind(raw: string | null | undefined): PetKind {
  return PET_KINDS.includes(raw as PetKind) ? (raw as PetKind) : "baize";
}

/** 宠物窗的情绪（渲染层出口，不发明情绪：每个值对应一种真实状态）。 */
export type PetMood = "drag" | "wander" | "nap" | "cheer";

/**
 * 推给宠物窗渲染层的状态（B27）：只有「谁」和「在干嘛」两件事。
 * kind 恒为 ISLAND_PET_KIND 选中的那只，mood === "drag" 只改姿态（被拎起
 * 悬浮），不改身份也不换身体；渲染层不得自带默认宠物。
 */
export type PetUiState = { mood: PetMood; kind: PetKind };

/**
 * 宠物窗状态的**唯一构造出口**（单源规则）。主进程所有推送、重放兜底都走
 * 这里，杜绝「某处手写 { kind: "baize" }」把别的种类拖成白泽；kind 一律
 * 归一化，认不出的值回落白泽而不是把脏值送进渲染层。
 */
export function makePetState(mood: PetMood, kind: PetKind | string | null | undefined): PetUiState {
  return { mood, kind: normalizePetKind(kind) };
}

/**
 * B27 状态重放门禁：重放只保留「在干嘛」（mood），身份永远现读设置里的
 * ISLAND_PET_KIND。窗口销毁期间用户换了宠，缓存的 lastState 就会带旧种类，
 * 原样重放又会把错的那只画出来 —— 这类偏差在构造口就挡掉，不留给时序。
 */
export function resolvePetUiState(
  last: PetUiState | null | undefined,
  kind: PetKind | string | null | undefined,
  fallbackMood: PetMood = "wander",
): PetUiState {
  return makePetState(last?.mood ?? fallbackMood, kind);
}

/** 工作区矩形（逻辑像素，与 Electrobun Display.workArea 同形）。 */
export type PetWorkArea = { x: number; y: number; width: number; height: number };

/** 宠物窗尺寸（固定窗口模型：宽恒定，高 = 气泡预留 + 精灵高）。 */
export function petWinSize(): { width: number; height: number } {
  return { width: PET_WIN_W, height: PET_RESERVE_H + PET_SPRITE.h };
}

/** 精灵盒在窗口内的左上角偏移（水平居中、垂直贴底）。 */
export function petSpriteOffset(): { x: number; y: number } {
  return {
    x: Math.round((PET_WIN_W - PET_SPRITE.w) / 2),
    y: PET_RESERVE_H,
  };
}

/**
 * 精灵盒中心：由「精灵左上角」（dragLogicalSprite 的值域，逻辑坐标）算出。
 * 回岛判定用它——与岛 frame 同一逻辑坐标域；系统光标是物理像素（GetCursorPos），
 * DPI 缩放机器上直接与逻辑岛 frame 比距离会永久错位（B22 实机 200% 缩放，
 * 手动拖回岛 20 次只成功 1 次）。
 */
export function petSpriteCenter(spriteTopLeft: { x: number; y: number }): {
  x: number;
  y: number;
} {
  return { x: spriteTopLeft.x + PET_SPRITE.w / 2, y: spriteTopLeft.y + PET_SPRITE.h / 2 };
}

/**
 * 由「精灵期望左上角」算窗口左上角：精灵夹在工作区内（保证可见），
 * 透明预留区可超出屏幕。无保存位置时落到右下角（留 PET_MARGIN）。
 */
export function computePetBounds(args: {
  workArea: PetWorkArea;
  savedSprite: { x: number; y: number } | null;
}): { x: number; y: number } {
  const { workArea, savedSprite } = args;
  const off = petSpriteOffset();
  const maxSx = workArea.x + workArea.width - PET_SPRITE.w;
  const maxSy = workArea.y + workArea.height - PET_SPRITE.h;
  let sx: number;
  let sy: number;
  if (savedSprite && Number.isFinite(savedSprite.x) && Number.isFinite(savedSprite.y)) {
    sx = Math.min(Math.max(savedSprite.x, workArea.x), Math.max(workArea.x, maxSx));
    sy = Math.min(Math.max(savedSprite.y, workArea.y), Math.max(workArea.y, maxSy));
  } else {
    sx = maxSx - PET_MARGIN;
    sy = maxSy - PET_MARGIN;
  }
  return { x: sx - off.x, y: sy - off.y };
}

/** 光标（或任意点）到矩形的距离；在矩形内为 0。 */
export function distanceToRect(point: { x: number; y: number }, rect: PetWorkArea): number {
  const dx = Math.max(rect.x - point.x, 0, point.x - (rect.x + rect.width));
  const dy = Math.max(rect.y - point.y, 0, point.y - (rect.y + rect.height));
  return Math.hypot(dx, dy);
}

/**
 * 拖回命中判定（设计稿 §8.2 拍板：光标与岛窗 frame 距离，不做窗口间消息）。
 * 岛 frame 为 null（岛窗口未创建）时永不命中。
 */
export function cursorNearIsland(
  cursor: { x: number; y: number },
  islandFrame: { x: number; y: number; width: number; height: number } | null,
  radius: number = PET_HOME_RADIUS,
): boolean {
  if (!islandFrame) return false;
  return distanceToRect(cursor, islandFrame) <= radius;
}

/** 最小显示形状（Electrobun Display 的子集，便于单测）。 */
export type PetDisplayLike = { workArea: PetWorkArea; isPrimary?: boolean };

/**
 * 选应承载宠物窗的显示器：有参考点取最近（光标 / 保存的精灵位置），
 * 否则主显示器，再退第一台。
 */
export function pickPetDisplay<T extends PetDisplayLike>(
  displays: T[],
  point: { x: number; y: number } | null,
): T | null {
  if (displays.length === 0) return null;
  if (!point) {
    return displays.find((d) => d.isPrimary) ?? displays[0]!;
  }
  let best = displays[0]!;
  let bestDist = Number.POSITIVE_INFINITY;
  for (const d of displays) {
    const dist = distanceToRect(point, d.workArea);
    if (dist < bestDist) {
      bestDist = dist;
      best = d;
    }
  }
  return best;
}

/**
 * 拖拽中的窗口位置：精灵期望左上角夹在工作区内（拖到屏幕边缘不消失；
 * 预留区可出屏），窗口 = 精灵位置 - 精灵盒偏移。
 *
 * 坐标契约（岛窗 B15 同款教训，实机 DPI 125% 复现后收口）：入参必须是
 * **逻辑坐标**。原生光标（GetCursorPos，物理像素）与逻辑 frame 空间无契约，
 * 直接混用的偏移量 = (scale-1)×光标坐标 —— 拎起时准、越拖越偏。物理光标只能
 * 以「增量 ÷ 实际窗口缩放比」的方式进入逻辑域（pet-window dragTick）。
 */
export function dragFrame(args: {
  spriteTopLeft: { x: number; y: number };
  workArea: PetWorkArea;
}): { x: number; y: number; width: number; height: number } {
  const size = petWinSize();
  const off = petSpriteOffset();
  const maxSx = args.workArea.x + args.workArea.width - PET_SPRITE.w;
  const maxSy = args.workArea.y + args.workArea.height - PET_SPRITE.h;
  const sx = Math.min(
    Math.max(args.spriteTopLeft.x, args.workArea.x),
    Math.max(args.workArea.x, maxSx),
  );
  const sy = Math.min(
    Math.max(args.spriteTopLeft.y, args.workArea.y),
    Math.max(args.workArea.y, maxSy),
  );
  return { x: sx - off.x, y: sy - off.y, width: size.width, height: size.height };
}

// ---------------------------------------------------------------------------
// B9 · 闲逛行为集（设计稿 §1.5 Shimeji 铁律：行为即生命，形象只是载体）。
// 纯调度逻辑：主进程只推 mood，行为循环完全在渲染层——不碰窗口几何，
// 也不需要主进程参与调度。散步摆幅保证白泽身体始终落在精灵盒（命中区）内，
// 「看得到就点得到」（phase0 §6.5 铁律）。
// ---------------------------------------------------------------------------

/** 闲逛时的一个行为片段（渲染层出口，每个值对应一段可画的动画）。 */
export type PetBehavior =
  | "idle"
  | "walk"
  | "look"
  | "chase"
  | "stretch"
  | "tail"
  | "hop"
  | "roll"
  | "yawn"
  | "sniff"
  | "dig"
  | "turn"
  | "sneeze";

/** 闲逛行为常量（时长/摆幅，主进程与渲染层不共用——只有渲染层消费）。 */
export const PET_WANDER = {
  /** 行为最短/最长持续时间（chase 除外，蝴蝶飞行是固定全程）。 */
  minMs: 2600,
  maxMs: 5200,
  /**
   * 散步时精灵相对居中位的最大水平摆幅（px）。精灵盒 96 宽、白泽身体
   * 半宽 26：|x| ≤ (96-52)/2 = 22 时身体仍完整落在盒内，取 20 留描边余量。
   */
  walkSwing: 20,
  /** 追蝴蝶全程（蝴蝶飞过 + 白泽扑两下），固定时长。 */
  chaseMs: 4200,
  /**
   * 行为权重：站着发呆和散步最常见，追蝴蝶/张望/小跳次之，
   * 打滚/嗅地/伸懒腰/甩尾巴/打哈欠是低频彩蛋。
   */
  weights: {
    idle: 3,
    walk: 3,
    look: 2,
    chase: 2,
    stretch: 1.5,
    tail: 1.5,
    hop: 2,
    roll: 1,
    yawn: 1.5,
    sniff: 1,
    dig: 1,
    turn: 1.5,
    sneeze: 1,
  },
  /**
   * B9.9 行为链：闻着闻着打喷嚏的概率（sniff 结束时有此概率转 sneeze，
   * 而不是回随机池——动作有因果，不是死循环播放）。sneeze 自身在池里
   * 也保底 weight=1（没闻过地也能打喷嚏）。
   */
  sneezeAfterSniff: 0.35,
  /**
   * B9.7 身体旋转类动作（roll 打滚 / sniff 嗅地）的最大倾角（度）。
   * 精灵以底部中心为轴旋转，头顶（距轴 96px）横移 = 96·sin(θ)：
   * 10° 时约 16.7px，头部轮廓最远点仍落在精灵盒（命中区）内——
   * 与 walkSwing 同一条「看得到就点得到」防线的角度版（单测锁定）。
   */
  rollSwayDeg: 10,
} as const;

/**
 * B9.8 回合完成的庆祝时长（ms）：宠物离家时主进程把宠物窗推成 cheer，
 * 白泽在桌面蹦一下，到点回落 wander。与 PET_TTS 门控**无关**——庆祝是
 * 视觉表达（不扰人），不跟随语音开关；拖拽中不庆祝。
 */
export const PET_CHEER_MS = 3200;

/**
 * B12 夜间作息（宠物窗低功耗）：深夜（22–08，与 TTS 静音同一个「声音扰民」
 * 作息窗口）桌面的白泽也该睡了——行为节奏放慢、跑动类动作变少、更容易打盹。
 * 只管桌宠窗 / TTS / 台词静音；岛的昼夜已解耦到 shared/solar.ts 的真实日出日落，
 * 别再拿这个窗口去推岛的夜间层。
 */
export const PET_NIGHT = {
  /** 行为间隔放慢倍率（乘在 wanderDurationMs 上；夜里动作都慢半拍）。 */
  paceScale: 1.8,
  /** 深夜无互动多久就打盹（比白天 45s 短得多——夜里困）。 */
  napAfterMs: 18_000,
  /** 跑动类行为（夜间降权）：夜里不撒欢。 */
  lively: ["walk", "hop", "chase", "roll", "dig"] as const,
} as const;

/** 行为权重表（PET_WANDER.weights 的形状）。 */
export type PetBehaviorWeights = Record<PetBehavior, number>;

/**
 * 夜间权重：跑动类 ×0.4、静态类 ×2.5（站着发呆/打哈欠/看海变多，
 * 撒欢变少）。纯函数——白天权重原样传入返回新表，不改写原表。
 */
export function nightWeights(weights: PetBehaviorWeights): PetBehaviorWeights {
  const lively = new Set<string>(PET_NIGHT.lively);
  const out = { ...weights };
  for (const key of Object.keys(out) as Array<keyof PetBehaviorWeights>) {
    out[key] = lively.has(key) ? weights[key] * 0.4 : weights[key] * 2.5;
  }
  return out;
}

/**
 * 挑下一个闲逛行为：按权重随机，且**不与上一个重复**（连续两次同一动作
 * 会显得卡带）。roll ∈ [0,1)。
 */
export function pickWanderBehavior(
  prev: PetBehavior | null,
  roll: number = Math.random(),
  weights: PetBehaviorWeights = PET_WANDER.weights,
): PetBehavior {
  const entries = Object.entries(weights) as Array<[PetBehavior, number]>;
  const pool = entries.filter(([b]) => b !== prev);
  const total = pool.reduce((sum, [, w]) => sum + w, 0);
  let acc = Math.min(Math.max(roll, 0), 0.999999) * total;
  for (const [behavior, w] of pool) {
    acc -= w;
    if (acc < 0) return behavior;
  }
  return pool[pool.length - 1]![0];
}

/** 一个行为该持续多久（chase 固定全程，其余在 [min,max) 内随机）。 */
export function wanderDurationMs(behavior: PetBehavior, roll: number = Math.random()): number {
  if (behavior === "chase") return PET_WANDER.chaseMs;
  const { minMs, maxMs } = PET_WANDER;
  return Math.round(minMs + Math.min(Math.max(roll, 0), 1) * (maxMs - minMs));
}

/**
 * 下一个散步目标（相对精灵居中位的水平偏移）：走到哪侧就折返另一侧，
 * 居中时随机起步；幅度在 [60%,100%] 摆幅内，避免每次都走满显得机械。
 */
export function pickWalkTarget(
  prevX: number,
  dirRoll: number = Math.random(),
  magRoll: number = Math.random(),
): number {
  const { walkSwing } = PET_WANDER;
  const side = prevX > 0 ? -1 : prevX < 0 ? 1 : dirRoll < 0.5 ? 1 : -1;
  const mag = walkSwing * (0.6 + 0.4 * Math.min(Math.max(magRoll, 0), 1));
  return Math.round(side * mag);
}

// ---------------------------------------------------------------------------
// B8 · 语音开口（默认关）：纯逻辑部分（门控窗口 / 文案挑选）。
// 主进程侧的门控与合成在 bun/pet-speech.ts；渲染层只播放。
// ---------------------------------------------------------------------------

/** 语音开口常量（设计稿 B8 行：默认关；深夜/全屏静音；只绑定低频事件）。 */
export const PET_TTS = {
  /** 合成超时：超时只出气泡不出声音（失败静默降级，不阻塞）。 */
  synthesizeTimeoutMs: 1800,
  /** 气泡在岛世界层的停留时长。 */
  islandBubbleMs: 3200,
  /** 深夜静音窗口：[start, end) 小时（本地时钟，跨午夜）。 */
  quietFromHour: 22,
  quietToHour: 8,
} as const;

/** 推给渲染层的语音事件：文本必给（气泡），音频可空（合成失败 = 哑巴开口）。 */
export type PetSpeech = { text: string; audioB64: string | null };

/**
 * 深夜静音判定（本地小时，纯函数）。22:00–08:00 不开口——声音比文字
 * 侵扰性高一个量级（设计稿 B8），夜里只保留气泡与视觉表达。
 */
export function isPetQuietHour(hour: number): boolean {
  const h = Math.floor(hour);
  if (!Number.isFinite(h)) return false;
  const from = PET_TTS.quietFromHour;
  const to = PET_TTS.quietToHour;
  // 跨午夜：[22,24) ∪ [0,8)。
  return from > to ? h >= from || h < to : h >= from && h < to;
}

/**
 * 回合完成的预置话术（确定性模板，不走模型 → 无协议泄漏风险，
 * 也就不需要 Loomy 那套策略过滤；这是 B8 选择「只说预置话」的原因）。
 * {title} 占位会被会话标题替换；标题过长由调用方截断。
 */
export const TURN_COMPLETED_LINES: readonly string[] = [
  "「{title}」跑完啦，去看看？",
  "活儿干完了！{title} 正等你验收。",
  "这一回合顺利到家，点开「{title}」瞧瞧成果。",
  "忙完了～「{title}」有新产出。",
];

/**
 * 挑一条回合完成话术并填模板。标题空 / 过长都有兜底：
 * 空 → 换无标题句式；超长 → 截 24 字符加省略号。
 */
export function pickTurnCompletedLine(title: string | null, roll: number = Math.random()): string {
  const clean = (title ?? "").trim();
  const maxTitle = 24;
  const shown =
    clean.length > maxTitle ? `${Array.from(clean).slice(0, maxTitle).join("")}…` : clean;
  const lines = shown
    ? TURN_COMPLETED_LINES
    : ["回合跑完啦，去看看成果？", "活儿干完了，验收时间到。"];
  const line = lines[Math.floor(roll * lines.length) % lines.length]!;
  return shown ? line.replaceAll("{title}", shown) : line;
}
