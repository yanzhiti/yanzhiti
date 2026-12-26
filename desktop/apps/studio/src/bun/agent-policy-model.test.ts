/**
 * 浏览器操作决策器（Policy Facade）：菜单编译 / 意图投影 / 会话判定 /
 * 决策路由（hybrid 短路・handoff 回退）/ Guard TOCTOU / 失败目标排除 / shadow 一致性。
 *
 * 这里钉的行为如果不守，浏览器循环会在无感知的情况下失控：元动作被截掉 →
 * 菜单失去安全出口；失败目标不排除 → 同一坏 selector 反复撞墙；Guard 失灵 →
 * 决策时的页面与执行时的页面早已不同（TOCTOU）。
 */
import { beforeEach, describe, expect, mock, test } from "bun:test";

import { updateSettings } from "./db/settings";
import type { BrowserPageSnapshot } from "./agent-browser";
import type { ChoiceQuestion } from "./agent-jev-evaluator";
import {
  buildBrowserMenu,
  decideBrowserAction,
  findLastUserText,
  isBrowserLoop,
  pickFillValue,
  policyGuard,
  policyMode,
  projectIntent,
  recordPolicyTargetFailure,
  recordPolicyTargetSuccess,
  recordShadowOutcome,
  resetPolicySession,
} from "./agent-policy-model";

// ---------------------------------------------------------------------------
// mock：展开真实模块、只覆盖决策器消费的单函数（避免跨文件副作用）
// ---------------------------------------------------------------------------

const realBrowser = await import("./agent-browser");
const realEvaluator = await import("./agent-jev-evaluator");
const realLog = await import("./app-log");

let fakeSnapshot: BrowserPageSnapshot | null = null;
let evaluatorEnabled = true;
let minConfidence = 0.65;
type EvalOutcome =
  | {
      ok: true;
      evaluation: {
        probs: Record<string, number>;
        topId: string;
        confidence: number;
        seconds: number;
      };
    }
  | { ok: false; code: string; error: string };
let evalOutcome: EvalOutcome = {
  ok: true,
  evaluation: { probs: { CLICK: 0.9 }, topId: "CLICK", confidence: 0.9, seconds: 0.1 },
};
const logEvents: {
  level?: string;
  source?: string;
  event?: string;
  message?: string;
  detail?: Record<string, unknown>;
}[] = [];

const evaluateMock = mock(async (_q: ChoiceQuestion) => evalOutcome);

mock.module("./agent-browser", () => ({
  ...realBrowser,
  getBrowserPageSnapshot: () => fakeSnapshot,
}));
mock.module("./agent-jev-evaluator", () => ({
  ...realEvaluator,
  evaluateChoices: (q: ChoiceQuestion) => evaluateMock(q),
  jevEnabled: () => evaluatorEnabled,
  jevMinConfidence: () => minConfidence,
}));
mock.module("./app-log", () => ({
  ...realLog,
  logEvent: (e: {
    level?: string;
    source?: string;
    event?: string;
    message?: string;
    detail?: Record<string, unknown>;
  }) => {
    logEvents.push(e);
  },
}));

// ---------------------------------------------------------------------------
// fixtures
// ---------------------------------------------------------------------------

const snap = (generation = 1): BrowserPageSnapshot => ({
  url: "https://example.com/search",
  title: "Example Search",
  generation,
  capturedAt: Date.now(),
  elements: [
    { selector: "input#q", text: "", role: "textbox", kind: "input" },
    { selector: "a.docs", text: "Docs", role: "link", kind: "link" },
    { selector: "button.go", text: "Search", role: "button", kind: "click" },
    { selector: "select.lang", text: "Language", role: "combobox", kind: "select" },
  ],
});

const loopMessages = (toolName = "browser_control") =>
  [
    { role: "user", content: '在"Docs"里找设置项' },
    {
      role: "assistant",
      content: [{ type: "toolCall", toolCallId: "tc1", name: toolName, arguments: {} }],
    },
    { role: "toolResult", toolCallId: "tc1", toolName, content: [{ type: "text", text: "ok" }] },
  ] as unknown as Parameters<typeof isBrowserLoop>[0];

beforeEach(() => {
  resetPolicySession("7");
  fakeSnapshot = snap();
  evaluatorEnabled = true;
  minConfidence = 0.65;
  evalOutcome = {
    ok: true,
    evaluation: {
      probs: { "CLICK:button.go": 0.9 },
      topId: "CLICK:button.go",
      confidence: 0.9,
      seconds: 0.1,
    },
  };
  evaluateMock.mockClear();
  logEvents.length = 0;
});

// ---------------------------------------------------------------------------
// 意图投影（防注入边界：只从用户文本提取）
// ---------------------------------------------------------------------------

describe("projectIntent / pickFillValue", () => {
  test("引号 / URL / 邮箱字面值分别提取", () => {
    const intent = projectIntent('把"张三"填进去，发到 a@b.com，参考 https://x.io/docs');
    expect(intent.quoted).toContain("张三");
    expect(intent.emails).toContain("a@b.com");
    expect(intent.urls[0]).toBe("https://x.io/docs");
  });

  test("空输入 → 全空数组；pickFillValue → null", () => {
    const intent = projectIntent("");
    expect(intent.quoted).toEqual([]);
    expect(pickFillValue(intent)).toBeNull();
  });

  test("填写值优先级：quoted > email > url", () => {
    expect(pickFillValue({ quoted: ["q"], urls: ["https://u"], emails: ["e@x.io"] })).toBe("q");
    expect(pickFillValue({ quoted: [], urls: ["https://u"], emails: ["e@x.io"] })).toBe("e@x.io");
    expect(pickFillValue({ quoted: [], urls: ["https://u"], emails: [] })).toBe("https://u");
  });
});

// ---------------------------------------------------------------------------
// 菜单编译
// ---------------------------------------------------------------------------

describe("buildBrowserMenu", () => {
  test("元动作 HANDOFF / FINISH 永远在场", () => {
    const { actions, question } = buildBrowserMenu(snap(), projectIntent(""));
    const ids = actions.map((a) => a.id);
    expect(ids).toContain("HANDOFF");
    expect(ids).toContain("FINISH");
    // 候选与动作一一对应（评估器拿到的就是菜单本身）。
    expect(question.candidates.map((c) => c.id)).toEqual(ids);
  });

  test("候选上限 30：元素再多也截住，且元动作不被截掉", () => {
    const crowded: BrowserPageSnapshot = {
      ...snap(),
      elements: Array.from({ length: 80 }, (_, i) => ({
        selector: `a.l${i}`,
        text: `L${i}`,
        role: "link",
        kind: "link" as const,
      })),
    };
    const { actions } = buildBrowserMenu(crowded, projectIntent(""));
    expect(actions.length).toBeLessThanOrEqual(30);
    expect(actions.some((a) => a.id === "HANDOFF")).toBe(true);
    expect(actions.some((a) => a.id === "FINISH")).toBe(true);
  });

  test("excludeTargets 的元素不进菜单（失败目标排除）", () => {
    const { actions } = buildBrowserMenu(snap(), projectIntent(""), {
      excludeTargets: new Set(["button.go", "a.docs"]),
    });
    expect(actions.some((a) => a.id === "CLICK:button.go")).toBe(false);
    expect(actions.some((a) => a.id === "CLICK:a.docs")).toBe(false);
    expect(actions.some((a) => a.id === "SELECT:select.lang")).toBe(true);
  });

  test("无可信填写值 → 不生成 FILL / SUBMIT（没有值就不编动作）", () => {
    const { actions } = buildBrowserMenu(snap(), projectIntent(""));
    expect(actions.some((a) => a.id.startsWith("FILL:"))).toBe(false);
    expect(actions.some((a) => a.id.startsWith("SUBMIT:"))).toBe(false);
  });

  test("有 URL → NAVIGATE 在场；无 URL → 不在", () => {
    const withUrl = buildBrowserMenu(snap(), projectIntent("去 https://x.io"));
    expect(withUrl.actions.some((a) => a.id === "NAVIGATE")).toBe(true);
    const noUrl = buildBrowserMenu(snap(), projectIntent(""));
    expect(noUrl.actions.some((a) => a.id === "NAVIGATE")).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// 会话判定
// ---------------------------------------------------------------------------

describe("isBrowserLoop", () => {
  test("尾部是 browser_control 的 toolResult → true", () => {
    expect(isBrowserLoop(loopMessages())).toBe(true);
  });

  test("其他工具 / 用户刚发言 / 空 → false", () => {
    expect(isBrowserLoop(loopMessages("read_file"))).toBe(false);
    expect(isBrowserLoop([...loopMessages(), { role: "user", content: "继续" }])).toBe(false);
    expect(isBrowserLoop([])).toBe(false);
  });
});

describe("findLastUserText", () => {
  test("取最近一条 user 文本（string 与 block 两种形态）", () => {
    expect(findLastUserText(loopMessages())).toBe('在"Docs"里找设置项');
    expect(findLastUserText([{ role: "user", content: [{ type: "text", text: "块状" }] }])).toBe(
      "块状",
    );
    expect(findLastUserText([{ role: "assistant", content: "x" }])).toBe("");
  });
});

describe("policyMode", () => {
  test("默认 off；合法值生效；非法值回 off", () => {
    updateSettings({ AGENT_POLICY_MODE: "shadow" });
    expect(policyMode()).toBe("shadow");
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    expect(policyMode()).toBe("hybrid");
    updateSettings({ AGENT_POLICY_MODE: "bogus" });
    expect(policyMode()).toBe("off");
    updateSettings({ AGENT_POLICY_MODE: "off" });
    expect(policyMode()).toBe("off");
  });
});

// ---------------------------------------------------------------------------
// 决策路由
// ---------------------------------------------------------------------------

describe("decideBrowserAction", () => {
  test("off / JEV 未启用 / 无快照 → skip，不触发评估", async () => {
    updateSettings({ AGENT_POLICY_MODE: "off" });
    expect((await decideBrowserAction({ conversationId: "7", userText: "" })).kind).toBe("skip");
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    evaluatorEnabled = false;
    expect((await decideBrowserAction({ conversationId: "7", userText: "" })).kind).toBe("skip");
    evaluatorEnabled = true;
    fakeSnapshot = null;
    expect((await decideBrowserAction({ conversationId: "7", userText: "" })).kind).toBe("skip");
    expect(evaluateMock).not.toHaveBeenCalled();
  });

  test("hybrid 高置信 → call：faux browser_control、stopReason=toolUse", async () => {
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    const d = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(d.kind).toBe("call");
    if (d.kind !== "call") return;
    expect(d.toolCall.name).toBe("browser_control");
    expect((d.toolCall.arguments as Record<string, unknown>).selector).toBe("button.go");
    expect(d.message.stopReason).toBe("toolUse");
    expect(d.actionId).toBe("CLICK:button.go");
    expect(d.confidence).toBeGreaterThanOrEqual(0.65);
  });

  test("hybrid 低置信 → handoff（policy_low_confidence），带恢复上下文", async () => {
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    minConfidence = 0.99;
    evalOutcome = {
      ok: true,
      evaluation: {
        probs: { "CLICK:button.go": 0.42 },
        topId: "CLICK:button.go",
        confidence: 0.42,
        seconds: 0.1,
      },
    };
    const d = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(d.kind).toBe("handoff");
    if (d.kind !== "handoff") return;
    expect(d.code).toBe("policy_low_confidence");
    expect(d.recovery.length).toBeGreaterThan(0);
  });

  test("JEV 选 HANDOFF 元动作 → 回退 LLM（安全出口）", async () => {
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    evalOutcome = {
      ok: true,
      evaluation: { probs: { HANDOFF: 0.8 }, topId: "HANDOFF", confidence: 0.8, seconds: 0.1 },
    };
    const d = await decideBrowserAction({ conversationId: "7", userText: "看着办" });
    expect(d.kind).toBe("handoff");
    if (d.kind !== "handoff") return;
    expect(d.code).toBe("policy_handoff");
  });

  test("shadow → skip（LLM 照常决策），建议被暂存", async () => {
    updateSettings({ AGENT_POLICY_MODE: "shadow" });
    const d = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(d.kind).toBe("skip");
    expect(evaluateMock).toHaveBeenCalledTimes(1);
    // 暂存的建议经 recordShadowOutcome 消费（见 shadow 一致性组）。
  });

  test("同一状态指纹重复决策 → handoff（policy_repeat_state，防死循环）", async () => {
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    const first = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(first.kind).toBe("call");
    const second = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(second.kind).toBe("handoff");
    if (second.kind !== "handoff") return;
    expect(second.code).toBe("policy_repeat_state");
  });

  test("评估失败 → handoff（透传诊断码），no_raise", async () => {
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    evalOutcome = { ok: false, code: "jev_timeout", error: "JEV 评分超时" };
    const d = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(d.kind).toBe("handoff");
    if (d.kind !== "handoff") return;
    expect(d.code).toBe("jev_timeout");
  });

  test("决策预算耗尽（40 次）→ handoff（policy_budget）", async () => {
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    let last = "";
    for (let i = 0; i < 41; i++) {
      fakeSnapshot = snap(i + 1); // generation 递增 → 指纹每次都变
      const d = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
      last = d.kind === "handoff" ? d.code : d.kind;
      if (d.kind === "handoff") break;
    }
    expect(last).toBe("policy_budget");
  });

  test("失败 ≥2 次的目标被排除出菜单", async () => {
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    recordPolicyTargetFailure("7", "button.go");
    recordPolicyTargetFailure("7", "button.go");
    await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    const q = evaluateMock.mock.calls[0]?.[0] as ChoiceQuestion;
    expect(q.candidates.some((c) => c.id === "CLICK:button.go")).toBe(false);
    // 成功一次清零：目标回到菜单。
    recordPolicyTargetSuccess("7", "button.go");
    fakeSnapshot = snap(2);
    await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    const q2 = evaluateMock.mock.calls[1]?.[0] as ChoiceQuestion;
    expect(q2.candidates.some((c) => c.id === "CLICK:button.go")).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// Guard（TOCTOU）
// ---------------------------------------------------------------------------

describe("policyGuard", () => {
  test("无 pending → 直接通过（LLM 自己的调用不受影响）", () => {
    expect(policyGuard("7")).toBeNull();
  });

  test("决策时与执行时 generation 一致 → 通过；不一致 → 拒绝", async () => {
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    const d = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(d.kind).toBe("call");
    fakeSnapshot = snap(1); // 同 generation
    expect(policyGuard("7")).toBeNull();
    // 第二次决策（generation 变了）后再改页面 → 拒绝
    fakeSnapshot = snap(2);
    const d2 = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(d2.kind).toBe("call");
    fakeSnapshot = snap(9); // 页面已变
    const guard = policyGuard("7");
    expect(guard).not.toBeNull();
    expect(guard?.code).toBe("browser_policy_stale_page");
    // pending 已被消费：再次 Guard → 通过（不留旧状态）。
    expect(policyGuard("7")).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// shadow 一致性
// ---------------------------------------------------------------------------

describe("recordShadowOutcome", () => {
  test("shadow 模式：JEV 建议与 LLM 实际操作一致 / 不一致都如实记录", async () => {
    updateSettings({ AGENT_POLICY_MODE: "shadow" });
    await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    recordShadowOutcome("7", "click", "button.go");
    const agreeEvent = logEvents.find((e) => e.event === "jev.policy.shadow_llm");
    expect(agreeEvent?.detail?.agree).toBe(true);

    // 下一轮：LLM 操作与建议不同类 → 不一致
    await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    recordShadowOutcome("7", "get_text");
    const events = logEvents.filter((e) => e.event === "jev.policy.shadow_llm");
    expect(events[events.length - 1]?.detail?.agree).toBe(false);
  });

  test("非 shadow 模式：不记录", () => {
    updateSettings({ AGENT_POLICY_MODE: "off" });
    recordShadowOutcome("7", "click", "button.go");
    expect(logEvents.some((e) => e.event === "jev.policy.shadow_llm")).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// 会话重置
// ---------------------------------------------------------------------------

describe("resetPolicySession", () => {
  test("预算 / 失败目标 / 指纹全部作废", async () => {
    updateSettings({ AGENT_POLICY_MODE: "hybrid" });
    recordPolicyTargetFailure("7", "button.go");
    const first = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(first.kind).toBe("call");
    resetPolicySession("7");
    // 同一状态（指纹本应命中 policy_repeat_state）在重置后重新可决策。
    const again = await decideBrowserAction({ conversationId: "7", userText: "点 Search" });
    expect(again.kind).toBe("call");
    const q = evaluateMock.mock.calls[1]?.[0] as ChoiceQuestion;
    expect(q.candidates.some((c) => c.id === "CLICK:button.go")).toBe(true);
  });
});
