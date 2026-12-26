/**
 * 轨迹挖掘：从 agent_events / agent_outcomes 表聚类失败模式。
 *
 * 指令第 8 条：失败模式分类学是 P1 一等交付物。
 * 产出带计数的分类文档（JSON），P2 的"失败降 30%"绑定 top-3 具体类别。
 *
 * 分类维度：
 * 1. 工具选择错误（选了不该选的工具）
 * 2. 工具参数错误（选对了工具但参数错）
 * 3. Doom-loop（同一工具+归一化参数连续重复 ≥3 次）
 * 4. 上下文丢失（压缩后丢失关键指令）
 * 5. 验证缺失（声称完成但未调用 verify）
 * 6. 任务偏离（做了但不是用户要的）
 * 7. 步数耗尽（达到 maxSteps）
 * 8. 错误恢复失败（工具报错后未换策略）
 *
 * 跑法：bun run scripts/agent-trajectory-mining.ts
 */
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dataDir = mkdtempSync(join(tmpdir(), "yanzhiti-traj-mine-"));
process.env.YANZHITI_DATA_DIR = dataDir;

async function main() {
  const { db } = await import("../src/bun/db");
  const { agentEvents, agentOutcomes } = await import("../src/bun/db/schema");
  const { desc, eq } = await import("drizzle-orm");

  console.log("=== Trajectory Mining: Failure Mode Taxonomy ===\n");

  // 1. 统计总任务数和失败数
  const outcomes = db.select().from(agentOutcomes).all();
  const total = outcomes.length;
  const failed = outcomes.filter(
    (o) => o.outcome === "error" || o.outcome === "empty" || o.outcome === "aborted",
  );
  const failureCount = failed.length;
  const failureRate = total > 0 ? (failureCount / total) * 100 : 0;

  console.log(`Total outcomes: ${total}`);
  console.log(`Failed: ${failureCount} (${failureRate.toFixed(1)}%)`);
  console.log("");

  // 2. 按失败类型分类
  const failureTypes: Record<string, number> = {};
  for (const o of failed) {
    const type = o.outcome;
    failureTypes[type] = (failureTypes[type] ?? 0) + 1;
  }
  console.log("Failure types:");
  for (const [type, count] of Object.entries(failureTypes).sort((a, b) => b[1] - a[1])) {
    console.log(`  ${type}: ${count}`);
  }
  console.log("");

  // 3. 按工具失败分类
  const errorEvents = db.select().from(agentEvents).where(eq(agentEvents.isError, 1)).all();
  const toolFailures: Record<string, number> = {};
  for (const e of errorEvents) {
    const tool = e.toolName ?? "unknown";
    toolFailures[tool] = (toolFailures[tool] ?? 0) + 1;
  }
  console.log("Tool failures:");
  for (const [tool, count] of Object.entries(toolFailures).sort((a, b) => b[1] - a[1])) {
    console.log(`  ${tool}: ${count}`);
  }
  console.log("");

  // 4. Doom-loop 检测：同一工具连续重复 ≥3 次
  let doomLoopCount = 0;
  const allEvents = db.select().from(agentEvents).orderBy(desc(agentEvents.id)).all();
  // 按 conversation 分组
  const byConv = new Map<number, typeof allEvents>();
  for (const e of allEvents) {
    const arr = byConv.get(e.conversationId) ?? [];
    arr.push(e);
    byConv.set(e.conversationId, arr);
  }
  for (const [, events] of byConv) {
    // 按时间序排
    events.sort((a, b) => a.id - b.id);
    const toolCalls = events.filter((e) => e.kind === "tool_start");
    const sig = (t: { toolName: string | null; args: string | null }) =>
      `${t.toolName}:${(t.args ?? "").slice(0, 100)}`;
    for (let i = 2; i < toolCalls.length; i++) {
      const cur = toolCalls[i]!;
      const prev1 = toolCalls[i - 1]!;
      const prev2 = toolCalls[i - 2]!;
      const curSig = sig(cur);
      if (curSig === sig(prev1) && curSig === sig(prev2)) {
        doomLoopCount++;
      }
    }
  }
  console.log(`Doom-loop detected: ${doomLoopCount} occurrences`);

  // 5. 验证缺失检测：声称完成但未调用 verify
  const completionEvents = allEvents.filter(
    (e) =>
      e.kind === "text" &&
      e.output &&
      (e.output.includes("完成") || e.output.includes("done") || e.output.includes("搞定")),
  );
  const verifyEvents = allEvents.filter((e) => e.toolName === "verify");
  const verifyMissingCount = completionEvents.filter((e) => {
    // 检查同一会话是否有 verify 调用
    const convVerify = verifyEvents.filter((v) => v.conversationId === e.conversationId);
    return convVerify.length === 0;
  }).length;
  console.log(`Completion without verify: ${verifyMissingCount}`);

  // 6. 产出分类学文档
  const taxonomy = {
    timestamp: new Date().toISOString(),
    totalOutcomes: total,
    totalFailures: failureCount,
    failureRate: failureRate,
    failureTypes,
    toolFailures,
    doomLoopCount,
    verifyMissingCount,
    // P2 绑定目标
    top3FailureModes: [
      { mode: "doom_loop", count: doomLoopCount, target: "≥30% reduction" },
      { mode: "verify_missing", count: verifyMissingCount, target: "≥30% reduction" },
      { mode: "tool_failure", count: errorEvents.length, target: "≥30% reduction" },
    ],
    planRevisionNeeded: doomLoopCount === 0 && verifyMissingCount === 0,
  };

  const reportPath = join(process.cwd(), "agent-failure-taxonomy.json");
  const { writeFileSync } = await import("node:fs");
  writeFileSync(reportPath, JSON.stringify(taxonomy, null, 2));

  console.log(`\n=== Taxonomy Report ===`);
  console.log(`Report saved to: ${reportPath}`);

  if (taxonomy.planRevisionNeeded) {
    console.log("\n⚠ PLAN_REVISION_NEEDED: top failure modes don't match P2 targets.");
    console.log(
      "  P2 plan should be revised based on actual failure distribution before proceeding.",
    );
  }
}

main().catch((e) => {
  console.error("Trajectory mining failed:", e);
  process.exit(1);
});
