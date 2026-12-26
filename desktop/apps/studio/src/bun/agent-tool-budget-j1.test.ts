/**
 * J1（第五批）：闸门结局判定升级。
 * max_tool_calls 达限时，若存在"闸门可见的客观完成信号"（run_finished 通知 / 会话产物落库
 * 等客观事件，由调用方显式传入），交接文案改为"任务已完成（工具调用达上限）"；否则维持
 * "任务已中止"。关键：完成信号必须来自客观事件，不能只凭正文关键词——否则 conv25 式
 * 谎报（正文自称"跑完了"实则失败）会被误判成功。
 */
import { describe, expect, test } from "bun:test";
import { buildMaxToolCallsCard, findCompletionArtifact } from "./agent-tool-budget";
import { renderHandoffCard, composeAssistantTextWithHandoff } from "./agent-doom-loop";

type ArtifactLike = { title: string; createdAt: number };

describe("J1 max_tool_calls 达限时的结局判定", () => {
  test("无客观完成证据 + 达限 → 仍判「任务已中止」", () => {
    const card = buildMaxToolCallsCard(200, 200, 1700000000000, null);
    const text = renderHandoffCard(card);
    expect(text).toContain("任务已中止");
    expect(text).not.toContain("任务已完成");
    expect(card.completedAtLimit).toBeFalsy();
  });

  test("有客观完成证据（run_finished）+ 达限 → 判「任务已完成（工具调用达上限）」", () => {
    const evidence = { kind: "run_finished", detail: "notification.run_finished 已发出" };
    const card = buildMaxToolCallsCard(200, 200, 1700000000000, evidence);
    expect(card.completedAtLimit).toBe(true);
    expect(card.completionEvidence).toEqual(evidence);
    const text = renderHandoffCard(card);
    expect(text).toContain("任务已完成（工具调用达上限）");
    expect(text).not.toContain("任务已中止");
  });

  test("谎报防护：正文含「已完成/跑完了」关键词但不是客观证据 → 仍判中止", () => {
    // 模型正文自称完成不构成证据；只有第 4 参显式传入的客观事件才算。
    const card = buildMaxToolCallsCard(200, 200, 1700000000000, null);
    const finalText = composeAssistantTextWithHandoff("任务已完成，跑完了，全部搞定", card);
    expect(finalText).toContain("任务已中止");
    expect(finalText).not.toContain("任务已完成（工具调用达上限）");
  });

  test("产物落库类客观证据同样被接受（kind=artifact）", () => {
    const card = buildMaxToolCallsCard(200, 200, 1700000000000, {
      kind: "artifact",
      detail: "本次会话新落盘产物 docs/xxx.md",
    });
    expect(renderHandoffCard(card)).toContain("任务已完成（工具调用达上限）");
  });

  test("客观信号判定：只认本轮时间窗内新落盘的产物，旧产物不算（防 conv25 式误判）", () => {
    const turnStart = 1_700_000_000_000;
    const oldArtifact: ArtifactLike = { title: "旧笔记.md", createdAt: turnStart - 86400000 };
    const newArtifact: ArtifactLike = { title: "本轮笔记.md", createdAt: turnStart + 5000 };
    expect(findCompletionArtifact([oldArtifact], turnStart)).toBeNull();
    const found = findCompletionArtifact([oldArtifact, newArtifact], turnStart);
    expect(found?.kind).toBe("artifact");
    expect(found?.detail).toContain("本轮笔记.md");
  });

  test("完成证据仍保留 reasonCode=max_tool_calls 与计数诊断（N 账目不受影响）", () => {
    const card = buildMaxToolCallsCard(200, 200, 1700000000000, {
      kind: "run_finished",
      detail: "x",
    });
    expect(card.reasonCode).toBe("max_tool_calls");
    const text = renderHandoffCard(card);
    expect(text).toContain("max_tool_calls");
    expect(text).toContain("200/200");
  });
});
