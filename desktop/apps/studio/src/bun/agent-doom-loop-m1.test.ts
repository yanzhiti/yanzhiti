import { describe, expect, test } from "bun:test";
import { DoomLoopTracker } from "./agent-doom-loop";
import { PENDING_DOOM_LOOP_WARN_THRESHOLD } from "./agent-scaffold-params";

// 第七批 M1：doom_loop 从 1-C（只 warn、模型不可见）升级为 1-B
// （连续触发时产出【系统提示级】文本，注入受保护段，模型每轮可见）。
// 文本必须含：①重复的动作 ②已尝试的路径 ③要求换策略或向用户提问。
describe("M1 doom correction 升级为模型可见系统提示", () => {
  test("连续 warn 达 N 次后，系统提示文本含【重复动作/已试过路径/换策略或提问】三要素", () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 3,
      noProgressThreshold: 5,
      maxSteps: 100,
      silent: true,
    });
    const key = "list_dir:apps/studio/src/bun";
    // 反复做同一件无进展的事，触发多轮 correction
    for (let i = 0; i < PENDING_DOOM_LOOP_WARN_THRESHOLD * 3; i++) {
      tracker.recordCall("list_dir", { path: "apps/studio/src/bun" }, false);
      tracker.check();
    }
    const text = tracker.systemCorrectionText();
    expect(text).not.toBeNull();
    expect(text!).toContain("重复");
    expect(text!).toContain("已试过");
    expect(text!).toMatch(/换一件|ask_user|换策略/);
  });

  test("未达连续阈值时不产出系统提示（不误伤偶发单次纠正）", () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 3,
      noProgressThreshold: 5,
      maxSteps: 100,
      silent: true,
    });
    tracker.recordCall("list_dir", { path: "apps/studio/src/bun" }, false);
    tracker.check();
    expect(tracker.systemCorrectionText()).toBeNull();
  });

  test("换策略（有实质进展）后系统提示清除", () => {
    const tracker = new DoomLoopTracker({
      repeatThreshold: 3,
      noProgressThreshold: 5,
      maxSteps: 100,
      silent: true,
    });
    for (let i = 0; i < PENDING_DOOM_LOOP_WARN_THRESHOLD * 3; i++) {
      tracker.recordCall("list_dir", { path: "apps/studio/src/bun" }, false);
      tracker.check();
    }
    expect(tracker.systemCorrectionText()).not.toBeNull();
    // 换一个新目标后 clear
    tracker.recordCall("read_file", { path: "docs/new-file.md" }, false);
    tracker.check();
    expect(tracker.systemCorrectionText()).toBeNull();
  });
});
