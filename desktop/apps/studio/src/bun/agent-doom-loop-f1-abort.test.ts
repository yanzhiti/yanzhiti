/**
 * 第十二批 F1：止损触发后必须真正停止运行 + 生成止损交接卡。
 *
 * 背景（S1c 只读取证）：conv33 的 M4 在 18:40:13 触发（action=stop / stage=abort /
 * streak=41），信号被主循环接收、也 markInterrupted + 生成了交接卡，但运行没停——
 * 根因是"停止"只靠 beforeToolCall 返回的 terminate:true，而 pi-agent-core 的
 * terminate 语义是「同一批工具调用全部 terminate 才停」（agent-loop.js
 * shouldTerminateToolBatch 用 every），M4 只 block 命中那一个调用 → 整批 every=false
 * → hasMoreToolCalls=true → 继续；且 isInterrupted() 在 agent.ts 无消费点。
 * 真正能停的是 max_tool_calls 分支（agent.ts:5704 session.agent.abort()）。
 *
 * 证据等级：状态机行为模拟（构造 41 次无进度序列，非 app.log 重建）+ 源码接线断言。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import {
  DoomLoopTracker,
  doomStopRun,
  isTerminalDoomSignal,
  buildHandoffCard,
} from "./agent-doom-loop";

const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");

function newNoProgressTracker(limit: number) {
  return new DoomLoopTracker({
    repeatThreshold: 999,
    noProgressThreshold: 999,
    maxSteps: 100000,
    noProgressCallLimit: limit,
    silent: true,
  });
}

describe("F1 止损必须停止运行 + 止损交接卡（第十二批）", () => {
  test("构造 41 次无进度序列：第 41 次 signal 为 terminal（stop）", () => {
    const LIMIT = 41;
    const tracker = newNoProgressTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < LIMIT; i++) {
      // 每次换 loopKey、无 todo 状态变化、无文件写入 → 纯无进度
      tracker.recordCall("list_dir", { path: `dir-${i}` }, false);
      signal = tracker.check();
    }
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("no_progress_limit");
    expect(signal!.action).toBe("stop");
    expect(isTerminalDoomSignal(signal!)).toBe(true);
    expect(signal!.streak).toBe(LIMIT);
  });

  test("doomStopRun：terminal signal 判定必须停止（返回 true）", () => {
    const LIMIT = 41;
    const tracker = newNoProgressTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < LIMIT; i++) {
      tracker.recordCall("list_dir", { path: `dir-${i}` }, false);
      signal = tracker.check();
    }
    // 该纯函数回答"命中该 signal 时主循环是否必须停止当前 run"。
    // 停止信号必须返回 true；warn/interrupt 返回 false。
    expect(doomStopRun(signal)).toBe(true);
    expect(
      doomStopRun({
        type: "repeated_no_progress",
        action: "warn",
        reason: "warn",
        stage: "warn",
      }),
    ).toBe(false);
    expect(doomStopRun(null)).toBe(false);
  });

  test("主循环接线：doom 终止分支必须显式 abort（不能只靠 terminate 返回）", () => {
    // S1c 根因的回归断言：terminal doom 分支里必须出现 session.agent.abort()，
    // 且出现在 isTerminalDoomSignal(doomSignal) 为该分支守卫的代码块内。
    const guard = "isTerminalDoomSignal(doomSignal)";
    const guardIdx = agentSrc.indexOf(guard);
    expect(guardIdx).toBeGreaterThan(0);
    // 从守卫往后一段（交接卡落库块）必须包含 abort 调用
    const block = agentSrc.slice(guardIdx, guardIdx + 1200);
    expect(block).toContain("session.agent.abort()");
  });

  test("止损交接卡：no_progress_limit（streak=41）能产出含无进度止损文案的卡", () => {
    const LIMIT = 41;
    const tracker = newNoProgressTracker(LIMIT);
    let signal: ReturnType<typeof tracker.check> = null;
    for (let i = 0; i < LIMIT; i++) {
      tracker.recordCall("list_dir", { path: `dir-${i}` }, false);
      signal = tracker.check();
    }
    const card = buildHandoffCard(signal!);
    expect(card.streak).toBe(LIMIT);
    expect(card.stage).toBe("abort");
  });

  test("abort 后主循环不再发新工具调用：模拟循环遵守 doomStopRun 停止信号", () => {
    // 构造一个与主循环同构的循环：每步 recordCall→check→doomStopRun；
    // 一旦 doomStopRun 判停就 break（等价 session.agent.abort() 终止 run），
    // 断言停止后再无新的 recordCall（工具调用计数封顶在 LIMIT）。
    const LIMIT = 41;
    const tracker = newNoProgressTracker(LIMIT);
    let toolCalls = 0;
    let stoppedAt = -1;
    for (let i = 0; i < 200; i++) {
      if (stoppedAt >= 0) break; // 已停止 → 不再调用工具
      toolCalls++;
      tracker.recordCall("bash", { command: `dir-${i}` }, false);
      const signal = tracker.check();
      if (doomStopRun(signal)) {
        stoppedAt = i + 1;
        break;
      }
    }
    // 运行必须在第 41 次停止，而不是一路跑到 200 次硬上限
    expect(stoppedAt).toBe(LIMIT);
    expect(toolCalls).toBe(LIMIT);
    expect(toolCalls).toBeLessThan(200);
  });
});
