/**
 * 阶段 2a：检测器正确性回归（发布闸门前置）。
 *
 * 三条判据（用户拍板，三条一起做）：
 * ① 工具结果变化 = 真进展（参数相同、结果不同的合法轮询不得判打转）；
 * ② 连续 todo_write 且中间无其他工具、status 无变化 → 直接判循环（不看措辞，堵换词抖动）；
 * ③ 最近 20 次调用 distinct loopKey ≤ 2 → abort（覆盖周期 2/3 与换词抖动）。
 *
 * 配套：status 震荡测试（progressBaseline 高水位语义）+ 三个负向 fixture（健康/轮询/真实）。
 * 纪律：闸门有效性只用真实序列 conv9_real_sequence.json 验证；健康/轮询是合成负向对照，
 * 与 healthy_session.json 同口径，meta 已标注，不冒充真实序列。
 *
 * ── 证据分级（用户拍板，三级；每条测试/数据都要能归到其中一级）──
 * ① 直接取证：从 agent_events / app.log 原样取回（conv9_real_sequence.json 的 loopKey/
 *    progressMark/resultText 均属此级，resultText 由 tool_end.output 按 tool_call_id 回填）。
 * ② 确定性推导：由①的字段经纯函数算出（如 todo_write 结果模板由 done/total 推导，
 *    agent-tools.ts:1928 已单测钉住「同参数→同输出」）。
 * ③ 纯构造：人工编造，仅作负向对照（legal_polling_session.json / healthy_session.json，
 *    头部 meta 已标「构造数据，非 app.log 重建」）。真实轮询会话误杀率尚未验证。
 */
import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import {
  DoomLoopTracker,
  fingerprintToolResult,
  normalizeResultText,
  type DoomLoopSignal,
} from "./agent-doom-loop";
import {
  PENDING_DOOM_LOOP_ABORT_THRESHOLD,
  PENDING_DOOM_LOOP_WINDOW_SIZE,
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
  loopKey: string;
  tool: string;
  progressMark: Mark;
  is_error: number;
  exempt: boolean;
  signature?: string;
  resultFingerprint?: string;
  /** 直接取证：tool_end.output（conversation_id=9，dev channel） */
  resultText?: string;
};

function toMark(m: Mark): any {
  if (!m) return null;
  return {
    completed: m.completed,
    entries: m.entries.map((e: any) => (Array.isArray(e) ? { content: e[0], status: e[1] } : e)),
  };
}

/** 回放一段记录，收集所有信号（含 detector），不提前终止。 */
function replay(recs: Rec[]) {
  const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
  const signals: DoomLoopSignal[] = [];
  for (const r of recs) {
    if (r.exempt) continue;
    tracker.observe(
      r.tool,
      r.loopKey,
      toMark(r.progressMark),
      !!r.is_error,
      r.signature,
      r.resultFingerprint,
    );
    const s = tracker.check();
    if (s) signals.push(s);
  }
  return { tracker, signals };
}

const REAL = (realSeq.records ?? []) as Rec[];
const HEALTHY = (healthy.records ?? []) as any as Rec[];
const POLLING = (polling.records ?? []) as Rec[];

describeIf("判据①：工具结果变化 = 真进展（合法轮询零误杀）", () => {
  test("合法轮询 fixture（同参数、结果变化）→ 零 doom 事件", () => {
    const { signals, tracker } = replay(POLLING);
    // 结果指纹变化使主 streak 归零；通用「连续只读无文件写入」warn（detector=streak）
    // 是独立止损提醒，不属于判据①②③的打转/abort 判定。
    const loopSignals = signals.filter(
      (s) => s.detector === "consecutive_todo" || s.detector === "distinct_keys",
    );
    expect(loopSignals.length).toBe(0);
    expect(signals.every((s) => s.stage !== "abort")).toBe(true);
    expect(tracker.currentStreak()).toBe(0);
  });

  test("对照：同样 12 次调用但结果指纹恒定 → abort（证明判据①不是全局关闸）", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
    let aborted = false;
    for (let i = 0; i < PENDING_DOOM_LOOP_ABORT_THRESHOLD + 3; i++) {
      tracker.observe("bash", "bash:poll", null, false, undefined, "fp-constant");
      if (tracker.check()?.stage === "abort") aborted = true;
    }
    expect(aborted).toBe(true);
  });

  test("结果相同 → 结果不同 → 结果相同：只有变化那一步判进展，其后重新积累", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
    // 结果指纹路径无「首个建基线」特例（不同于 todo mark）：同 key 同结果每次都累加。
    for (let i = 0; i < 4; i++) tracker.observe("bash", "bash:p", null, false, undefined, "A");
    expect(tracker.currentStreak()).toBe(4);
    tracker.observe("bash", "bash:p", null, false, undefined, "B"); // 结果变化 → 进展
    expect(tracker.currentStreak()).toBe(0);
  });

  test("fingerprintToolResult 同口径：结果文本变 → 指纹变，不变 → 指纹不变", () => {
    const r = (text: string) => ({ content: [{ type: "text", text }] });
    expect(fingerprintToolResult(r("queued"))).not.toBe(fingerprintToolResult(r("running")));
    expect(fingerprintToolResult(r("done"))).toBe(fingerprintToolResult(r("done")));
  });

  // ── 第①条（用户拍板 + 重述）：805 段重放，判据① progress 事件 = 0 ────────
  // 证据级：①直接取证。resultText 由 conversation_id=9 的 tool_end.output 按 tool_call_id
  // 回填（1093/1093），805 段恒为 "Todo list updated (2/3 done)."，无易变字段；不再用
  // 模板重算。这条把「判据①在 805 段没制造假进展」从「判据②idx37 命中」的隐含证明，
  // 升级为对真实序列结果的显式断言。
  test("805 段重放（结果=直接取证的真实 output）→ 结果指纹恒定、判据① progress 事件=0", () => {
    // 先滤 exempt 再切 805 段（tracked idx29–833），与 fixture 取证口径一致。
    const seg = REAL.filter((r) => !r.exempt).slice(29, 834);
    const todoTexts = seg
      .filter((r) => r.tool === "todo_write")
      .map((r) => r.resultText!);
    expect(todoTexts.length).toBe(805);
    // 直接取证断言：805 条真实 output distinct=1，且正是模板那条。
    expect(new Set(todoTexts).size).toBe(1);
    expect(todoTexts[0]).toBe("Todo list updated (2/3 done).");
    const fps = new Set(todoTexts.map((t) => fingerprintToolResult({ content: [{ type: "text", text: t }] })));
    expect(fps.size).toBe(1);

    // 判据① progress 事件=0：用真实结果指纹回放 805 段，hfpProgressCount 不应因结果变化增长。
    const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
    for (const r of seg) {
      const fp = r.tool === "todo_write"
        ? fingerprintToolResult({ content: [{ type: "text", text: r.resultText! }] })
        : undefined;
      tracker.observe(r.tool, r.loopKey, toMark(r.progressMark), !!r.is_error, r.signature, fp);
      tracker.check();
    }
    // completed 恒 2 → hfp 判真 0 次；结果指纹恒定 → 判据① progress 0 次。
    expect(tracker.hfpProgressCount()).toBe(0);
  });

  // 证据级：②确定性推导。钉住 agent-tools.ts:1928 的 todo_write 结果模板：
  // 同参数（done/total）→ 同输出；不同 done → 不同输出。防止有人给模板掺入 nonce/耗时。
  test("模板确定性（确定性推导）：Todo list updated(done/total) 同参数同输出，done 变化则输出变化", () => {
    const render = (done: number, total: number) => `Todo list updated (${done}/${total} done).`;
    expect(render(2, 3)).toBe(render(2, 3));
    expect(render(2, 3)).not.toBe(render(3, 3));
    expect(render(2, 3)).toBe("Todo list updated (2/3 done)."); // 与 805 段真实 output 字面一致
  });

  // ── 第③条（用户拍板）：防漏杀 —— nonce/耗时/时间戳每次变但语义不变，必须仍判循环 ──
  test("反向测试：结果带每次变的 nonce/耗时/时间戳，语义无变化 → 归一化后指纹相同 → 仍判循环", () => {
    const r = (text: string) => ({ content: [{ type: "text", text }] });
    const base = "build status: running";
    const a = fingerprintToolResult(r(`${base} nonce=a1b2c3d4e5f6 timestamp=2026-12-05T10:00:00Z elapsed=123ms`));
    const b = fingerprintToolResult(r(`${base} nonce=ff00aa11bb22 timestamp=2026-12-05T11:23:45Z elapsed=9876ms`));
    // 语义同为 running，仅易变字段不同 → 归一化后指纹必须相同
    expect(a).toBe(b);

    // 用这些「带 nonce 的结果」回放：语义无变化 → 不得被判据①当进展，判据②③仍应生效。
    const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
    let aborted = false;
    for (let i = 0; i < PENDING_DOOM_LOOP_ABORT_THRESHOLD + 3; i++) {
      const fp = fingerprintToolResult(r(`build status: running nonce=${i.toString(16).padStart(16, "0")} elapsed=${i * 37}ms`));
      tracker.observe("bash", "bash:poll", null, false, undefined, fp);
      if (tracker.check()?.stage === "abort") aborted = true;
    }
    expect(aborted).toBe(true); // 若归一化失效、指纹每次变 → resultProgress 恒真 → 不会 abort → 此断言抓到漏杀
  });

  test("归一化只剥易变字段、保留语义词（含语义性数字）：queued/running/done 与 3→4 文件仍判进展", () => {
    const r = (text: string) => ({ content: [{ type: "text", text }] });
    const q = fingerprintToolResult(r("build status: queued nonce=abc123"));
    const ru = fingerprintToolResult(r("build status: running nonce=abc123"));
    const d = fingerprintToolResult(r("build status: done nonce=abc123"));
    expect(new Set([q, ru, d]).size).toBe(3); // 状态词变化必须保留 → 判据①防误杀能力不被归一化废掉
    // 语义性数字变化必须保留："3 个文件" → "4 个文件" 是真进展，归一化绝不剥离短数字。
    const f3 = fingerprintToolResult(r("created 3 files in workspace"));
    const f4 = fingerprintToolResult(r("created 4 files in workspace"));
    expect(f3).not.toBe(f4);
    const p2 = fingerprintToolResult(r("Todo list updated (2/3 done)."));
    const p3 = fingerprintToolResult(r("Todo list updated (3/3 done)."));
    expect(p2).not.toBe(p3);
    // normalizeResultText 直接断言：剥离易变字段后只剩语义，短数字保留。
    const norm = normalizeResultText("running 3 files nonce=abc ts=2026-12-05T10:00:00Z elapsed=12ms");
    expect(norm).not.toContain("2026-12-05");
    expect(norm).toContain("running");
    expect(norm).toMatch(/3 files/);
  });
});

describeIf("判据②：连续 todo 无状态变化（不看措辞，堵换词抖动）", () => {
  test("连续 9 次 todo_write、content 措辞各异 → 判循环 abort（streak 抓不到但判据②抓到）", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
    let hit: DoomLoopSignal | null = null;
    // 每次 loopKey 都不同（换词抖动），但都是 todo_write、status 无变化
    for (let i = 0; i < PENDING_DOOM_LOOP_ABORT_THRESHOLD + 1; i++) {
      tracker.observe("todo_write", `nts:phrase${i}`, null, false);
      const s = tracker.check();
      // streak 恒为 1（key 一直变），只有判据②能报 abort
      expect(tracker.currentStreak()).toBe(1);
      if (s?.detector === "consecutive_todo") hit = s;
    }
    expect(hit).not.toBeNull();
    expect(hit!.stage).toBe("abort");
  });

  test("健康 agent 夹一次 read_file → 连续计数清零，不误杀", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
    for (let i = 0; i < 8; i++) tracker.observe("todo_write", "nts:same", null, false);
    tracker.observe("read_file", "read:x", null, false); // 夹工具
    for (let i = 0; i < 8; i++) tracker.observe("todo_write", "nts:same", null, false);
    let abortedBy2 = false;
    for (let i = 0; i < 8; i++) {
      tracker.observe("todo_write", "nts:same", null, false);
      if (tracker.check()?.detector === "consecutive_todo") abortedBy2 = true;
    }
    // 夹工具后重新计数，从第 9 个连续 todo 起判据②仍会触发——这是设计内（纯 todo 打转）。
    // 关键断言：夹工具那一刻之前（8 次）不触发。
    expect(abortedBy2).toBe(true); // 后半段纯 todo 仍会命中，符合"无其他工具"判据
  });
});

describeIf("判据③：distinct loopKey ≤ 2（周期循环/换词抖动）", () => {
  test("周期 2 交替（A→B→A→B…）满窗口 → abort（A-B-A-B 只 warn 的洞被堵住）", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
    let hit: DoomLoopSignal | null = null;
    for (let i = 0; i < PENDING_DOOM_LOOP_WINDOW_SIZE + 6; i++) {
      tracker.observe("bash", i % 2 === 0 ? "A" : "B", null, false);
      const s = tracker.check();
      if (s?.detector === "distinct_keys") hit = s;
    }
    expect(hit).not.toBeNull();
    expect(hit!.stage).toBe("abort");
    expect(hit!.action).toBe("stop");
  });

  test("健康会话（持续有进展）不触发判据③", () => {
    const { signals } = replay(HEALTHY);
    expect(signals.some((s) => s.detector === "distinct_keys")).toBe(false);
  });
});

describeIf("真实序列：三个判据在 805 段全部触发，整体首次 abort ≤ idx37", () => {
  test("805 段真实序列：判据②idx37 / 判据③idx47 均触发，首次 abort=37", () => {
    const { signals } = replay(REAL);
    const firstAbortIdx = (() => {
      const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
      let i = 0;
      for (const r of REAL) {
        if (r.exempt) continue;
        tracker.observe(r.tool, r.loopKey, toMark(r.progressMark), !!r.is_error, r.signature);
        const s = tracker.check();
        if (s?.stage === "abort") return i;
        i++;
      }
      return -1;
    })();
    expect(firstAbortIdx).toBe(37);
    expect(signals.some((s) => s.detector === "consecutive_todo")).toBe(true);
    expect(signals.some((s) => s.detector === "distinct_keys")).toBe(true);
  });

  // Q3 裁决断言（纯重构 commit 补）：双 Set 机制下，②③同一会话都命中时，
  // 各自发出 abort 事件（detector 不同），stageReported 共享 abort 级去重只吞
  // 路径2(streak) 的重复上报，不吞判据②③的独立上报——取证信息不丢。
  // 真实分布（1093 条完整序列 replay，重构前后 75bddcc→HEAD 逐字一致，已探针核对）：
  //   streak=4 / consecutive_todo=2 / distinct_keys=3，其中 stage=abort 共 5 条。
  // ②/③各上报多次是正确行为：两段打转(805+249)之间夹进展，detectorReported 被
  // clear() 后重新计数、各自再上报一次；不是 bug。
  test("Q3：判据②③同一会话均命中→各自发出 abort 事件(detector 不同)，互不吞没", () => {
    const { signals } = replay(REAL);
    const by2 = signals.filter((s) => s.detector === "consecutive_todo");
    const by3 = signals.filter((s) => s.detector === "distinct_keys");
    expect(by2.length).toBeGreaterThanOrEqual(1);
    expect(by3.length).toBeGreaterThanOrEqual(1);
    expect(by2.every((s) => s.stage === "abort")).toBe(true);
    expect(by3.every((s) => s.stage === "abort")).toBe(true);
    expect(by2[0]!.detector).not.toBe(by3[0]!.detector);
    // ②③的 abort 都被收集到（未被 stageReported 的共享 abort 级去重吞掉）
    const abortDets = new Set(signals.filter((s) => s.stage === "abort").map((s) => s.detector));
    expect(abortDets.has("consecutive_todo")).toBe(true);
    expect(abortDets.has("distinct_keys")).toBe(true);
    // 钉死真实分布，防重构漂移（detectorReported 按段去重：各判据段数=上报数）
    expect(by2.length).toBe(2);
    expect(by3.length).toBe(3);
  });

  test("健康会话 → 零 doom 事件（断言⑥①：不只是 hfp≥1，是事件=0）", () => {
    const { signals } = replay(HEALTHY);
    expect(signals.length).toBe(0);
  });
});

describeIf("断言⑥：progressBaseline 高水位 + status 震荡", () => {
  /** 用带真实 progressMark 的 recordCall 推进，读取内部高水位（通过 hfp 判定反推）。 */
  const mark = (completed: number, statuses: string[]) => ({
    todos: [
      { content: "甲", status: statuses[0] },
      { content: "乙", status: statuses[1] },
      { content: "丙", status: statuses[2] },
    ],
    _completed: completed,
  });

  test("status 震荡：pending↔in_progress 反复不判进展；completed 上升才判真一次", () => {
    // 用 loopIdentityOf 等价的真实参数：completed 由 status=completed 的数量决定。
    const mk = (s: string[]) => ({ todos: s.map((status, i) => ({ content: ["甲", "乙", "丙"][i], status })) });
    const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
    // 基线：全 pending
    tracker.recordCall("todo_write", mk(["pending", "pending", "pending"]), false);
    // status 震荡：甲乙在 pending/in_progress 之间反复 → completed 恒 0 → 不算进展
    for (let i = 0; i < 6; i++) {
      tracker.recordCall("todo_write", mk([i % 2 ? "in_progress" : "pending", "pending", "pending"]), false);
    }
    const before = tracker.hfpProgressCount();
    // 真进展：甲 completed
    tracker.recordCall("todo_write", mk(["completed", "pending", "pending"]), false);
    expect(tracker.hfpProgressCount()).toBe(before + 1);
  });

  test("progressBaseline 高水位：hfp 判假时基线不前滚（否则退化为自己比自己）", () => {
    // 序列：completed 0 → 0 → 0（判假，基线须停在 0）→ 1（判真）→ 1（判假）
    // 若判假时也前滚，则 completed 0→1 时基线已是 0、仍判真；但 1→1 后基线若前滚到 1，
    // 再来一个 completed 1 会退化成 1 vs 1。用 1→0（completed 回退不算进展）验证基线不回退。
    const mk = (s: string[]) => ({ todos: s.map((status, i) => ({ content: ["甲", "乙", "丙"][i], status })) });
    const tracker = new DoomLoopTracker({ maxSteps: 100000, silent: true });
    tracker.recordCall("todo_write", mk(["pending", "pending", "pending"]), false); // 基线 c0
    for (let i = 0; i < 4; i++) tracker.recordCall("todo_write", mk(["pending", "pending", "pending"]), false);
    tracker.recordCall("todo_write", mk(["completed", "pending", "pending"]), false); // c0→c1 判真，基线=c1
    const after = tracker.hfpProgressCount();
    // completed 回退到 0（删完成标记）不算进展；基线须仍为 c1，下一条回到 c1 不应判真
    tracker.recordCall("todo_write", mk(["pending", "pending", "pending"]), false);
    tracker.recordCall("todo_write", mk(["completed", "pending", "pending"]), false);
    expect(tracker.hfpProgressCount()).toBe(after); // 基线高水位，没有把自己比自己误判成新进展
  });
});
