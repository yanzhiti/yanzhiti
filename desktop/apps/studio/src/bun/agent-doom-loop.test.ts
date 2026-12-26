import { describe, expect, test } from "bun:test";

import {
  EXEMPT_LOOP_TOOLS,
  normalizeCallSignature,
  loopIdentityOf,
  hasForwardProgress,
  DoomLoopTracker,
  doomLoopBreakPrompt,
  loopCorrectionPrompt,
  type DoomLoopSignal,
} from "./agent-doom-loop";
import {
  PENDING_DOOM_LOOP_ABORT_THRESHOLD,
  PENDING_DOOM_LOOP_BLOCK_THRESHOLD,
  PENDING_DOOM_LOOP_WARN_THRESHOLD,
} from "./agent-scaffold-params";

describe("normalizeCallSignature", () => {
  test("不同工具名 → 不同签名", () => {
    expect(normalizeCallSignature("read_file", { path: "a.ts" })).not.toBe(
      normalizeCallSignature("grep", { pattern: "a.ts" }),
    );
  });

  test("同工具同参数（键序不同）→ 同签名", () => {
    const a = normalizeCallSignature("bash", { command: "ls", cwd: "." });
    const b = normalizeCallSignature("bash", { cwd: ".", command: "ls" });
    expect(a).toBe(b);
  });

  test("工作区前缀去除", () => {
    const sig = normalizeCallSignature(
      "read_file",
      { path: "/home/user/workspace/src/a.ts" },
      "/home/user/workspace",
    );
    expect(sig).toContain("./src/a.ts");
    expect(sig).not.toContain("/home/user/workspace");
  });

  test("不同参数 → 不同签名", () => {
    const a = normalizeCallSignature("bash", { command: "npm test" });
    const b = normalizeCallSignature("bash", { command: "npm run build" });
    expect(a).not.toBe(b);
  });
});

describe("DoomLoopTracker", () => {
  test("预算硬顶：步数耗尽", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 3 });
    tracker.recordCall("read_file", { path: "a.ts" }, false);
    tracker.recordCall("read_file", { path: "b.ts" }, false);
    tracker.recordCall("read_file", { path: "c.ts" }, false);
    const signal = tracker.check();
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("budget_exhausted");
    expect(signal!.action).toBe("stop");
  });

  test("预算硬顶：时间耗尽", () => {
    const tracker = new DoomLoopTracker({ maxTimeMs: 1 });
    // 等待超过 1ms
    const start = Date.now();
    while (Date.now() - start < 5) {
      /* busy wait */
    }
    tracker.recordCall("read_file", { path: "a.ts" }, false);
    const signal = tracker.check();
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("budget_exhausted");
  });

  test("模式识别：同一签名连续重复 ≥3 次且 error → doom-loop", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, maxSteps: 100 });
    tracker.recordCall("bash", { command: "npm test" }, true);
    tracker.recordCall("bash", { command: "npm test" }, true);
    tracker.recordCall("bash", { command: "npm test" }, true);
    const signal = tracker.check();
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("repeated_failure");
    expect(signal!.action).toBe("interrupt");
  });

  test("模式识别：同一签名但成功 → 不算 doom-loop", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, maxSteps: 100 });
    tracker.recordCall("read_file", { path: "a.ts" }, false);
    tracker.recordCall("read_file", { path: "a.ts" }, false);
    tracker.recordCall("read_file", { path: "a.ts" }, false);
    const signal = tracker.check();
    expect(signal).toBeNull();
  });

  test("模式识别：同一签名连续成功达 Warn 阈值 → 纠正级别 warn（不终止）", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 100 });
    for (let i = 0; i < PENDING_DOOM_LOOP_WARN_THRESHOLD; i++) {
      tracker.recordCall("bash", { command: "powershell list rpc" }, false);
    }
    const signal = tracker.check();
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("repeated_no_progress");
    expect(signal!.action).toBe("warn");
    expect(signal!.stage).toBe("warn");
    expect(signal!.signature).toContain("bash:");
  });

  test("分级纠正：warn→block→abort 逐级递进，每级只上报一次", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 100, maxTokens: 0 });
    const stages: (string | undefined)[] = [];
    for (let i = 1; i <= PENDING_DOOM_LOOP_ABORT_THRESHOLD + 1; i++) {
      tracker.recordCall("todo_write", { todos: "same" }, false);
      const signal = tracker.check();
      if (signal) stages.push(signal.stage);
    }
    expect(stages).toEqual(["warn", "block", "abort"]);
  });

  test("分级纠正：abort 级别 action=stop（真正终止）", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 100 });
    for (let i = 0; i < PENDING_DOOM_LOOP_ABORT_THRESHOLD; i++) {
      tracker.recordCall("todo_write", { todos: "same" }, false);
    }
    const signal = tracker.check();
    expect(signal!.stage).toBe("abort");
    expect(signal!.action).toBe("stop");
  });

  test("分级纠正：换策略后清级别，下次循环从 warn 重新来", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 100 });
    for (let i = 0; i < PENDING_DOOM_LOOP_BLOCK_THRESHOLD; i++) {
      tracker.recordCall("todo_write", { todos: "same" }, false);
    }
    tracker.check(); // warn
    tracker.check(); // block
    // 模型换了策略：插入不同签名
    tracker.recordCall("read_file", { path: "a.ts" }, false);
    tracker.check(); // 清级别
    for (let i = 0; i < PENDING_DOOM_LOOP_WARN_THRESHOLD; i++) {
      tracker.recordCall("todo_write", { todos: "same" }, false);
    }
    const signal = tracker.check();
    expect(signal!.stage).toBe("warn");
  });

  test("轮询豁免：checkpoint/rewind/think 等不进循环窗口", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 100 });
    for (const tool of [...EXEMPT_LOOP_TOOLS]) {
      expect(EXEMPT_LOOP_TOOLS.has(tool)).toBe(true);
      for (let i = 0; i < PENDING_DOOM_LOOP_ABORT_THRESHOLD + 2; i++) {
        tracker.recordCall(tool, { x: 1 }, false);
      }
    }
    expect(tracker.check()).toBeNull();
  });

  test("模式识别：成功重复 4 次（< 阈值）→ 不误伤", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 100 });
    for (let i = 0; i < 4; i++) {
      tracker.recordCall("read_file", { path: "a.ts" }, false);
    }
    expect(tracker.check()).toBeNull();
  });

  test("模式识别：成功重复中夹一次失败 → 按 repeated_failure 判定", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 100 });
    tracker.recordCall("bash", { command: "x" }, false);
    tracker.recordCall("bash", { command: "x" }, true);
    tracker.recordCall("bash", { command: "x" }, true);
    const signal = tracker.check();
    expect(signal!.type).toBe("repeated_failure");
  });

  test("模式识别：不同参数 → 不算 doom-loop", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, maxSteps: 100 });
    tracker.recordCall("bash", { command: "npm test" }, true);
    tracker.recordCall("bash", { command: "npm run lint" }, true);
    tracker.recordCall("bash", { command: "npm run build" }, true);
    const signal = tracker.check();
    expect(signal).toBeNull();
  });

  test("reset 后计数清零", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, maxSteps: 100 });
    tracker.recordCall("bash", { command: "npm test" }, true);
    tracker.recordCall("bash", { command: "npm test" }, true);
    tracker.recordCall("bash", { command: "npm test" }, true);
    expect(tracker.check()).not.toBeNull();
    tracker.reset();
    tracker.recordCall("bash", { command: "npm test" }, true);
    expect(tracker.check()).toBeNull();
  });

  test("markInterrupted 后 isInterrupted 返回 true", () => {
    const tracker = new DoomLoopTracker();
    tracker.markInterrupted("test reason");
    expect(tracker.isInterrupted()).toBe(true);
    expect(tracker.interruptReasonText()).toBe("test reason");
  });

  test("预算硬顶：token 耗尽", () => {
    const tracker = new DoomLoopTracker({ maxTokens: 1000, maxSteps: 100 });
    tracker.recordTokens(600);
    expect(tracker.check()).toBeNull();
    tracker.recordTokens(500);
    const signal = tracker.check();
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("budget_exhausted");
    expect(signal!.action).toBe("stop");
  });

  test("snapshot 返回正确运行时状态", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100 });
    tracker.recordCall("read_file", { path: "a.ts" }, false);
    tracker.recordCall("bash", { command: "ls" }, true);
    tracker.recordTokens(500);
    const snap = tracker.snapshot();
    expect(snap.stepCount).toBe(2);
    expect(snap.tokenCount).toBe(500);
    expect(snap.interrupted).toBe(false);
    expect(snap.elapsedMs).toBeGreaterThanOrEqual(0);
  });

  test("默认 maxTokens=0——token 预算不限制", () => {
    const tracker = new DoomLoopTracker();
    // PENDING_DOOM_LOOP_MAX_TOKENS 默认 0（不限制）
    // maxTokens=0 时 check() 不会因 token 耗尽触发
    tracker.recordTokens(2_000_000);
    const signal = tracker.check();
    expect(signal).toBeNull();
  });
});

describe("doomLoopBreakPrompt", () => {
  test("budget_exhausted 包含预算信息", () => {
    const signal: DoomLoopSignal = {
      type: "budget_exhausted",
      reason: "步数预算耗尽（50/50）",
      action: "stop",
    };
    const prompt = doomLoopBreakPrompt(signal);
    expect(prompt).toContain("步数预算耗尽");
    expect(prompt).toContain("强制停止");
  });

  test("repeated_failure 包含换策略指引", () => {
    const signal: DoomLoopSignal = {
      type: "repeated_failure",
      reason: "同一操作连续重复 3 次且持续失败",
      action: "interrupt",
      signature: "bash:...",
    };
    const prompt = doomLoopBreakPrompt(signal);
    expect(prompt).toContain("换一种方法");
    expect(prompt).toContain("不要原样重试");
  });

  test("repeated_no_progress（abort）提示换模型/拆小任务", () => {
    const signal: DoomLoopSignal = {
      type: "repeated_no_progress",
      reason: "同一操作连续成功 9 次但无进展",
      action: "stop",
      stage: "abort",
      signature: "bash:...",
    };
    const prompt = doomLoopBreakPrompt(signal);
    expect(prompt).toContain("强制停止");
    expect(prompt).toContain("换用工具调用能力更强的模型");
    expect(prompt).toContain("拆成更小");
  });
});

describe("loopCorrectionPrompt", () => {
  test("warn 级别：提醒语气，不声称已拦下", () => {
    const signal: DoomLoopSignal = {
      type: "repeated_no_progress",
      reason: "连续成功 5 次无进展",
      action: "warn",
      stage: "warn",
      streak: 5,
      signature: "todo_write:{...}",
    };
    const prompt = loopCorrectionPrompt(signal);
    expect(prompt).toContain("提醒");
    expect(prompt).not.toContain("已被拦下");
    expect(prompt).toContain("ask_user");
    // B2：反向诱导条已删除
    expect(prompt).not.toContain("标记完成");
    expect(prompt).not.toContain("todo_write 标记");
  });

  test("block 级别：明确告知这次调用被拦下", () => {
    const signal: DoomLoopSignal = {
      type: "repeated_no_progress",
      reason: "连续成功 7 次无进展",
      action: "interrupt",
      stage: "block",
      streak: 7,
      signature: "todo_write:{...}",
    };
    const prompt = loopCorrectionPrompt(signal);
    expect(prompt).toContain("已被拦下");
    expect(prompt).toContain("7 次");
    expect(prompt).toContain("不要再调用刚才被拦下的工具");
    expect(prompt).not.toContain("标记完成");
  });

  test("软目标卡点：点名目标并首推 ask_user，且不诱导写 todo", () => {
    const signal: DoomLoopSignal = {
      type: "repeated_no_progress",
      reason: "连续成功 5 次无进展",
      action: "warn",
      stage: "warn",
      streak: 5,
      signature: "todo_write:{...}",
      softGoal: "学习核心入口与 RPC 契约",
    };
    const prompt = loopCorrectionPrompt(signal);
    expect(prompt).toContain("学习核心入口与 RPC 契约");
    expect(prompt).toContain("ask_user");
    expect(prompt).not.toContain("标记完成");
  });
});

// ── A：loopKey / progressMark 双键判据 ───────────────────────────────
function todosArg(contents: string[], overrides?: Partial<Record<string, string>>) {
  return {
    todos: contents.map((content) => ({
      content,
      status: overrides?.[content] ?? "in_progress",
      priority: "medium",
    })),
  };
}

describe("loopIdentityOf（A：循环身份只看内容）", () => {
  test("删 status 字段 / 键重排 → loopKey 不变（伪改变不跳出循环）", () => {
    const a = loopIdentityOf("todo_write", todosArg(["学习 RPC 契约", "修复 bug"]));
    // 模拟删掉 status、priority 字段后的调用
    const b = loopIdentityOf("todo_write", {
      todos: [{ content: "修复 bug" }, { content: "学习 RPC 契约" }],
    });
    expect(a.loopKey).toBe(b.loopKey);
  });

  test("改 content → loopKey 改变（真换内容）", () => {
    const a = loopIdentityOf("todo_write", todosArg(["学习 RPC 契约"]));
    const b = loopIdentityOf("todo_write", todosArg(["阅读 rpc 源码"]));
    expect(a.loopKey).not.toBe(b.loopKey);
  });

  test("非 todo_write 工具回落到 signature 路径，progressMark=null", () => {
    const a = loopIdentityOf("bash", { command: "ls" });
    expect(a.loopKey).toContain("bash:");
    expect(a.progressMark).toBeNull();
  });

  test("读工具按目标路径归一：同一文件不同 offset/limit 算同一循环", () => {
    const p1 = loopIdentityOf("read_file", { path: "docs/architecture.md" });
    const p2 = loopIdentityOf("read_file", { path: "docs/architecture.md", offset: 121, limit: 150 });
    const p3 = loopIdentityOf("read_file", { path: "docs/architecture.md", offset: 331, limit: 120 });
    expect(p2.loopKey).toBe(p1.loopKey);
    expect(p3.loopKey).toBe(p1.loopKey);
    // 不同文件 = 不同循环
    const other = loopIdentityOf("read_file", { path: "AGENTS.md" });
    expect(other.loopKey).not.toBe(p1.loopKey);
    // bash 仍按完整参数（不带分页归一的特殊待遇）
    expect(loopIdentityOf("bash", { command: "ls" }).loopKey).not.toBe(
      loopIdentityOf("bash", { command: "pwd" }).loopKey,
    );
  });

  test("todos 非数组（畸形/单测参数）→ 回落 signature，不抛", () => {
    const a = loopIdentityOf("todo_write", { todos: "same" });
    expect(a.loopKey).toContain("todo_write:");
    expect(a.progressMark).toBeNull();
  });
});

describe("hasForwardProgress（A：只有实质进展才为真）", () => {
  test("completed 数上升 → 真进展", () => {
    const first = loopIdentityOf("todo_write", todosArg(["A", "B"])).progressMark;
    const last = loopIdentityOf("todo_write", todosArg(["A", "B"], { A: "completed" })).progressMark;
    expect(hasForwardProgress([first, last])).toBe(true);
  });

  test("删字段 / 改 status 但无 completed → 非进展", () => {
    const first = loopIdentityOf("todo_write", todosArg(["A", "B"])).progressMark;
    const last = loopIdentityOf("todo_write", {
      todos: [{ content: "A" }, { content: "B" }],
    }).progressMark;
    expect(hasForwardProgress([first, last])).toBe(false);
  });

  test("出现全新 content → 真进展", () => {
    const first = loopIdentityOf("todo_write", todosArg(["A"])).progressMark;
    const last = loopIdentityOf("todo_write", todosArg(["A", "C"])).progressMark;
    expect(hasForwardProgress([first, last])).toBe(true);
  });

  test("含 null（非 todo 工具）→ 非进展", () => {
    expect(hasForwardProgress([null, null])).toBe(false);
  });
});

describe("A：伪改变不再清零纠正级别", () => {
  // 用真实 todos 数组驱动；每步 check 一次，收集上报的 stage。
  function runSequence(variant: (i: number) => Record<string, unknown>) {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 200 });
    const stages: (string | undefined)[] = [];
    for (let i = 1; i <= PENDING_DOOM_LOOP_ABORT_THRESHOLD + 2; i++) {
      tracker.recordCall("todo_write", variant(i), false);
      const signal = tracker.check();
      if (signal) stages.push(signal.stage);
    }
    return { tracker, stages };
  }

  test("边界1：删 status 字段的伪改变 → 不清零，warn→block→abort 正常递进", () => {
    // 第 1–5 次带 status；第 6 次起删字段（历史里 763efc7e→a8cdb2c3 的伪改变）
    const { stages } = runSequence((i) =>
      i <= 5
        ? todosArg(["学习核心入口与 RPC 契约"])
        : { todos: [{ content: "学习核心入口与 RPC 契约" }] },
    );
    expect(stages).toEqual(["warn", "block", "abort"]);
  });

  test("边界2：重排条目 → 视为同循环，不清零", () => {
    const { stages } = runSequence((i) =>
      i % 2 === 0
        ? todosArg(["任务A", "任务B"])
        : todosArg(["任务B", "任务A"]),
    );
    expect(stages).toEqual(["warn", "block", "abort"]);
  });

  test("边界3：completed 数上升 → 真进展清零，重新从 warn 开始", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 200 });
    const stages: (string | undefined)[] = [];
    for (let i = 0; i < PENDING_DOOM_LOOP_BLOCK_THRESHOLD; i++) {
      tracker.recordCall("todo_write", todosArg(["A", "B"]), false);
      const s = tracker.check();
      if (s) stages.push(s.stage);
    }
    // 真进展之前应已上报过 warn(5) 与 block(7)
    expect(stages).toEqual(["warn", "block"]);
    // 真进展：把 A 标记完成 —— 应清空级别
    tracker.recordCall("todo_write", todosArg(["A", "B"], { A: "completed" }), false);
    tracker.check();
    // 继续以「A 已完成」的状态循环，应从 warn 重新上报（而不是停在 block 不再报）
    const after: (string | undefined)[] = [];
    for (let i = 0; i < PENDING_DOOM_LOOP_WARN_THRESHOLD; i++) {
      tracker.recordCall("todo_write", todosArg(["A", "B"], { A: "completed" }), false);
      const s = tracker.check();
      if (s) after.push(s.stage);
    }
    expect(after).toContain("warn");
  });

  test("边界4：全新 content → 真换策略清零", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 200 });
    for (let i = 0; i < 5; i++) tracker.recordCall("todo_write", todosArg(["旧任务"]), false);
    expect(tracker.check()?.stage).toBe("warn");
    // 连续 3 次全新且互不相同的 loopKey → 真换策略，清零
    tracker.recordCall("todo_write", todosArg(["新任务甲"]), false);
    tracker.recordCall("todo_write", todosArg(["新任务乙"]), false);
    tracker.recordCall("todo_write", todosArg(["新任务丙"]), false);
    tracker.check();
    for (let i = 0; i < 5; i++) tracker.recordCall("todo_write", todosArg(["旧任务"]), false);
    expect(tracker.check()?.stage).toBe("warn");
  });

  test("边界6：非 todo 工具（bash 反复命令）行为不变", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 200 });
    const stages: (string | undefined)[] = [];
    for (let i = 1; i <= 9; i++) {
      tracker.recordCall("bash", { command: "npm test" }, false);
      const s = tracker.check();
      if (s) stages.push(s.stage);
    }
    expect(stages).toEqual(["warn", "block", "abort"]);
  });
});

describe("C1：循环账本常驻文本", () => {
  test("有循环时产出账本，含 loopKey / 次数 / 已试过无效 / ask_user", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 200 });
    for (let i = 0; i < 5; i++) tracker.recordCall("todo_write", todosArg(["学习 RPC 契约"]), false);
    tracker.check();
    const ledger = tracker.loopLedgerText();
    expect(ledger).not.toBeNull();
    expect(ledger).toContain("连续重写");
    expect(ledger).toContain("已试过且无效");
    expect(ledger).toContain("ask_user");
  });

  test("无循环时账本为 null；真进展后清空", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 200 });
    expect(tracker.loopLedgerText()).toBeNull();
    for (let i = 0; i < 5; i++) tracker.recordCall("todo_write", todosArg(["A"]), false);
    tracker.check();
    expect(tracker.loopLedgerText()).not.toBeNull();
    // 真进展：completed 上升，clear 账本
    for (let k = 0; k < 5; k++) {
      tracker.recordCall("todo_write", todosArg(["A"], { A: "completed" }), false);
      tracker.check();
    }
    expect(tracker.loopLedgerText()).toBeNull();
  });

  test("reset 后账本清空", () => {
    const tracker = new DoomLoopTracker({ repeatThreshold: 3, noProgressThreshold: 5, maxSteps: 200 });
    for (let i = 0; i < 5; i++) tracker.recordCall("todo_write", todosArg(["A"]), false);
    tracker.check();
    expect(tracker.loopLedgerText()).not.toBeNull();
    tracker.reset();
    expect(tracker.loopLedgerText()).toBeNull();
  });
});
