/**
 * 第十二批 F2：摘要为空兜底的测试。
 *
 * 背景（S2 只读取证）：conv33 三次压缩摘要正文全空（4 条 summary_empty_raw、
 * 3 条 summary_failed、1 次熔断），宿主 host.summary 未更新 → 走 withMemo=current
 * → compactMessages 直接丢弃被压缩的历史，只留占位文本；模型探查到的目录/文件清单
 * 一压缩就丢。F2 要求：摘要请求重试 1 次仍为空时，不丢弃历史——落盘到工作区
 * .loomy/compaction/conv<会话号>-<序号>.md、注入系统消息注明路径与工具结果条数、
 * 记结构化日志 compaction.fallback；摘要正常不走兜底。
 *
 * 证据等级：纯函数行为测试（构造消息，非 app.log 重建）+ 源码接线断言。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync, existsSync, rmSync, readdirSync } from "node:fs";
import path from "node:path";
import {
  compactionFallbackRelPath,
  buildCompactionFallback,
  writeCompactionFallback,
  buildCompactionFallbackLog,
  countToolResults,
  type RoughMessageLike,
} from "./agent-compaction-fallback";

const TEST_WORKSPACE = path.join(process.cwd(), ".tmp", "b12-f2-workspace");

function resetWorkspace() {
  if (existsSync(TEST_WORKSPACE)) rmSync(TEST_WORKSPACE, { recursive: true, force: true });
}

function sampleMessages(): RoughMessageLike[] {
  return [
    { role: "user", content: [{ type: "text", text: "任务" }] },
    {
      role: "assistant",
      content: [
        {
          type: "toolCall",
          id: "t1",
          name: "list_dir",
          arguments: { path: "D:/proj/docs" },
        },
      ],
    },
    { role: "tool", content: [{ type: "text", text: "架构学习笔记.md\nREADME.md" }] },
    {
      role: "assistant",
      content: [
        { type: "toolCall", id: "t2", name: "read_file", arguments: { path: "a.ts" } },
      ],
    },
    { role: "tool", content: [{ type: "text", text: "export const A = 1;" }] },
    { role: "assistant", content: [{ type: "text", text: "继续" }] },
  ];
}

describe("F2 摘要为空兜底（第十二批）", () => {
  test("相对路径格式 conv<会话号>-<序号>.md", () => {
    expect(compactionFallbackRelPath(33, 2)).toBe(".loomy/compaction/conv33-2.md");
  });

  test("countToolResults：只数工具结果消息", () => {
    expect(countToolResults(sampleMessages())).toBe(2);
  });

  test("两次空摘要后：文件已写入 + 系统消息含路径和条数 + 日志存在", () => {
    resetWorkspace();
    const messages = sampleMessages();
    const built = buildCompactionFallback({
      conversationId: 33,
      seq: 2,
      messages,
    });
    expect(built.toolResultCount).toBe(2);
    expect(built.notice).toContain(built.filePath);
    expect(built.notice).toContain("2 条工具结果");
    expect(built.notice).toContain("read_file 分页读取");

    const written = writeCompactionFallback({ workspace: TEST_WORKSPACE, built });
    expect(written).not.toBeNull();
    expect(existsSync(written!)).toBe(true);
    const body = readFileSync(written!, "utf-8");
    // 被压缩的消息原文必须落盘（标题 + 工具结果内容）
    expect(body).toContain("架构学习笔记.md");
    expect(body).toContain("export const A = 1;");
    expect(body).toContain("2 条工具结果");

    const log = buildCompactionFallbackLog({
      conversationId: 33,
      filePath: built.filePath,
      absPath: written!,
      toolResultCount: built.toolResultCount,
      attempts: 2,
      dropped: messages.length,
    });
    expect(log.event).toBe("compaction.fallback");
    expect(log.detail.conversationId).toBe(33);
    expect(log.detail.toolResultCount).toBe(2);
    expect(log.detail.attempts).toBe(2);
    expect(log.detail.filePath).toContain("conv33-2.md");
    resetWorkspace();
  });

  test("序号递增生成不同文件（不覆盖历史）", () => {
    resetWorkspace();
    const messages = sampleMessages();
    const b1 = buildCompactionFallback({ conversationId: 33, seq: 1, messages });
    const b2 = buildCompactionFallback({ conversationId: 33, seq: 2, messages });
    expect(b1.filePath).not.toBe(b2.filePath);
    const w1 = writeCompactionFallback({ workspace: TEST_WORKSPACE, built: b1 });
    const w2 = writeCompactionFallback({ workspace: TEST_WORKSPACE, built: b2 });
    expect(w1).not.toBe(w2);
    expect(existsSync(w1!)).toBe(true);
    expect(existsSync(w2!)).toBe(true);
    expect(readdirSync(path.join(TEST_WORKSPACE, ".loomy", "compaction")).length).toBe(2);
    resetWorkspace();
  });

  test("摘要正常时不走兜底：noFallback 分支不产生 notice/日志", () => {
    // 接线契约：agent.ts 里兜底调用必须受"摘要为空且重试用尽"守卫约束，
    // 不能无条件落盘。断言源码里 fallback 写在 outcome.ok 的 else 分支内。
    const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");
    const okIdx = agentSrc.indexOf("if (outcome.ok)");
    const failIdx = agentSrc.indexOf("} else {", okIdx);
    const fallbackIdx = agentSrc.indexOf("writeCompactionFallback", okIdx);
    expect(okIdx).toBeGreaterThan(0);
    expect(failIdx).toBeGreaterThan(okIdx);
    // fallback 必须出现在 outcome.ok 的 else（失败）分支，且在其之后、步骤3之前
    expect(fallbackIdx).toBeGreaterThan(failIdx);
  });

  test("写盘失败返回 null，不抛异常（磁盘满/权限）——不阻断压缩", () => {
    const built = buildCompactionFallback({
      conversationId: 33,
      seq: 1,
      messages: sampleMessages(),
    });
    // 指向一个不可能创建的路径（文件当目录）
    const bad = writeCompactionFallback({ workspace: path.join(TEST_WORKSPACE, "\0bad"), built });
    expect(bad).toBeNull();
  });
});
