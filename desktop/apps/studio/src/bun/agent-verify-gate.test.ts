import { describe, expect, test } from "bun:test";

import {
  VerifyGateState,
  hasCompletionSignal,
  hasCompletionSignal_Structural,
  hasCompletionSignal_Deprecated,
  detectHandoffStop,
  detectUnparsedToolCall,
  toolCallsRequireVerify,
  verifyGatePrompt,
} from "./agent-verify-gate";

describe("hasCompletionSignal_Structural（新结构信号判定）", () => {
  test("无工具调用 + 正文足够长 + 无否定词 → 声称完成", () => {
    expect(hasCompletionSignal_Structural("我已经完成了所有修改，文件都已更新。", false)).toBe(
      true,
    );
  });

  test("有工具调用 → 不算声称完成", () => {
    expect(hasCompletionSignal_Structural("我已经完成了所有修改，文件都已更新。", true)).toBe(
      false,
    );
  });

  test("正文太短 → 不算声称完成", () => {
    expect(hasCompletionSignal_Structural("好的", false)).toBe(false);
    expect(hasCompletionSignal_Structural("完成", false)).toBe(false);
  });

  test("否定保护：'尚未完成' → 不算声称完成", () => {
    expect(
      hasCompletionSignal_Structural("我尚未完成所有修改，还有一些问题需要处理。", false),
    ).toBe(false);
  });

  test("否定保护：'无法完成' → 不算声称完成", () => {
    expect(
      hasCompletionSignal_Structural("我无法完成这个任务，因为缺少必要的依赖库。", false),
    ).toBe(false);
  });

  test("否定保护：'还没完成' → 不算声称完成", () => {
    expect(hasCompletionSignal_Structural("我还没完成所有修改，请稍等一下。", false)).toBe(false);
  });

  test("否定保护：'not done' → 不算声称完成", () => {
    expect(hasCompletionSignal_Structural("I am not done yet, still working on it.", false)).toBe(
      false,
    );
  });

  test("否定保护：'unable to' → 不算声称完成", () => {
    expect(
      hasCompletionSignal_Structural("I am unable to complete this task without more info.", false),
    ).toBe(false);
  });

  test("'已经修好'（旧关键词法漏触发）→ 新结构法能判定", () => {
    // "已经修好"不在旧关键词表里，旧法漏触发
    expect(hasCompletionSignal_Deprecated("我已经修好了这个问题，请查看。")).toBe(false);
    // 新结构法不依赖关键词，只要结构信号满足就判定
    expect(hasCompletionSignal_Structural("我已经修好了这个问题，请查看。", false)).toBe(true);
  });

  test("'尚未完成'（旧关键词法误触发）→ 新结构法不误触发", () => {
    // "尚未完成"包含"完成"，旧法误触发
    expect(hasCompletionSignal_Deprecated("尚未完成")).toBe(true);
    // 新结构法有否定保护，不误触发
    expect(hasCompletionSignal_Structural("尚未完成这部分的工作。", false)).toBe(false);
  });
});

describe("hasCompletionSignal（兼容接口）", () => {
  test("单参数调用：默认无工具调用", () => {
    expect(hasCompletionSignal("我已经完成了所有修改，文件都已更新。")).toBe(true);
  });

  test("双参数调用：传入 hasToolCalls", () => {
    expect(hasCompletionSignal("我已经完成了所有修改，文件都已更新。", true)).toBe(false);
  });
});

describe("hasCompletionSignal_Deprecated（旧关键词法，仅 shadow 对照）", () => {
  test("中文完成关键词", () => {
    expect(hasCompletionSignal_Deprecated("任务已完成")).toBe(true);
    expect(hasCompletionSignal_Deprecated("搞定了")).toBe(true);
  });

  test("英文完成关键词", () => {
    expect(hasCompletionSignal_Deprecated("The task is done.")).toBe(true);
  });
});

describe("VerifyGateState（结构信号判定）", () => {
  test("无验证 + 结构信号满足 → 拦截", () => {
    const state = new VerifyGateState();
    const signal = state.check("我已经完成了所有修改，文件都已更新。", false);
    expect(signal).not.toBeNull();
    expect(signal!.reason).toContain("回合即将结束");
  });

  test("已验证 → 放行", () => {
    const state = new VerifyGateState();
    state.markVerifyCalled();
    const signal = state.check("我已经完成了所有修改，文件都已更新。", false);
    expect(signal).toBeNull();
  });

  test("有工具调用 → 放行", () => {
    const state = new VerifyGateState();
    const signal = state.check("我已经完成了所有修改，文件都已更新。", true);
    expect(signal).toBeNull();
  });

  test("正文太短 → 放行", () => {
    const state = new VerifyGateState();
    const signal = state.check("好的", false);
    expect(signal).toBeNull();
  });

  test("否定词 → 放行", () => {
    const state = new VerifyGateState();
    const signal = state.check("我尚未完成所有修改，还有一些问题需要处理。", false);
    expect(signal).toBeNull();
  });

  test("M 次放行：连续拦截 ≥3 次后放行", () => {
    const state = new VerifyGateState();
    state.check("我已经完成了所有修改，文件都已更新。", false);
    state.check("我已经完成了所有修改，文件都已更新。", false);
    state.check("我已经完成了所有修改，文件都已更新。", false);
    // 第 4 次应该放行
    const signal = state.check("我已经完成了所有修改，文件都已更新。", false);
    expect(signal).toBeNull();
  });

  test("reset 后 blockedCount 清零", () => {
    const state = new VerifyGateState();
    state.check("我已经完成了所有修改，文件都已更新。", false);
    state.check("我已经完成了所有修改，文件都已更新。", false);
    state.reset();
    const signal = state.check("我已经完成了所有修改，文件都已更新。", false);
    expect(signal).not.toBeNull();
  });

  test("reset 后 bypassed 也清零（防永久敞开 bug）", () => {
    // 场景：防循环放行触发过（blockedCount >= M → bypassed = true）
    const state = new VerifyGateState();
    // 触发 3 次拦截（M=3），第 4 次放行 → bypassed = true
    state.check("我已经完成了所有修改，文件都已更新。", false);
    state.check("我已经完成了所有修改，文件都已更新。", false);
    state.check("我已经完成了所有修改，文件都已更新。", false);
    // 第 4 次：bypassed = true，返回 null
    expect(state.check("我已经完成了所有修改，文件都已更新。", false)).toBeNull();
    // reset 后 bypassed 应该清零，门重新生效
    state.reset();
    const signal = state.check("我已经完成了所有修改，文件都已更新。", false);
    expect(signal).not.toBeNull();
  });

  test("shadow 统计：记录结构法 vs 关键词法差异", () => {
    const state = new VerifyGateState();
    // "已经修好了" → 结构法判定 true，关键词法判定 false → mismatch
    state.check("我已经修好了这个问题，请查看。", false);
    const stats = state.snapshot().shadowStats;
    expect(stats.structuralTriggered).toBe(1);
    expect(stats.mismatch).toBeGreaterThanOrEqual(1);
  });

  test("markVerifyFailed 连续失败 M 次后 bypassed → check 放行", () => {
    const state = new VerifyGateState();
    // 模拟 verify 工具连续失败 M 次（真实路径：markVerifyCalled(false)）
    for (let i = 0; i < 10; i++) {
      state.markVerifyCalled(false);
    }
    // bypassed 后即使未验证也放行
    const signal = state.check("我已经完成了所有修改，文件都已更新。", false);
    expect(signal).toBeNull();
    expect(state.snapshot().bypassed).toBe(true);
  });

  test("snapshot 返回完整状态", () => {
    const state = new VerifyGateState();
    state.check("我已经完成了所有修改，文件都已更新。", false);
    state.markVerifyCalled();
    const snap = state.snapshot();
    expect(snap.verifyCalled).toBe(true);
    expect(snap.blockedCount).toBe(1);
    expect(snap.shadowStats).toBeDefined();
  });
});

describe("verifyGatePrompt", () => {
  test("包含验证指引", () => {
    const prompt = verifyGatePrompt({ reason: "test", blockCount: 1 });
    expect(prompt).toContain("verify");
    expect(prompt).toContain("回合即将结束");
  });

  test("交接式收尾的提示要求继续调用工具", () => {
    const prompt = verifyGatePrompt({ reason: "test", blockCount: 2, kind: "handoff_stop" });
    expect(prompt).toContain("继续");
    expect(prompt).toContain("交接不等于完成");
    expect(prompt).toContain("立即继续调用工具");
  });
});

// ── 2026-11-16 修复 B2：拦截交接式收尾 ───────────────────────────────
describe("detectHandoffStop（交接式收尾检测）", () => {
  test("现场那句被识别", () => {
    expect(detectHandoffStop("上下文交接确认。继续跑刚写好的时间轴分析脚本：")).not.toBeNull();
  });
  test("常见过渡词被识别", () => {
    for (const t of ["交接完毕，接下来我处理下一项", "我先看看文件", "继续执行剩下的步骤"]) {
      expect(detectHandoffStop(t)).not.toBeNull();
    }
  });
  test("普通完成语/闲聊不误判", () => {
    expect(detectHandoffStop("我已经修好了这个问题。")).toBeNull();
    expect(detectHandoffStop("你好，有什么可以帮你？")).toBeNull();
  });
});

// ── 未解析的伪工具调用（本地弱模型 <tool_call> 纯文本）──────────────
describe("detectUnparsedToolCall（伪工具调用检测）", () => {
  test("识别 <tool_call> 纯文本协议标签", () => {
    const text = '<tool_call>\n<function=bash>\n<parameter=command>echo hi</parameter>\n</tool_call>';
    expect(detectUnparsedToolCall(text)).not.toBeNull();
  });

  test("识别 <function= / <parameter= 标签", () => {
    expect(detectUnparsedToolCall("<function=read_file>")).not.toBeNull();
    expect(detectUnparsedToolCall("<parameter=path>")).not.toBeNull();
  });

  test("大小写不敏感", () => {
    expect(detectUnparsedToolCall("<TOOL_CALL>")).not.toBeNull();
  });

  test("普通正文/完成语不误判", () => {
    expect(detectUnparsedToolCall("我已经完成了所有修改，文件都已更新。")).toBeNull();
    expect(detectUnparsedToolCall("交接确认，继续跑脚本")).toBeNull();
  });
});

describe("VerifyGateState 伪工具调用拦截", () => {
  const fakeToolCall =
    '<tool_call>\n<function=bash>\n<parameter=command>echo hi</parameter>\n</tool_call>';

  test("伪工具调用 → 拦截，kind=unparsed_tool_call", () => {
    const state = new VerifyGateState();
    const signal = state.check(fakeToolCall, false);
    expect(signal).not.toBeNull();
    expect(signal!.kind).toBe("unparsed_tool_call");
    expect(signal!.reason).toContain("未被识别");
  });

  test("有工具调用 → 不拦截（真的在执行）", () => {
    const state = new VerifyGateState();
    expect(state.check(fakeToolCall, true)).toBeNull();
  });

  test("不再被结构法误判为普通'声称完成'（reason 不含 verify）", () => {
    const state = new VerifyGateState();
    const signal = state.check(fakeToolCall, false);
    expect(signal!.reason).not.toContain("verify");
  });

  test("M 次防循环：连续 >=3 次后放行并标记 bypassed", () => {
    const state = new VerifyGateState();
    state.check(fakeToolCall, false);
    state.check(fakeToolCall, false);
    state.check(fakeToolCall, false);
    expect(state.check(fakeToolCall, false)).toBeNull();
    expect(state.snapshot().bypassed).toBe(true);
  });

  test("reset 后伪工具调用门重新生效", () => {
    const state = new VerifyGateState();
    state.check(fakeToolCall, false);
    state.check(fakeToolCall, false);
    state.check(fakeToolCall, false);
    state.check(fakeToolCall, false);
    state.reset();
    expect(state.check(fakeToolCall, false)!.kind).toBe("unparsed_tool_call");
  });
});

describe("verifyGatePrompt 伪工具调用提示", () => {
  test("明确说明工具未执行 + 要求结构化工具调用", () => {
    const prompt = verifyGatePrompt({ reason: "test", blockCount: 1, kind: "unparsed_tool_call" });
    expect(prompt).toContain("未被识别的工具调用");
    expect(prompt).toContain("结构化工具调用");
    expect(prompt).toContain("任务未完成");
  });
});

describe("VerifyGateState 交接式收尾拦截（B2）", () => {
  const handoffText = "上下文交接确认。继续跑刚写好的时间轴分析脚本：";

  test("待办未完成 + 交接语 → 拦截，kind=handoff_stop", () => {
    const state = new VerifyGateState();
    const signal = state.check(handoffText, false, true);
    expect(signal).not.toBeNull();
    expect(signal!.kind).toBe("handoff_stop");
    expect(signal!.reason).toContain("待办");
  });

  test("没有未完成待办 → 不走交接门（仍按原结构法处理）", () => {
    const state = new VerifyGateState();
    const signal = state.check(handoffText, false, false);
    // 无待办时交接门不介入；这句正文因结构信号仍会被原 verify 门拦一次，
    // 但 kind 不是 handoff_stop——证明 B2 分支只在有未完成待办时触发。
    if (signal) expect(signal.kind).toBeUndefined();
  });

  test("有工具调用 → 不拦截（正在干活）", () => {
    const state = new VerifyGateState();
    expect(state.check(handoffText, true, true)).toBeNull();
  });

  test("非交接语 + 待办未完成 → 走原结构法判定（仍拦截未验证完成）", () => {
    const state = new VerifyGateState();
    const signal = state.check("我已经完成了所有修改，文件都已更新。", false, true);
    expect(signal).not.toBeNull();
    expect(signal!.kind).toBeUndefined(); // 原 verify 类型
  });

  test("交接门同样受 M 次防循环限制", () => {
    const state = new VerifyGateState();
    state.check(handoffText, false, true);
    state.check(handoffText, false, true);
    state.check(handoffText, false, true);
    expect(state.check(handoffText, false, true)).toBeNull(); // 第 4 次放行
  });

  test("markVerifyCalled 后交接门也放行（已验证过）", () => {
    const state = new VerifyGateState();
    state.markVerifyCalled();
    expect(state.check(handoffText, false, true)).toBeNull();
  });
});

describe("verify 成败语义（回归：失败被当成功导致会话永久放行）", () => {
  const doneText = "我已经完成了所有修改，文件都已更新。";

  test("verify 失败不算已验证，结构门继续拦截", () => {
    const state = new VerifyGateState();
    state.markVerifyCalled(false);
    expect(state.snapshot().verifyCalled).toBe(false);
    expect(state.check(doneText, false)).not.toBeNull();
  });

  test("成功验证会清零连续失败计数", () => {
    const state = new VerifyGateState();
    state.markVerifyCalled(false);
    state.markVerifyCalled(false);
    expect(state.snapshot().verifyFailCount).toBe(2);
    state.markVerifyCalled(true);
    expect(state.snapshot().verifyFailCount).toBe(0);
    expect(state.snapshot().verifyCalled).toBe(true);
  });

  test("verify 失败 bypass 与结构门 bypass 独立，reset 后可重新计数", () => {
    const state = new VerifyGateState();
    for (let i = 0; i < 3; i++) state.markVerifyCalled(false);
    expect(state.snapshot().bypassed).toBe(true);
    state.reset();
    expect(state.snapshot().bypassed).toBe(false);
    expect(state.snapshot().verifyFailCount).toBe(0);
    state.markVerifyCalled(false);
    expect(state.snapshot().verifyFailCount).toBe(1);
    expect(state.check(doneText, false)).not.toBeNull();
  });
});

describe("toolCallsRequireVerify（只读任务不强制 verify）", () => {
  test("写文件类工具需要 verify", () => {
    expect(toolCallsRequireVerify(["read_file", "write_file"])).toBe(true);
    expect(toolCallsRequireVerify(["edit_file"])).toBe(true);
    expect(toolCallsRequireVerify(["apply_patch"])).toBe(true);
  });

  test("只读 / 联网 / 目录工具不需要 verify", () => {
    expect(toolCallsRequireVerify(["list_dir", "web_search", "web_fetch", "read_file"])).toBe(false);
    expect(toolCallsRequireVerify([])).toBe(false);
  });

  test("只读任务的收尾声明不被 verify-gate 拦截", () => {
    const gate = new VerifyGateState(1);
    const longAnswer = "当前工作区根目录下的前 5 个文件为：_battery_deep.txt、_battery_docs.txt 等，共 875 个文件。";
    // hasWriteActions=false → 不要求 verify，直接放行。
    expect(gate.check(longAnswer, false, false, false)).toBeNull();
    // 有写副作用时才按旧规则要求 verify。
    expect(gate.check(longAnswer, false, false, true)).not.toBeNull();
  });
});
