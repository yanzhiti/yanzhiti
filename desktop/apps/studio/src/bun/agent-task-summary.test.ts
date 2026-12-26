/**
 * 确定性结构化任务总结单测。
 * 覆盖：五段齐全、权威 todo 状态、工作区快照解析、预算截断、永不返回空。
 */
import { describe, expect, test } from "bun:test";

import {
  DETERMINISTIC_SUMMARY_SECTIONS,
  STICKY_SNAPSHOT_MAX_CHARS,
  estimateTaskSummaryTokens,
  mergeStickySnapshot,
  renderDeterministicTaskSummary,
} from "./agent-task-summary";

describe("renderDeterministicTaskSummary", () => {
  test("五段齐全（与模型摘要同一套结构）", () => {
    const out = renderDeterministicTaskSummary({ objective: "修复白屏" });
    for (const section of DETERMINISTIC_SUMMARY_SECTIONS) {
      expect(out).toContain(`## ${section}`);
    }
  });

  test("权威 todo：已完成进『已完成』，未完成进『下一步』", () => {
    const out = renderDeterministicTaskSummary({
      objective: "重构模块",
      todos: [
        { content: "读取源码", status: "completed" },
        { content: "编写补丁", status: "in_progress" },
        { content: "补单测", status: "pending" },
        { content: "废弃方案", status: "cancelled" },
      ],
    });
    const completedPart = out.slice(out.indexOf("## 已完成"), out.indexOf("## 关键结论"));
    const nextPart = out.slice(out.indexOf("## 未解决"));
    expect(completedPart).toContain("[x] 读取源码");
    expect(completedPart).not.toContain("废弃方案");
    expect(nextPart).toContain("[~] 编写补丁");
    expect(nextPart).toContain("[ ] 补单测");
    expect(nextPart).not.toContain("废弃方案");
  });

  test("验收标准单独成段", () => {
    const out = renderDeterministicTaskSummary({
      objective: "修复崩溃",
      acceptance: "重启后无白屏，日志无 assert",
    });
    expect(out).toContain("## 验收标准");
    expect(out).toContain("重启后无白屏，日志无 assert");
  });

  test("工作区快照：关键证据、修改文件、命令各归其位", () => {
    const snapshot = [
      "关键证据（原样保留）：",
      "- [bash] GGML_ASSERT(ctx->mem_buffer != NULL)",
      "修改过的文件：agent.ts（2 次）",
      "执行过的命令：bun test（1 次）",
    ].join("\n");
    const out = renderDeterministicTaskSummary({
      objective: "定位崩溃",
      workspaceSnapshot: snapshot,
    });
    expect(out).toContain("GGML_ASSERT");
    expect(out).toContain("agent.ts");
    expect(out).toContain("bun test");
  });

  test("空台账返回空串（内容门控，不注入占位模板）", () => {
    // 约束①：仅当整个台账都没有实质内容时返回空串。
    expect(renderDeterministicTaskSummary({})).toBe("");
    // droppedCount / hasModelSummary 只是措辞修饰，不构成实质内容。
    expect(renderDeterministicTaskSummary({ droppedCount: 84, hasModelSummary: true })).toBe("");
  });

  test("任一实质内容存在则形状不变（不做省略空段落）", () => {
    // 约束①：goal / 验收 / 待办 / 决策结论任一存在，输出与今天完全一致。
    for (const input of [
      { objective: "修复白屏" },
      { acceptance: "无白屏" },
      { todos: [{ content: "读源码", status: "pending" }] },
      { workspaceSnapshot: "修改过的文件：a.ts" },
      { loopLedger: "- 已重复 12 次" },
    ]) {
      const out = renderDeterministicTaskSummary(input);
      expect(out.length).toBeGreaterThan(0);
      expect(out).toContain("## 目标");
      for (const section of DETERMINISTIC_SUMMARY_SECTIONS) {
        expect(out).toContain(`## ${section}`);
      }
    }
  });

  test("仅 goal 无 todo：已完成段保留占位（空段过滤只作用顶层，不碰内部五段）", () => {
    // 尾巴2 证据：agent.ts 的 [workingState, stickySummary].filter(Boolean) 仅过滤
    // 顶层两段是否为空串；stickySummary 内部五段形状不变。只有目标、没有 todo 时，
    // ‘## 已完成’ 段仍保留 ‘（会话尚无任务清单）’ 占位行，不省略空段落。
    const out = renderDeterministicTaskSummary({ objective: "修复白屏" });
    expect(out).toContain("## 已完成");
    expect(out).toContain("（会话尚无任务清单）");
    expect(out).toContain("## 关键结论与决策");
    expect(out).toContain("（本段历史没有可确认的结论或错误证据）");
  });

  test("maxChars 截断生效，且 token 估算为正", () => {
    const todos = Array.from({ length: 40 }, (_, i) => ({
      content: `步骤 ${i}：这是一条很长很长的任务描述用于验证截断是否生效`,
      status: "pending",
    }));
    const out = renderDeterministicTaskSummary({
      objective: "长任务",
      todos,
      maxChars: 300,
    });
    expect(out.length).toBeLessThanOrEqual(301); // 末尾可能有省略号
    expect(estimateTaskSummaryTokens(out)).toBeGreaterThan(0);
  });

  test("有模型摘要时措辞不同（避免与摘要重复）", () => {
    const plain = renderDeterministicTaskSummary({ objective: "x" });
    const withSummary = renderDeterministicTaskSummary({ objective: "x", hasModelSummary: true });
    expect(plain).toContain("未调用模型");
    expect(withSummary).toContain("模型摘要之外");
  });

  test("droppedCount 写进抬头", () => {
    const out = renderDeterministicTaskSummary({ objective: "x", droppedCount: 84 });
    expect(out).toContain("覆盖刚省略的 84 条历史");
  });

  test("C1：循环账本钉进『关键结论与决策』段，跨压缩常驻", () => {
    const ledger = [
      "- 【循环告警·常驻】同一份待办清单已重复 12 次、无实质进展",
      "- 已试过且无效：原样重写 todo、改写字段",
      "- 请换一件全新的具体事做，或用 ask_user 问用户",
    ].join("\n");
    const out = renderDeterministicTaskSummary({ objective: "x", loopLedger: ledger });
    expect(out).toContain("循环告警·常驻");
    expect(out).toContain("已试过且无效");
    expect(out).toContain("ask_user");
    // 有账本时不再显示「本段历史没有可确认的结论」占位
    expect(out).not.toContain("本段历史没有可确认的结论");
  });

  test("C1：无账本时保留原占位（行为不变）", () => {
    const out = renderDeterministicTaskSummary({ objective: "x" });
    expect(out).toContain("本段历史没有可确认的结论或错误证据");
  });
});

describe("mergeStickySnapshot", () => {
  test("新快照在前、旧快照在后，按行去重", () => {
    const merged = mergeStickySnapshot("读过的文件：a.ts\n执行过的命令：ls", "读过的文件：b.ts\n执行过的命令：ls");
    const lines = merged.split("\n");
    expect(lines[0]).toBe("读过的文件：b.ts");
    expect(lines.indexOf("执行过的命令：ls")).toBe(lines.lastIndexOf("执行过的命令：ls"));
    expect(merged).toContain("读过的文件：b.ts");
    expect(merged).toContain("读过的文件：a.ts");
  });

  test("空输入安全", () => {
    expect(mergeStickySnapshot("", "")).toBe("");
    expect(mergeStickySnapshot("", "新行")).toBe("新行");
    expect(mergeStickySnapshot("旧行", "")).toBe("旧行");
  });

  test("字符封顶，不撑爆受保护段", () => {
    const big = Array.from({ length: 500 }, (_, i) => `读过的文件：file-${i}.ts`).join("\n");
    const merged = mergeStickySnapshot("", big);
    expect(merged.length).toBeLessThanOrEqual(STICKY_SNAPSHOT_MAX_CHARS);
  });
});
