/**
 * 第十一批 F2：运行身份与止损交接卡都记录工作区路径。
 *
 * 背景（conv33 取证）：任务实际跑在 C:\Users\Admin\.yanzhiti-desk\workspace，
 * 但日志/交接卡都不写工作区，事后无法一眼确认「这次到底在哪个目录跑的」。
 *
 * 证据等级：纯构造（测纯函数 + 源码接线断言），非 app.log 重建。
 */
import { describe, expect, test, mock } from "bun:test";
import { readFileSync } from "node:fs";
import * as realLog from "./app-log";

const captured: { event?: string; detail?: Record<string, unknown>; message?: string }[] = [];
mock.module("./app-log", () => ({
  ...realLog,
  logEvent: (e: { event?: string; detail?: Record<string, unknown>; message?: string }) => {
    captured.push(e);
    return e;
  },
}));

const { buildRunIdentityDetail, logRunIdentity } = await import("./agent-run-identity");
const { buildHandoffCard, renderHandoffCard } = await import("./agent-doom-loop");
const { buildMaxToolCallsCard } = await import("./agent-tool-budget");

const WS = "D:\\YANZHITIDESK10";

describe("F2 运行身份与交接卡记录工作区", () => {
  test("run.identity detail 含 workspace 字段", () => {
    const detail = buildRunIdentityDetail({
      conversationId: 33,
      modelId: "qwen4-35b-a3b-ud-iq3_xxs",
      provider: "yanzhiti-desk",
      contextWindow: 32768,
      thinking: "off",
      workspace: WS,
    });
    expect((detail as any).workspace).toBe(WS);
  });

  test("logRunIdentity 写出的事件 detail 含 workspace", () => {
    captured.length = 0;
    logRunIdentity({
      conversationId: 33,
      modelId: "qwen4-35b-a3b-ud-iq3_xxs",
      provider: "yanzhiti-desk",
      contextWindow: 32768,
      thinking: "off",
      workspace: WS,
    });
    expect(captured.length).toBe(1);
    expect((captured[0]!.detail as any).workspace).toBe(WS);
  });

  test("止损交接卡（doom no_progress）渲染含工作区路径", () => {
    const signal = {
      type: "no_progress_limit" as const,
      action: "stop" as const,
      reason: "连续 40 次调用无 todo 状态变化、无文件写入（无进度止损）",
    };
    const card = buildHandoffCard(signal);
    (card as any).workspace = WS;
    const text = renderHandoffCard(card);
    expect(text).toContain(WS);
  });

  test("max_tool_calls 交接卡渲染含工作区路径", () => {
    const card = buildMaxToolCallsCard(200, 200);
    (card as any).workspace = WS;
    const text = renderHandoffCard(card);
    expect(text).toContain(WS);
  });

  test("接线：agent.ts 收尾段把 session.workspace 注入交接卡", () => {
    const src = readFileSync(
      new URL("./agent.ts", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1"),
      "utf8",
    );
    expect(src).toMatch(/forcedHandoffCard[\s\S]{0,200}workspace:\s*session\.workspace/);
  });

  test("接线：runAgentTurn 把 workspace 传给 logRunIdentity", () => {
    const src = readFileSync(
      new URL("./agent.ts", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1"),
      "utf8",
    );
    const block = src.slice(src.indexOf("logRunIdentity({"), src.indexOf("logRunIdentity({") + 400);
    expect(block).toContain("workspace");
  });
});
