/**
 * 灵动岛展开/收起动效状态机（规范：docs/island-motion-spec.md）。
 *
 * 纯模块：不 import electrobun，只依赖 shared/island 的几何与动效常量，
 * 使整套弹簧状态机可以在 bun test 里逐帧单测。island-window.ts 持有唯一实例，
 * 通过 bodyW/bodyH 别名继续驱动窗口落帧。
 *
 * 状态机：意图缓冲 → 弹簧展开 → 离开延迟 → 临界阻尼收起；全程可打断
 * （收起飞行中回岛立即重定向回展开，R1）。
 */

import {
  ISLAND_BAR,
  ISLAND_MOTION,
  ISLAND_PANEL,
  clamp01,
  smoothstep,
  type IslandSpringConfig,
} from "../shared/island";

/** 展开进度由高度弹簧换算（参考实现 `p` 的定义）。 */
const PANEL_H = ISLAND_PANEL.height;

/**
 * 单个自由度的弹簧（ω=√k，阻尼比 ζ），与参考实现的数值积分一致：
 * 固定 1/480s 子步，保证大 dt 也不会发散。
 */
export class Spring {
  pos: number;
  vel = 0;
  target: number;
  cfg: IslandSpringConfig;

  constructor(pos: number, cfg: IslandSpringConfig) {
    this.pos = pos;
    this.target = pos;
    this.cfg = cfg;
  }

  tune(cfg: IslandSpringConfig): void {
    this.cfg = cfg;
  }

  step(dt: number): void {
    let remaining = Math.min(Math.max(dt, 0), 0.1);
    const h = 1 / 480;
    const omega = Math.sqrt(this.cfg.stiffness);
    while (remaining > 1e-6) {
      const step = Math.min(h, remaining);
      const accel =
        this.cfg.stiffness * (this.target - this.pos) - 2 * this.cfg.zeta * omega * this.vel;
      this.vel += accel * step;
      this.pos += this.vel * step;
      remaining -= step;
    }
  }

  snap(value: number): void {
    this.pos = value;
    this.vel = 0;
  }

  /**
   * 剩余位移吸附：与目标距离 ≤ eps 且仍朝目标运动时直接落位，抹掉临界阻尼
   * 的指数渐近尾巴（最后 1px 能拖 100ms+）。
   * `maxVel` 只挡「还在快速冲」的帧 —— 阈值放宽到 320px/s 时，被吸掉的
   * 这几像素本来也小于一帧的自然位移（16ms × 320px/s ≈ 5px），视觉上连续。
   */
  settle(eps: number, maxVel = 320): boolean {
    const remaining = this.target - this.pos;
    if (Math.abs(remaining) <= eps && remaining * this.vel > 0 && Math.abs(this.vel) <= maxVel) {
      this.snap(this.target);
      return true;
    }
    return false;
  }

  settled(eps = 0.08): boolean {
    return Math.abs(this.pos - this.target) < eps && Math.abs(this.vel) < 1.5;
  }
}

/** 单次离开时的光标采样（null = 本平台 / 本轮没有可信光标数据，如 macOS）。 */
export type IslandCursorSample = { speed: number; outward: number } | null;

/**
 * 岛体动效状态机。字段全部公开：island-window 的审批钉住 / 拖拽 / 全屏隐藏
 * 等路径需要直接读写（refreshPermissionHold 回拨 hoverSince 等）。
 */
export class IslandMotion {
  readonly bodyW: Spring;
  readonly bodyH: Spring;

  hover = false;
  open = false;
  hoverSince: number | null = null;
  leaveSince: number | null = null;
  /** 本次离开是否属于「明确离开」（移出够快，或方向明确朝岛外，或无光标数据）。 */
  leaveFast = false;
  /** 悬停意图阈值，单位秒。 */
  readonly hoverIntent = ISLAND_MOTION.hoverIntent;
  /** 审批钉住：钉住期间 morph 不收起（审批是义务，不是意图）。 */
  pinned = false;
  /** 收起在飞行中：open 翻 false 时置位，双弹簧落位或重新展开时清零（R1 判据）。 */
  closing = false;

  constructor() {
    this.bodyW = new Spring(ISLAND_BAR.width, ISLAND_MOTION.close);
    this.bodyH = new Spring(ISLAND_BAR.height, ISLAND_MOTION.close);
  }

  /** 展开进度：0 = 收起药丸，1 = 完全展开面板。 */
  progress(): number {
    return clamp01((this.bodyH.pos - ISLAND_BAR.height) / (PANEL_H - ISLAND_BAR.height));
  }

  /** 内容显现度（已过 smoothstep），展开 / 收起各用一条映射。 */
  revealValue(p: number, open: boolean): number {
    const r = open ? ISLAND_MOTION.revealOpen : ISLAND_MOTION.revealClose;
    return smoothstep(r.from, r.to, p);
  }

  /**
   * 清空全部意图字段；不触碰弹簧位置 —— snap 药丸尺寸由调用点自行决定
   * （建窗 / 全屏隐藏 / 销毁各自语义不同）。
   */
  reset(): void {
    this.hover = false;
    this.open = false;
    this.hoverSince = null;
    this.leaveSince = null;
    this.leaveFast = false;
    this.closing = false;
  }

  /**
   * 悬停事件：只记录意图，展开 / 收起交给 morph。
   * `cursor` 拿不到（macOS / 降级）时传 null。
   */
  setHover(inside: boolean, now: number, cursor: IslandCursorSample = null): void {
    if (inside) {
      // R1：收起飞行中回岛 → 立即重定向回展开，跳过意图缓冲。只改 cfg/target，
      // 不清 vel —— 从当前（位置, 速度）继续（Apple HIG：过渡期间不锁输入）。
      // 已落位（closing == false）走下方意图缓冲流，防止岛缘快速进出 flapping。
      if (!this.open && this.closing) {
        this.open = true;
        this.closing = false;
        this.bodyW.tune(ISLAND_MOTION.openW);
        this.bodyH.tune(ISLAND_MOTION.openH);
        this.bodyW.target = ISLAND_PANEL.width;
        this.bodyH.target = PANEL_H;
      }
      this.hover = true;
      this.leaveSince = null;
      this.leaveFast = false;
      if (this.hoverSince == null) this.hoverSince = now;
    } else {
      this.hover = false;
      this.hoverSince = null;
      // 延迟档位只在「离开的第一帧」定一次：之后指针可能已经停下（速度归零），
      // 不能再据此把已判定的明确离开改回慢速档。
      if (this.leaveSince == null) {
        this.leaveSince = now;
        // R2：无光标采样（macOS / 降级路径）时按「明确离开」处理 —— 否则
        // speed/outward 恒为 0，每次离开都固定冻结慢档 0.1s（「先愣住再缩」）。
        const speed = cursor?.speed ?? 0;
        const outward = cursor?.outward ?? 0;
        this.leaveFast =
          cursor == null ||
          speed >= ISLAND_MOTION.leaveSpeedThreshold ||
          outward >= ISLAND_MOTION.leaveEscapeSpeed;
      }
    }
  }

  /**
   * 离开延迟分三档，而不是一刀切：
   * - 展开途中（progress < interruptProgress）离开：0 —— 这是真中断，继续
   *   展开到全尺寸再回收会「闪一下」；
   * - 快速移出（移出瞬间光标速度 ≥ 阈值）：leaveDelayFast；
   * - 慢速移出 / 贴边徘徊：leaveDelay（可能马上又回来，多给一点回旋）。
   */
  private leaveDelayFor(): number {
    if (!this.open) return 0;
    if (this.progress() < ISLAND_MOTION.interruptProgress) return 0;
    return this.leaveFast ? ISLAND_MOTION.leaveDelayFast : ISLAND_MOTION.leaveDelay;
  }

  /** 逐帧推进：意图判定 → 弹簧目标 → 积分 → settle 吸附。 */
  morph(now: number, dt: number): void {
    const bw = ISLAND_BAR.width;
    const bh = ISLAND_BAR.height;
    if (this.hover) {
      this.leaveSince = null;
      const since = (this.hoverSince ??= now);
      if (!this.open && now - since >= this.hoverIntent) {
        this.open = true;
        this.closing = false;
        this.bodyW.tune(ISLAND_MOTION.openW);
        this.bodyH.tune(ISLAND_MOTION.openH);
        this.bodyW.target = ISLAND_PANEL.width;
        this.bodyH.target = PANEL_H;
      } else if (!this.open) {
        // 等待期间的轻微胀大：厚度方向胀得多一点。
        this.bodyW.tune(ISLAND_MOTION.swell);
        this.bodyH.tune(ISLAND_MOTION.swell);
        this.bodyW.target = bw * ISLAND_MOTION.swellW;
        this.bodyH.target = bh * ISLAND_MOTION.swellH;
      }
    } else if (this.open) {
      if (this.pinned) {
        // 审批钉住：有待处理授权时不收起（审批是义务，不是意图）。
        this.leaveSince = null;
      } else {
        const since = (this.leaveSince ??= now);
        if (now - since >= this.leaveDelayFor()) {
          this.open = false;
          this.closing = true;
          this.leaveSince = null;
          this.bodyW.tune(ISLAND_MOTION.close);
          this.bodyH.tune(ISLAND_MOTION.close);
          this.bodyW.target = bw;
          this.bodyH.target = bh;
        }
      }
    } else {
      this.bodyW.tune(ISLAND_MOTION.close);
      this.bodyH.tune(ISLAND_MOTION.close);
      this.bodyW.target = bw;
      this.bodyH.target = bh;
    }

    this.bodyW.step(dt);
    this.bodyH.step(dt);
    // 临界阻尼不会越过目标，尾巴只能靠吸附收掉：进入 settleEps 即落位，
    // 窗口下一帧就停在最终尺寸（且完全静止），过冲始终为 0。
    const eps = this.open ? ISLAND_MOTION.settleEps.open : ISLAND_MOTION.settleEps.close;
    this.bodyW.settle(eps);
    this.bodyH.settle(eps);
    // 收起飞行结束：后续回岛恢复意图缓冲流（R1 只覆盖飞行中）。
    if (this.closing && this.bodyW.settled() && this.bodyH.settled()) {
      this.closing = false;
    }
  }
}
