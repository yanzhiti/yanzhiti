import { describe, expect, test } from "bun:test";
import {
  DoomLoopTracker,
  doomLoopBreakPrompt,
  buildHandoffCard,
  renderHandoffCard,
  DEFAULT_AGENT_NO_PROGRESS_LIMIT,
} from "./agent-doom-loop";

// 第七批 M4：无进度止损闸门——连续 N 次调用无 todo 状态变化、无文件写入时提前交接。
describe("M4 无进度止损闸门", () => {
  test("默认值是 40", () => {
    expect(DEFAULT_AGENT_NO_PROGRESS_LIMIT).toBe(40);
  });

  test("连续无进度调用达 limit → 触发 no_progress_limit（stop）", () => {
    const LIMIT = 5;
    const tracker = new DoomLoopTracker({
      repeatThreshold: 999,
      noProgressThreshold: 999,
      maxSteps: 1000,
      noProgressCallLimit: LIMIT,
      silent: true,
    });
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < LIMIT; i++) {
      // 每次换不同 loopKey，避免触发其他重复判据；且无 hfp、无文件写入
      tracker.recordCall("list_dir", { path: `dir-${i}` }, false);
      signal = tracker.check();
    }
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("no_progress_limit");
    expect(signal!.action).toBe("stop");
    const prompt = doomLoopBreakPrompt(signal!);
    expect(prompt).toContain("无进度止损");
  });

  test("中途有文件写入 → 计数清零，不断言触发", () => {
    const LIMIT = 5;
    const tracker = new DoomLoopTracker({
      repeatThreshold: 999,
      noProgressThreshold: 999,
      maxSteps: 1000,
      noProgressCallLimit: LIMIT,
      silent: true,
    });
    for (let i = 0; i < LIMIT - 1; i++) {
      tracker.recordCall("list_dir", { path: `dir-${i}` }, false);
    }
    // 一次文件写入 = 有实质进展，清零
    tracker.recordCall("write_file", { path: "docs/note.md", content: "x" }, false);
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < LIMIT - 1; i++) {
      tracker.recordCall("list_dir", { path: `dir2-${i}` }, false);
      signal = tracker.check();
    }
    expect(signal?.type ?? null).not.toBe("no_progress_limit");
  });

  test('M4-bugfix: no_progress_limit 交接卡诊断行显示【真实阈值】，不写死 9', () => {
    // 回归：conv44 的交接卡曾显示「连续无进展 41 次（阈值 9）」——41 与 9 自相矛盾。
    // no_progress_limit 的真实阈值来自 AGENT_NO_PROGRESS_LIMIT（默认 40，可配），
    // 与 repeated_no_progress 的阈值 9 是两个不同判据，不能混用。
    const LIMIT = 7; // 故意既不是 9 也不是默认 40
    const tracker = new DoomLoopTracker({
      repeatThreshold: 999,
      noProgressThreshold: 999,
      maxSteps: 1000,
      noProgressCallLimit: LIMIT,
      silent: true,
    });
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < LIMIT; i++) {
      tracker.recordCall("list_dir", { path: `dir-${i}` }, false);
      signal = tracker.check();
    }
    expect(signal!.type).toBe("no_progress_limit");
    const text = renderHandoffCard(buildHandoffCard(signal!));
    // 必须显示真实配置的阈值
    expect(text).toContain(`阈值 ${LIMIT}`);
    // 绝不能再套用 repeated_no_progress 的写死 9
    expect(text).not.toContain("阈值 9");
  });

  test('闭环复现 conv44：默认阈值40（不传参）+ 落库JSON往返，诊断行仍显示真实阈值', () => {
    // 完全复刻 conv44 场景：不传 noProgressCallLimit，走默认 40；连续只读调用直到止损。
    const tracker = new DoomLoopTracker({
      repeatThreshold: 999,
      noProgressThreshold: 999,
      maxSteps: 1000,
      silent: true,
    });
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i <= DEFAULT_AGENT_NO_PROGRESS_LIMIT; i++) {
      tracker.recordCall("search_history", { query: `q-${i}` }, false);
      // 闸门命中后 noProgressReported=true，后续 check() 幂等返回 null；只记录首次命中信号
      const s = tracker.check();
      if (s) signal = s;
    }
    expect(signal!.type).toBe("no_progress_limit");
    expect(signal!.limit).toBe(DEFAULT_AGENT_NO_PROGRESS_LIMIT);
    expect(signal!.streak).toBe(DEFAULT_AGENT_NO_PROGRESS_LIMIT);
    // 模拟真实落库链路：card 序列化进 db 再读出（agent.ts forcedHandoffCard 路径）
    const card = buildHandoffCard(signal!);
    const fromDb = JSON.parse(JSON.stringify(card));
    const text = renderHandoffCard(fromDb);
    // conv44 当时错误显示「41 次（阈值 9）」；修复后必须是「N 次（阈值 40）」
    expect(text).toContain(`阈值 ${DEFAULT_AGENT_NO_PROGRESS_LIMIT}`);
    expect(text).not.toContain("阈值 9");
    expect(text).toContain("无进度止损");
    expect(text).toContain("未识别到固定模式");
  });

  test('no_progress_limit 的交接卡含无进度止损文案', () => {
    const signal = {
      type: "no_progress_limit" as const,
      action: "stop" as const,
      reason: "连续 40 次调用无 todo 状态变化、无文件写入（无进度止损）",
    };
    const card = buildHandoffCard(signal);
    expect(renderHandoffCard(card)).toContain("无进度止损");
  });

  test("G1: no_progress_limit signal 三字段有实际值（streak/loopKey/stage），无占位符", () => {
    const LIMIT = 6;
    const tracker = new DoomLoopTracker({
      repeatThreshold: 999,
      noProgressThreshold: 999,
      maxSteps: 1000,
      noProgressCallLimit: LIMIT,
      silent: true,
    });
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < LIMIT; i++) {
      tracker.recordCall("list_dir", { path: `dir-${i}` }, false);
      signal = tracker.check();
    }
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("no_progress_limit");
    // 三字段必须有实际值，不能再是 undefined/null
    expect(typeof signal!.streak).toBe("number");
    expect(signal!.streak).toBe(LIMIT);
    expect(signal!.loopKey).toBeTruthy();
    expect(signal!.stage).toBe("abort");
    // 交接卡渲染：诊断行不得再出现 ? / - 占位符
    const card = buildHandoffCard(signal!);
    expect(card.streak).toBe(LIMIT);
    expect(card.loopKey).toBeTruthy();
    expect(card.stage).toBe("abort");
    const text = renderHandoffCard(card);
    expect(text).toContain(`连续无进展 ${LIMIT} 次`);
    expect(text).toContain("未识别到固定模式");
    expect(text).not.toContain("循环标识 `-`");
    expect(text).not.toContain("stage=-");
  });

  test("G2: no_progress_limit 建议文案不再诱导发新消息重置计数，改为新会话写明文件与路径", () => {
    const signal = {
      type: "no_progress_limit" as const,
      action: "stop" as const,
      reason: "连续 40 次调用无 todo 状态变化、无文件写入（无进度止损）",
    };
    const card = buildHandoffCard(signal);
    const text = renderHandoffCard(card);
    // 旧文案必须消失（会诱导用户原地重试、重复循环）
    expect(text).not.toContain("发新消息重置计数后换策略重试");
    // 新文案：直接发送"继续"会重置计数并可能重复同样循环；如需继续用新会话写明文件/路径
    expect(text).toContain("继续");
    expect(text).toContain("重置计数");
    expect(text).toContain("重复同样");
    expect(text).toContain("新会话");
    expect(text).toContain("路径");
  });

  test("低于 limit 不触发", () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 999,
      noProgressThreshold: 999,
      maxSteps: 1000,
      noProgressCallLimit: 5,
      silent: true,
    });
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < 4; i++) {
      tracker.recordCall("list_dir", { path: `dir-${i}` }, false);
      signal = tracker.check();
    }
    expect(signal?.type ?? null).not.toBe("no_progress_limit");
  });

  // 第十一批 F1：M4 计数只认工作区内文件写入。
  // 构造数据（非 app.log 重建）：交替 todo_write(completed 递增) + 只读 bash，
  // 模拟 conv33「todo 变化 + 只读探查但零文件产出」的打转形态。
  function makeTodoArgs(completed: number): Record<string, unknown> {
    return {
      todos: [
        { content: "探查目录结构", status: completed >= 1 ? "completed" : "in_progress" },
        { content: "梳理核心模块", status: completed >= 2 ? "completed" : "in_progress" },
        { content: "写学习笔记", status: completed >= 3 ? "completed" : "in_progress" },
      ],
    };
  }

  function newTracker(limit: number) {
    return new DoomLoopTracker({
      repeatThreshold: 999,
      noProgressThreshold: 999,
      maxSteps: 100000,
      noProgressCallLimit: limit,
      silent: true,
    });
  }

  test("F1(红): 同参数只读 bash + 每次结果指纹变化，仍应触发止损（结果变化不再算进度）", () => {
    const LIMIT = 6;
    const tracker = newTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    // 模拟 conv33：反复跑同一条只读探查命令，每次输出略有不同（旧判据 resultProgress 每次重置计数）。
    for (let i = 0; i < LIMIT + 5; i++) {
      tracker.recordCall("bash", { command: "dir docs" }, false, "D:/proj", `fp-${i}`);
      signal = tracker.check();
      // 止损上报一次后 noProgressReported 置位，后续 check 返回 null —— 命中即停。
      if (signal?.type === "no_progress_limit") break;
    }
    expect(signal?.type).toBe("no_progress_limit");
  });

  test("F1: 交替 todo_write(completed 递增) + 只读 bash 也应触发止损（todo 变化不再重置计数）", () => {
    const LIMIT = 6;
    const tracker = newTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < 20; i++) {
      if (i % 2 === 0) {
        tracker.recordCall("todo_write", makeTodoArgs(Math.min(3, i / 2 + 1)), false);
      } else {
        tracker.recordCall("bash", { command: `dir docs-${i}` }, false);
      }
      signal = tracker.check();
      if (signal?.type === "no_progress_limit") break;
    }
    expect(signal?.type).toBe("no_progress_limit");
  });

  test("F1: 序列中 1 次文件写入 → 计数清零，不触发止损", () => {
    const LIMIT = 5;
    const tracker = newTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    // 前 LIMIT-1 次只读 → 计数 LIMIT-1；第 LIMIT 次写文件 → 归零；再 LIMIT-1 次只读 → 峰值 LIMIT-1 < LIMIT。
    for (let i = 0; i < 2 * LIMIT - 1; i++) {
      if (i === LIMIT - 1) {
        tracker.recordCall("write_file", { path: "docs/note.md", content: "x" }, false);
      } else {
        tracker.recordCall("bash", { command: `dir docs-${i}` }, false);
      }
      signal = tracker.check();
    }
    expect(signal?.type ?? null).not.toBe("no_progress_limit");
  });

  // ── conv44 修复：no_progress 分级纠正（换 query 只读、loopKey 每次不同也能中途提醒）──
  test('G1(红): 换query只读序列 → 第8次warn、第16次block、第40次stop兜底', () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 999,
      noProgressThreshold: 999, // 关掉 streak 路径，确保命中的是 no_progress 分级
      maxSteps: 1000,
      noProgressCallLimit: 40,
      noProgressWarnAt: 8,
      noProgressBlockAt: 16,
      silent: true,
    });
    const stages: Record<number, ReturnType<typeof tracker.check>> = {};
    for (let i = 1; i <= 40; i++) {
      tracker.recordCall("search_history", { query: `q-${i}` }, false);
      const sig = tracker.check();
      if (sig) stages[i] = sig;
    }
    expect(stages[8]?.type).toBe("repeated_no_progress");
    expect(stages[8]?.stage).toBe("warn");
    expect(stages[8]?.action).toBe("warn");
    expect(stages[16]?.stage).toBe("block");
    expect(stages[16]?.action).toBe("interrupt");
    expect(stages[40]?.type).toBe("no_progress_limit");
    expect(stages[40]?.action).toBe("stop");
  });

  test('G2(红): no_progress 纠正消息点名停止检索去写文件', () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 999, noProgressThreshold: 999, maxSteps: 1000,
      noProgressCallLimit: 40, noProgressWarnAt: 3, noProgressBlockAt: 6, silent: true,
    });
    let sig: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < 3; i++) {
      tracker.recordCall("glob", { pattern: `docs/a${i}*.md` }, false);
      sig = tracker.check();
    }
    const prompt = doomLoopBreakPrompt(sig!);
    expect(prompt).toContain("写入");
    expect(prompt).toContain("文件");
    expect(prompt).toContain("停止检索");
  });

  test('G3(红): 中途文件写入 → no_progress 分级纠正计数清零，warn 不再触发', () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 999, noProgressThreshold: 999, maxSteps: 1000,
      noProgressCallLimit: 40, noProgressWarnAt: 5, noProgressBlockAt: 10, silent: true,
    });
    let sawWarn = false;
    for (let i = 0; i < 4; i++) {
      tracker.recordCall("glob", { pattern: `p${i}` }, false);
      if (tracker.check()?.stage === "warn") sawWarn = true;
    }
    tracker.recordCall("write_file", { path: "docs/note.md", content: "x" }, false);
    tracker.check();
    for (let i = 0; i < 4; i++) {
      tracker.recordCall("glob", { pattern: `z${i}` }, false);
      if (tracker.check()?.stage === "warn") sawWarn = true;
    }
    expect(sawWarn).toBe(false);
  });

  // ── A 方案（conv44 端到端验收暴露）：路径归一的读工具，结果变化=翻页遍历，不算死循环 ──
  test('A(红): 分段读同一文件、每段结果不同 → 不触发 repeated_no_progress', () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 1000, silent: true,
    });
    // 同一文件、不同 offset、每段读到不同内容（结果指纹各异）→ 真遍历
    let aborted = false;
    for (let i = 0; i < 12; i++) {
      tracker.recordCall("read_file", { path: "docs/big.ts", offset: i * 100, limit: 100 }, false, undefined, `fp-page-${i}`);
      if (tracker.check()?.stage === "abort") aborted = true;
    }
    // 不应被判成"同一操作连续 9 次无进展"
    expect(aborted).toBe(false);
  });

  test('A(红): 反复读同一文件、结果完全相同 → 仍触发 repeated_no_progress（防翻页绕过）', () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 1000, silent: true,
    });
    let aborted = false;
    for (let i = 0; i < 12; i++) {
      tracker.recordCall("read_file", { path: "docs/big.ts", offset: 0, limit: 100 }, false, undefined, "fp-same");
      if (tracker.check()?.stage === "abort") aborted = true;
    }
    expect(aborted).toBe(true);
  });

  test("conv60: 反复写同一文件同样内容（指纹相同）+ 中间夹 read → no_progress_limit 止损", () => {
    // 实测 conv60：write_file 反复写"任务2完成。" 6 次、指纹恒为 ccba9863，
    // 旧逻辑每次写入都清零 noProgressCallStreak → 闸门永不触发、任务写完还无限循环。
    const LIMIT = 6;
    const tracker = newTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < LIMIT; i++) {
      // 交替写同内容 + 读验证，模拟"写完→读确认→再写"的死循环
      tracker.recordCall("write_file", { path: "task2-write.txt", content: "任务2完成。" }, false, undefined, "ccba9863");
      signal = tracker.check();
      if (signal?.type === "no_progress_limit") break;
      tracker.recordCall("read_file", { path: "task2-write.txt" }, false, undefined, `read-${i}`);
      signal = tracker.check();
      if (signal?.type === "no_progress_limit") break;
    }
    expect(signal?.type).toBe("no_progress_limit");
    expect(signal?.action).toBe("stop");
  });

  test("conv60 防误杀：连续写不同内容（指纹变化）不清零，不触发止损", () => {
    const LIMIT = 6;
    const tracker = newTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < LIMIT - 1; i++) {
      tracker.recordCall("write_file", { path: `note-${i}.md`, content: `content-${i}` }, false, undefined, `fp-${i}`);
      signal = tracker.check();
    }
    expect(signal?.type ?? null).not.toBe("no_progress_limit");
  });

  // ── 拆小步、步步落盘工作流（docs/forensics/STEPWISE-WORKFLOW.md）的确定性验证 ──
  test("不拆：连续只读无写入 → 触发 no_progress_limit（复现读多文件任务为何中止）", () => {
    const LIMIT = 6;
    const tracker = newTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    // 模拟"读多个文件再统一写"：全程只读、结果指纹每次不同（换文件/换 offset），
    // streak 判据抓不到（key 每次变），但 noProgressCallStreak 一路累加。
    for (let i = 0; i < LIMIT; i++) {
      tracker.recordCall("read_file", { path: `src/big-${i}.ts` }, false, undefined, `fp-${i}`);
      signal = tracker.check();
    }
    expect(signal?.type).toBe("no_progress_limit");
    expect(signal?.action).toBe("stop");
  });

  test("拆小步：每读2步就写1次 → 计数反复清零，永不触发止损（工作流有效性证明）", () => {
    const LIMIT = 6;
    const tracker = newTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    let aborted = false;
    // 模拟"边读边写"：读、读、写、读、读、写… 每次写入把 noProgressCallStreak 清零。
    // 跑远超 LIMIT 的调用数（3×LIMIT），验证计数永远到不了阈值。
    for (let i = 0; i < LIMIT * 3; i++) {
      if (i % 3 === 2) {
        tracker.recordCall("write_file", { path: "report.md", content: `section-${i}` }, false, undefined, `w-${i}`);
      } else {
        tracker.recordCall("read_file", { path: `src/big-${i}.ts` }, false, undefined, `r-${i}`);
      }
      signal = tracker.check();
      if (signal?.type === "no_progress_limit") aborted = true;
    }
    expect(aborted).toBe(false);
  });
});

describe("检索类工具的结果指纹豁免（会话633 无限 web_search 回归）", () => {
  test("同一 web_search 结果指纹来回变化也不再清零 streak", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 1000, silent: true });
    let signal: ReturnType<typeof tracker.check> = null;
    let firstSignal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < 9; i += 1) {
      tracker.recordCall(
        "web_search",
        { query: "AI news December 23 2026 latest developments" },
        false,
        undefined,
        i % 2 === 0 ? "fp-a" : "fp-b",
      );
      signal = tracker.check();
      if (signal && !firstSignal) firstSignal = signal;
    }
    // 结果指纹来回变化不应清零 streak：第 5 次就该 Warn，9 次到 Abort。
    expect(firstSignal).not.toBeNull();
    expect(firstSignal!.type).toBe("repeated_no_progress");
    expect(signal).not.toBeNull();
    expect(signal!.action).toBe("stop");
  });
});

