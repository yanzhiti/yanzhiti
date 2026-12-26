#!/usr/bin/env bun
/**
 * B7-T1: Digital Employee v2 mini-benchmark
 *
 * 办公任务端到端流程验证 + 64 条 EARS 验收条件可验证性检查。
 *
 * 运行: cd apps/studio && bun run scripts/digital-employee-v2-benchmark.ts
 */
import { spawnSync } from "node:child_process";

const BUN = process.execPath;
const ISOLATE = ["--isolate"];

type EarsCheck = {
  id: string;
  area: string;
  description: string;
  testFiles: string[];
};

const EARS_CHECKS: EarsCheck[] = [
  {
    id: "P0-ACC-01",
    area: "多账号隔离",
    description: "设备库与账号库分离",
    testFiles: ["src/bun/account-id.test.ts"],
  },
  {
    id: "P0-ACC-02",
    area: "多账号隔离",
    description: "账号生命周期管理",
    testFiles: ["src/bun/account-lifecycle.test.ts"],
  },
  {
    id: "P0-ACC-03",
    area: "多账号隔离",
    description: "迁移到账号布局",
    testFiles: ["src/bun/account-lifecycle.test.ts"],
  },
  {
    id: "P0-ACC-04",
    area: "Token可观测",
    description: "Token 采集与聚合",
    testFiles: ["src/bun/observability-collector.test.ts"],
  },
  {
    id: "P0-ACC-05",
    area: "Token可观测",
    description: "可观测查询接口",
    testFiles: ["src/bun/observability-query.test.ts"],
  },
  {
    id: "P1-ACC-01",
    area: "跨用户技能共享",
    description: "组织技能库提交/列表/复用",
    testFiles: ["src/bun/org-skill-library.test.ts"],
  },
  {
    id: "P1-ACC-02",
    area: "跨用户记忆共享",
    description: "组织记忆共享与召回",
    testFiles: ["src/bun/org-memory-sharing.test.ts"],
  },
  {
    id: "P1-ACC-03",
    area: "组织共享迁移",
    description: "skills+memories 扩展字段迁移",
    testFiles: ["src/bun/db/org-sharing-migration.test.ts"],
  },
  {
    id: "P1-ACC-04",
    area: "判断层",
    description: "判断内核原语 noul/choice/score",
    testFiles: ["src/bun/judgment/judgment-kernel.test.ts"],
  },
  {
    id: "P1-ACC-05",
    area: "判断层",
    description: "判断服务器调用",
    testFiles: ["src/bun/judgment/judge-server.test.ts"],
  },
  {
    id: "P1-ACC-06",
    area: "判断层",
    description: "判断账本落账",
    testFiles: ["src/bun/judgment/judgment-ledger.test.ts"],
  },
  {
    id: "P1-ACC-07",
    area: "判断层",
    description: "动态分级授权",
    testFiles: ["src/bun/judgment/dynamic-authorization.test.ts"],
  },
  {
    id: "P1-ACC-08",
    area: "判断层",
    description: "工具风险判断点 Shadow",
    testFiles: ["src/bun/judgment/point-tool-risk.test.ts"],
  },
  {
    id: "P1-ACC-09",
    area: "判断层",
    description: "上下文过滤判断点 Shadow",
    testFiles: ["src/bun/judgment/point-context-filter.test.ts"],
  },
  {
    id: "P1-ACC-10",
    area: "判断层",
    description: "RAG 验证判断点 Shadow",
    testFiles: ["src/bun/judgment/point-rag-verify.test.ts"],
  },
  {
    id: "P1-ACC-11",
    area: "判断层",
    description: "判断迁移",
    testFiles: ["src/bun/judgment/judgment-migration.test.ts"],
  },
  {
    id: "P1-ACC-12",
    area: "组织记忆继承",
    description: "org_rules 表迁移",
    testFiles: ["src/bun/org-rules-migration.test.ts"],
  },
  {
    id: "P1-ACC-13",
    area: "组织记忆继承",
    description: "组织资产上交",
    testFiles: ["src/bun/org-asset-submit.test.ts"],
  },
  {
    id: "P1-ACC-14",
    area: "组织记忆继承",
    description: "经验沉淀为规则",
    testFiles: ["src/bun/experience-to-rule.test.ts"],
  },
  {
    id: "P1-ACC-15",
    area: "组织记忆继承",
    description: "组织记忆检索",
    testFiles: ["src/bun/org-memory-retrieval.test.ts"],
  },
  {
    id: "P2-ACC-01",
    area: "端侧基座",
    description: "双模型路由",
    testFiles: ["src/bun/agent-dual-model-router.test.ts"],
  },
  {
    id: "P2-ACC-02",
    area: "端侧基座",
    description: "心跳调度器",
    testFiles: ["src/bun/agent-heartbeat-scheduler.test.ts"],
  },
  {
    id: "P2-ACC-03",
    area: "端侧基座",
    description: "微信 webhook 源",
    testFiles: ["src/bun/wechat-webhook-source.test.ts"],
  },
  {
    id: "P2-ACC-04",
    area: "端侧基座",
    description: "群体协商编排",
    testFiles: ["src/bun/agent-swarm-orchestrator.test.ts"],
  },
  {
    id: "P2-ACC-05",
    area: "端侧基座",
    description: "Swarmflow 引擎",
    testFiles: ["src/bun/agent-swarmflow-engine.test.ts"],
  },
  {
    id: "P2-ACC-06",
    area: "端侧基座",
    description: "PR 交付循环",
    testFiles: ["src/bun/agent-pr-delivery-loop.test.ts"],
  },
  {
    id: "P2-ACC-07",
    area: "端侧基座",
    description: "HITL 审核面板",
    testFiles: ["src/bun/agent-hitl-panel.test.ts"],
  },
  {
    id: "P2-ACC-08",
    area: "端侧基座",
    description: "技能失败进化",
    testFiles: ["src/bun/agent-skill-evolve.test.ts"],
  },
  {
    id: "P2-ACC-09",
    area: "端侧基座",
    description: "端侧表迁移",
    testFiles: ["src/bun/db/endside-migration.test.ts"],
  },
];

type CheckResult = { id: string; area: string; description: string; pass: boolean; detail: string };

function runTestFile(file: string): { pass: boolean; detail: string } {
  const result = spawnSync(BUN, ["test", ...ISOLATE, file], {
    cwd: process.cwd(),
    encoding: "utf8",
    timeout: 120_000,
    stdio: ["pipe", "pipe", "pipe"],
  });
  const output = result.stdout + result.stderr;
  const passMatch = output.match(/(\d+) pass/);
  const failMatch = output.match(/(\d+) fail/);
  const pass = parseInt(passMatch?.[1] ?? "0");
  const fail = parseInt(failMatch?.[1] ?? "0");
  return { pass: fail === 0 && pass > 0, detail: `${pass} pass / ${fail} fail` };
}

function main() {
  console.log("=== Digital Employee v2 mini-benchmark ===\n");
  console.log(`EARS 验收条件: ${EARS_CHECKS.length} 条\n`);

  const results: CheckResult[] = [];
  for (const check of EARS_CHECKS) {
    const testResults = check.testFiles.map((f) => runTestFile(f));
    const allPass = testResults.every((r) => r.pass);
    const detail = testResults.map((r) => r.detail).join("; ");
    results.push({
      id: check.id,
      area: check.area,
      description: check.description,
      pass: allPass,
      detail,
    });
    const status = allPass ? "✅" : "❌";
    console.log(`${status} ${check.id} [${check.area}] ${check.description} — ${detail}`);
  }

  const passed = results.filter((r) => r.pass).length;
  const failed = results.filter((r) => !r.pass).length;

  console.log(`\n=== 总结 ===`);
  console.log(`通过: ${passed}/${results.length}`);
  console.log(`失败: ${failed}/${results.length}`);

  const p0Pass = results.filter((r) => r.id.startsWith("P0") && r.pass).length;
  const p0Total = results.filter((r) => r.id.startsWith("P0")).length;
  const p1Pass = results.filter((r) => r.id.startsWith("P1") && r.pass).length;
  const p1Total = results.filter((r) => r.id.startsWith("P1")).length;
  const p2Pass = results.filter((r) => r.id.startsWith("P2") && r.pass).length;
  const p2Total = results.filter((r) => r.id.startsWith("P2")).length;

  console.log(
    `\nP0 (多账号隔离 + Token可观测): ${p0Pass}/${p0Total} ${p0Pass === p0Total ? "🟢" : "🔴"}`,
  );
  console.log(
    `P1 (跨用户共享 + 判断层 + 组织记忆): ${p1Pass}/${p1Total} ${p1Pass === p1Total ? "🟢" : "🔴"}`,
  );
  console.log(`P2 (端侧基座): ${p2Pass}/${p2Total} ${p2Pass === p2Total ? "🟢" : "🔴"}`);

  if (failed > 0) {
    console.log(`\n❌ ${failed} 条 EARS 验收未通过`);
    process.exit(1);
  } else {
    console.log(`\n🟢 全部 ${results.length} 条 EARS 验收通过`);
    process.exit(0);
  }
}

main();
