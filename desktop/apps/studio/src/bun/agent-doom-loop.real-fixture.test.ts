/**
 * 阶段 1 回归测试：闸门增量状态机。
 *
 * 硬性纪律（用户拍板）：
 * - 输入只能用阶段 0 从 app.log/agent_events 导出的真实 fixture（conv9_real_sequence.json），
 *   禁止合成纯净流。
 * - 逐步断言 streak 数值（idx34=6 / idx40=12 / idx100=72 / idx500=472），不能只断言"第9次 abort"。
 * - 负向：805 段/249 段能挡住；健康会话 0 事件；跨 turn/自动续跑/messages 重排不归零。
 * - 记录已知限制：纯措辞改动(改 content)能绕过 content-hash 主键。
 */
import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import { DoomLoopTracker } from "./agent-doom-loop";
import {
  PENDING_DOOM_LOOP_ABORT_THRESHOLD,
  PENDING_DOOM_LOOP_WARN_THRESHOLD,
} from "./agent-scaffold-params";

// docs/forensics/fixtures 在 4b38de5 随内部取证材料一并清除（真实会话数据不外发）。
// 目录不在就整文件 skip —— 静态 import 缺失文件会把 bun test / tsc 一起打挂。
const FIXTURE_DIR = new URL("../../../../docs/forensics/fixtures/", import.meta.url);

function loadFixture(name: string): { records?: unknown[] } {
  const url = new URL(name, FIXTURE_DIR);
  if (!existsSync(url)) return { records: [] };
  return JSON.parse(readFileSync(url, "utf8")) as { records?: unknown[] };
}

const realSeq = loadFixture("conv9_real_sequence.json");
const healthy = loadFixture("healthy_session.json");
const polling = loadFixture("legal_polling_session.json");
const HAS_FIXTURES = (realSeq.records ?? []).length > 0;
const describeIf = HAS_FIXTURES ? describe : describe.skip;

type Mark = { completed: number; entries: [string, string][] } | null;
type Rec = {
  seq: number;
  tool: string;
  loopKey: string;
  signature: string;
  progressMark: Mark;
  is_error: number;
  exempt: boolean;
  ts: number;
};

const REAL = (realSeq.records ?? []) as Rec[];

/** fixture 里 entries 存成 [content,status][]；源码 hasForwardProgress 期望 {content,status}[]。 */
function toMark(m: Mark): any {
  if (!m) return null;
  return {
    completed: m.completed,
    entries: m.entries.map((e: any) => (Array.isArray(e) ? { content: e[0], status: e[1] } : e)),
  };
}

/** 把 fixture 的记录喂进 tracker；每步 check 一次，返回观察到的 streak 序列与首个 abort 的 tracked idx。 */
function replay(records: Rec[], opts?: { stopAtFirstAbort?: boolean }) {
  const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true }); // 关预算与日志，纯看模式识别
  const streaks: number[] = [];
  let firstAbortIdx: number | null = null;
  let abortSignal: any = null;
  let eventCount = 0;
  for (const r of records) {
    if (r.exempt) continue; // tracker 内部也会跳过，这里保持口径一致
    tracker.observe(r.tool, r.loopKey, toMark(r.progressMark), !!r.is_error);
    const s = tracker.currentStreak();
    streaks.push(s);
    const sig = tracker.check();
    if (sig) {
      eventCount++;
      if (sig.stage === "abort" && firstAbortIdx === null) {
        firstAbortIdx = streaks.length - 1;
        abortSignal = sig;
        if (opts?.stopAtFirstAbort) break;
      }
    }
  }
  return { tracker, streaks, firstAbortIdx, abortSignal, eventCount, hfpCount: tracker.hfpProgressCount() };
}

describeIf("阶段0 fixture 完整性（加载时断言 1093/1086/1/805）", () => {
  test("真实 fixture 四个完整性数字正确", () => {
    expect(REAL.length).toBe(1093); // 总 tool_start
    const tracked = REAL.filter((r) => !r.exempt);
    expect(tracked.length).toBe(1086); // 进 tracker
    const todoKeys = new Set(tracked.filter((r) => r.tool === "todo_write").map((r) => r.loopKey));
    expect(todoKeys.size).toBe(1); // todo content-set loopKey 唯一
    // 805 最长连续段
    let max = 0;
    let cur = 0;
    let prev: string | null = null;
    for (const r of tracked) {
      if (r.loopKey === prev) cur++;
      else { cur = 1; prev = r.loopKey; }
      if (cur > max) max = cur;
    }
    expect(max).toBe(805);
  });
});

describeIf("阶段1 P0：真实序列 → 首次 abort 在 idx37 + 逐步 streak", () => {
  test("真实序列首次 abort 恰好在 idx37（tracked 口径）", () => {
    const { firstAbortIdx, abortSignal } = replay(REAL);
    expect(firstAbortIdx).toBe(37);
    expect(abortSignal).not.toBeNull();
    expect(abortSignal.type).toBe("repeated_no_progress");
    expect(abortSignal.stage).toBe("abort");
    expect(abortSignal.action).toBe("stop");
  });

  test("逐步 streak：idx34=6 / idx40=12 / idx100=72 / idx500=472", () => {
    const { streaks } = replay(REAL);
    // tracked idx = streaks 数组下标
    expect(streaks[34]).toBe(6);
    expect(streaks[40]).toBe(12);
    expect(streaks[100]).toBe(72);
    expect(streaks[500]).toBe(472);
  });

  test("805 段与 249 段都被挡住：abort 远早于段尾", () => {
    const { firstAbortIdx } = replay(REAL);
    // 805 段 tracked idx 29..833，249 段 837..1085；首次 abort 应在 805 段早期
    expect(firstAbortIdx!).toBeGreaterThanOrEqual(29);
    expect(firstAbortIdx!).toBeLessThan(40); // 第 37 次左右，远早于段尾 833/1085
  });
});

describeIf("阶段1 负向：健康会话 0 事件 + hfp 非死代码", () => {
  test("健康会话 fixture → 0 doom 事件", () => {
    const recs = healthy.records as any as Rec[];
    const { eventCount } = replay(recs);
    expect(eventCount).toBe(0);
  });

  test("健康会话 hfp 确实判真 ≥1 次（排除 hfp 是死代码）", () => {
    const recs = healthy.records as any as Rec[];
    const { hfpCount } = replay(recs);
    // 健康会话有 todo 真实推进（comp 0→1→2→3），hasForwardProgress 必须判真；
    // 真实卡死序列里 hfp 全程 0 次，若这里仍 0 次则说明 hfp 逻辑从未生效。
    expect(hfpCount).toBeGreaterThanOrEqual(1);
  });

  test("真实卡死序列：hfp 只在早期状态爬升判真，805 段不再判真", () => {
    const { hfpCount } = replay(REAL);
    // 真实序列 idx0(comp0)→idx8(comp1)→idx10(comp2) 是同一清单的真实进展，hfp 应判真；
    // idx29 起 805 段内容一字未改、completed 恒 2 → 不再判真，闸门才能累积到 abort。
    // 所以总数应等于早期爬升次数（0/1→2 共 2 次），是个小数字，绝不是随 805 段增长。
    expect(hfpCount).toBeGreaterThanOrEqual(1);
    expect(hfpCount).toBeLessThanOrEqual(3);
  });
});

describeIf("阶段1 负向：任意工具同 loopKey 连续 9 次 → abort", () => {
  test("非 todo 工具（bash）同 loopKey 连续 9 次成功 → abort", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000 });
    let aborted = false;
    for (let i = 0; i < PENDING_DOOM_LOOP_ABORT_THRESHOLD + 2; i++) {
      tracker.observe("bash", "bash:sig:same", null, false);
      const sig = tracker.check();
      if (sig?.stage === "abort") aborted = true;
    }
    expect(aborted).toBe(true);
  });
});

describeIf("阶段1 负向：会话级计数不被 turn 边界打断", () => {
  test("跨 turn / 自动续跑 / messages 重排后 streak 不归零", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000 });
    for (let i = 0; i < 6; i++) tracker.observe("todo_write", "nts:same", null, false);
    const before = tracker.currentStreak();
    expect(before).toBe(6);
    // 模拟 turn 边界：只重置每轮预算字段，不动会话级 streak
    tracker.onTurnBoundary();
    expect(tracker.currentStreak()).toBe(6); // 会话级不归零
    // 续跑后再来 3 次 → 达到 9 应 abort
    let aborted = false;
    for (let i = 0; i < 3; i++) {
      tracker.observe("todo_write", "nts:same", null, false);
      if (tracker.check()?.stage === "abort") aborted = true;
    }
    expect(aborted).toBe(true);
  });
});

describeIf("阶段1 已知限制（如实记录，不修）", () => {
  test("纯措辞改动（content 文本变化）→ loopKey 变化 → streak 归零（本阶段已知限制，阶段4处理）", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000 });
    for (let i = 0; i < 6; i++) tracker.observe("todo_write", "nts:phraseA", null, false);
    expect(tracker.currentStreak()).toBe(6);
    // 模型把 content 改了措辞 → 主键 hash 变化 → 视为新循环
    tracker.observe("todo_write", "nts:phraseB", null, false);
    expect(tracker.currentStreak()).toBe(1); // 绕过成功：streak 被重置
  });
});
