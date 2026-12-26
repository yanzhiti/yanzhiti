#!/usr/bin/env bun
/**
 * B7-T2: Digital Employee v2 端到端冒烟测试
 *
 * 多账号切换不串数据 + 可观测聚合查询 + 判断层 Shadow→Enforce
 * + 跨用户共享 + 组织记忆继承 + 基线不回归。
 *
 * 运行: cd apps/studio && bun run scripts/digital-employee-v2-smoke.ts
 */
import { spawnSync } from "node:child_process";

const BUN = process.execPath;

type SmokeGroup = {
  name: string;
  description: string;
  testFiles: string[];
};

const SMOKE_GROUPS: SmokeGroup[] = [
  {
    name: "多账号隔离",
    description: "账号切换不串数据，设备库与账号库分离",
    testFiles: ["src/bun/account-id.test.ts", "src/bun/account-lifecycle.test.ts"],
  },
  {
    name: "Token可观测",
    description: "Token 采集、聚合查询、预警",
    testFiles: ["src/bun/observability-collector.test.ts", "src/bun/observability-query.test.ts"],
  },
  {
    name: "跨用户共享",
    description: "组织技能库 + 记忆共享 + 迁移",
    testFiles: [
      "src/bun/org-skill-library.test.ts",
      "src/bun/org-memory-sharing.test.ts",
      "src/bun/db/org-sharing-migration.test.ts",
    ],
  },
  {
    name: "判断层",
    description: "判断内核 + 服务器 + 账本 + 动态授权 + 3个判断点 Shadow",
    testFiles: [
      "src/bun/judgment/judgment-kernel.test.ts",
      "src/bun/judgment/judge-server.test.ts",
      "src/bun/judgment/judgment-ledger.test.ts",
      "src/bun/judgment/dynamic-authorization.test.ts",
      "src/bun/judgment/point-tool-risk.test.ts",
      "src/bun/judgment/point-context-filter.test.ts",
      "src/bun/judgment/point-rag-verify.test.ts",
      "src/bun/judgment/judgment-migration.test.ts",
    ],
  },
  {
    name: "组织记忆继承",
    description: "org_rules + 资产上交 + 经验沉淀 + 记忆检索",
    testFiles: [
      "src/bun/org-rules-migration.test.ts",
      "src/bun/org-asset-submit.test.ts",
      "src/bun/experience-to-rule.test.ts",
      "src/bun/org-memory-retrieval.test.ts",
    ],
  },
  {
    name: "端侧基座",
    description: "微信 webhook 源 + HITL 审核面板 + 端侧表迁移",
    testFiles: [
      "src/bun/wechat-webhook-source.test.ts",
      "src/bun/agent-hitl-panel.test.ts",
      "src/bun/db/endside-migration.test.ts",
    ],
  },
];

function runTests(files: string[]): {
  pass: boolean;
  totalPass: number;
  totalFail: number;
  output: string;
} {
  const result = spawnSync(BUN, ["test", "--isolate", ...files], {
    cwd: process.cwd(),
    encoding: "utf8",
    timeout: 120_000,
    stdio: ["pipe", "pipe", "pipe"],
  });
  const output = result.stdout + result.stderr;
  const passMatch = output.match(/(\d+) pass/);
  const failMatch = output.match(/(\d+) fail/);
  const totalPass = parseInt(passMatch?.[1] ?? "0");
  const totalFail = parseInt(failMatch?.[1] ?? "0");
  return { pass: totalFail === 0, totalPass, totalFail, output };
}

function main() {
  console.log("=== Digital Employee v2 端到端冒烟测试 ===\n");

  let allPass = true;
  let grandTotalPass = 0;
  let grandTotalFail = 0;

  for (const group of SMOKE_GROUPS) {
    console.log(`\n--- ${group.name} ---`);
    console.log(`  ${group.description}`);
    const result = runTests(group.testFiles);
    grandTotalPass += result.totalPass;
    grandTotalFail += result.totalFail;
    const status = result.pass ? "✅" : "❌";
    console.log(`  ${status} ${result.totalPass} pass / ${result.totalFail} fail`);
    if (!result.pass) {
      allPass = false;
      const failLines = result.output.split("\n").filter((l) => l.includes("(fail)"));
      for (const line of failLines) {
        console.log(`    ${line.trim()}`);
      }
    }
  }

  console.log(`\n=== 冒烟测试总结 ===`);
  console.log(`总计: ${grandTotalPass} pass / ${grandTotalFail} fail`);
  console.log(`基线: ${grandTotalPass} pass (目标 ≥ 45)`);

  if (allPass && grandTotalPass >= 45) {
    console.log(`\n🟢 端到端冒烟全通过，基线 ${grandTotalPass} ≥ 45 不回归`);
    process.exit(0);
  } else {
    if (grandTotalPass < 45) {
      console.log(`\n🔴 基线 ${grandTotalPass} < 45，存在回归`);
    }
    if (!allPass) {
      console.log(`\n🔴 端到端冒烟存在失败`);
    }
    process.exit(1);
  }
}

main();
