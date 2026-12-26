/**
 * 灵动岛动效状态机测试（规范：docs/island-motion-spec.md §4/§5）。
 *
 * 时间轴用手动时钟驱动：每帧 morph(now, 0.016)，与 island-window 的 16ms tick
 * 等价。基线用例锁定旧行为（I1~I8），R1/R2 为新规则（迁移版上必须红灯）。
 */

import { expect, test } from "bun:test";
import { ISLAND_BAR, ISLAND_PANEL } from "../shared/island";
import { IslandMotion } from "./island-motion";

const DT = 0.016;

/** 从 t=now 起步进 steps 帧，返回结束时刻。 */
function run(m: IslandMotion, now: number, steps: number): number {
  for (let i = 0; i < steps; i += 1) {
    m.morph(now + i * DT, DT);
  }
  return now + steps * DT;
}

/** 悬停到意图期满并完全展开落位，返回落位时刻。 */
function openFully(m: IslandMotion, t0 = 0): number {
  m.setHover(true, t0, null);
  let t = run(m, t0, Math.ceil(m.hoverIntent / DT) + 2);
  t = run(m, t, 200); // ~3.2s：展开 + settle 吸附
  return t;
}

// ---------------------------------------------------------------------------
// 基线（I1~I8）
// ---------------------------------------------------------------------------

test("I1 悬停意图：未满 0.16s 不展开，期间 swell 胀大", () => {
  const m = new IslandMotion();
  m.setHover(true, 0, null);
  m.morph(0, DT);
  m.morph(0.08, DT);
  expect(m.open).toBe(false);
  expect(m.bodyW.target).toBeCloseTo(ISLAND_BAR.width * 1.04, 6);
  expect(m.bodyH.target).toBeCloseTo(ISLAND_BAR.height * 1.06, 6);
  m.morph(m.hoverIntent, DT);
  expect(m.open).toBe(true);
  expect(m.bodyW.target).toBe(ISLAND_PANEL.width);
});

test("I2 展开落位：临界阻尼无过冲，settle 后完全静止在面板尺寸", () => {
  const m = new IslandMotion();
  openFully(m);
  expect(m.bodyW.pos).toBe(ISLAND_PANEL.width);
  expect(m.bodyH.pos).toBe(ISLAND_PANEL.height);
  expect(m.bodyW.settled(0.05)).toBe(true);
  expect(m.bodyH.settled(0.05)).toBe(true);
});

test("I3a 快档离开：速度 ≥160px/s → 0.04s 后收起", () => {
  const m = new IslandMotion();
  const t = openFully(m);
  m.setHover(false, t, { speed: 200, outward: 0 });
  expect(m.leaveFast).toBe(true);
  m.morph(t + 0.03, DT);
  expect(m.open).toBe(true); // 0.03 < 0.04：延迟未满
  m.morph(t + 0.05, DT);
  expect(m.open).toBe(false); // 0.05 ≥ 0.04：已收起
});

test("I3b 快档离开：法向外向 ≥24px/s 也算明确离开", () => {
  const m = new IslandMotion();
  const t = openFully(m);
  m.setHover(false, t, { speed: 0, outward: 30 });
  expect(m.leaveFast).toBe(true);
});

test("I3c 慢档离开：贴边徘徊 → 0.1s 后才收起", () => {
  const m = new IslandMotion();
  const t = openFully(m);
  m.setHover(false, t, { speed: 0, outward: 0 });
  expect(m.leaveFast).toBe(false);
  m.morph(t + 0.09, DT);
  expect(m.open).toBe(true); // 0.09 < 0.1
  m.morph(t + 0.11, DT);
  expect(m.open).toBe(false);
});

test("I4 展开途中离开（progress < 0.92）→ 立即收回", () => {
  const m = new IslandMotion();
  m.setHover(true, 0, null);
  let t = run(m, 0, Math.ceil(m.hoverIntent / DT) + 2);
  t = run(m, t, 3); // 展开刚起步，progress 远低于 0.92
  expect(m.progress()).toBeLessThan(0.92);
  m.setHover(false, t, { speed: 0, outward: 0 });
  m.morph(t + DT, DT);
  expect(m.open).toBe(false);
});

test("I5 离开延迟内指针返回 → 保持展开，不重播展开动画", () => {
  const m = new IslandMotion();
  const t = openFully(m);
  m.setHover(false, t, { speed: 0, outward: 0 });
  m.morph(t + 0.05, DT);
  expect(m.open).toBe(true);
  m.setHover(true, t + 0.06, null);
  m.morph(t + 0.3, DT);
  expect(m.open).toBe(true);
  expect(m.bodyW.pos).toBe(ISLAND_PANEL.width); // 从未离开面板尺寸
});

test("I6 审批钉住：pinned 期间离开延迟永不到期", () => {
  const m = new IslandMotion();
  const t = openFully(m);
  m.pinned = true;
  m.setHover(false, t, { speed: 500, outward: 0 });
  let t2 = run(m, t, 200);
  expect(m.open).toBe(true);
  m.pinned = false;
  t2 = run(m, t2, 20); // 解除钉住后离开延迟（0.04s）期满收起
  expect(m.open).toBe(false);
});

test("I7 settle 吸附：进入 settleEps 即落位到目标", () => {
  const m = new IslandMotion();
  openFully(m);
  // settle() 直接 snap 到 target：pos 与 target 完全相等（不是渐近逼近）。
  expect(m.bodyH.pos).toBe(m.bodyH.target);
  expect(m.bodyH.vel).toBe(0);
});

test("I8 速度保持：收起重定向不清 vel，从当前状态续跑", () => {
  const m = new IslandMotion();
  m.setHover(true, 0, null);
  let t = run(m, 0, Math.ceil(m.hoverIntent / DT) + 6);
  expect(m.open).toBe(true);
  expect(m.bodyH.vel).not.toBe(0); // 展开飞行中
  m.setHover(false, t, { speed: 500, outward: 0 });
  m.morph(t + 0.05, DT); // 触发收起
  expect(m.open).toBe(false);
  expect(m.bodyH.vel).not.toBe(0); // 重定向后速度延续，未清零
});

// ---------------------------------------------------------------------------
// 新规则（迁移版上必须红灯）
// ---------------------------------------------------------------------------

test("R1a 收起飞行中回岛 → 同帧重定向回展开（不清速度）", () => {
  const m = new IslandMotion();
  const t = openFully(m);
  m.setHover(false, t, { speed: 500, outward: 0 });
  m.morph(t + 0.05, DT); // 快档 0.04s 期满，开始收起
  expect(m.open).toBe(false);
  expect(m.closing).toBe(true);
  m.morph(t + 0.066, DT); // 收起飞行 ~32ms，岛体大半还在
  m.setHover(true, t + 0.066, null);
  m.morph(t + 0.066, DT);
  expect(m.open).toBe(true); // 立即恢复展开，不等意图缓冲
  expect(m.bodyW.target).toBe(ISLAND_PANEL.width);
  expect(m.bodyH.target).toBe(ISLAND_PANEL.height);
  expect(m.closing).toBe(false);
});

test("R1b 收起落位后回岛 → 走意图缓冲（不立即展开）", () => {
  const m = new IslandMotion();
  const t = openFully(m);
  m.setHover(false, t, { speed: 500, outward: 0 });
  let t2 = run(m, t + DT, 200); // 收起并完全落位
  expect(m.closing).toBe(false);
  m.setHover(true, t2, null);
  m.morph(t2, DT);
  expect(m.open).toBe(false); // 重新等 0.16s 意图
  expect(m.bodyW.target).toBeCloseTo(ISLAND_BAR.width * 1.04, 6);
});

test("R2 无光标数据离开 → 走 0.04s 快档", () => {
  const m = new IslandMotion();
  const t = openFully(m);
  m.setHover(false, t, null);
  expect(m.leaveFast).toBe(true);
  m.morph(t + 0.03, DT);
  expect(m.open).toBe(true);
  m.morph(t + 0.05, DT);
  expect(m.open).toBe(false);
});
