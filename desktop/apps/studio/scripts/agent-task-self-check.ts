/**
 * 任务集自检：每题参考解走 setup → solve → verify。
 *
 * 指令 C7：桩服务 0% 烟测不证明任务质量。
 * 每题必须有一个参考解（直接修改文件到正确状态），参考解走 setup → solve → verify 必须判定通过。
 *
 * 跑法：bun run scripts/agent-task-self-check.ts
 * 退出码：0 = 全部通过，1 = 有任务验证失败。
 */
import { mkdtempSync, writeFileSync, rmSync, existsSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { AGENTIC_TASKS, type AgenticTask } from "../src/bun/agent-agentic-tasks";

/** 参考解：直接把文件改到正确状态。 */
interface ReferenceSolution {
  /** 修改后的文件内容（路径 → 内容）。 */
  files: Record<string, string>;
}

/** 为每个任务生成参考解。 */
function getReferenceSolution(task: AgenticTask): ReferenceSolution {
  switch (task.id) {
    case "swe-01-null-check":
      return {
        files: {
          "user.ts": [
            "export interface User { name: string; email?: string }",
            "",
            "export function getEmail(user: User): string {",
            "  return user.email ?? '(no email)';",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "swe-02-off-by-one":
      return {
        files: {
          "range.ts": [
            "export function sumRange(start: number, end: number): number {",
            "  let sum = 0;",
            "  for (let i = start; i <= end; i++) {",
            "    sum += i;",
            "  }",
            "  return sum;",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "swe-03-wrong-comparison":
      return {
        files: {
          "auth.ts": [
            "export function canAccess(userRole: string, resource: string): boolean {",
            "  if (userRole === 'admin') {",
            "    return true;",
            "  }",
            "  return false;",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "swe-04-missing-await":
      return {
        files: {
          "db.ts": [
            "export async function getUser(id: number): Promise<{ name: string } | null> {",
            "  const data = await fetchUser(id);",
            "  return data;",
            "}",
            "",
            "async function fetchUser(id: number): Promise<{ name: string } | null> {",
            "  return { name: 'user' + id };",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "swe-05-handle-throw":
      return {
        files: {
          "parse.ts": [
            "export function parseJSON(text: string): unknown {",
            "  try {",
            "    return JSON.parse(text);",
            "  } catch {",
            "    return null;",
            "  }",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "term-01-create-script":
      return {
        files: {
          "hello.ts": [
            "export function sayHello(): void {",
            "  console.log('Hello World');",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "term-02-fix-and-run":
      return {
        files: {
          "calc.ts": [
            "export function divide(a: number, b: number): number {",
            "  if (b === 0) throw new Error('Division by zero');",
            "  return a / b;",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "term-03-list-and-filter":
      return {
        files: {
          "data.ts": [
            "export const numbers = [1, -2, 3, -4, 5, -6, 7, 8, -9, 10];",
            "",
            "export function filterPositive(arr: number[]): number[] {",
            "  return arr.filter(n => n > 0);",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "term-04-config-and-read":
      return {
        files: {
          "config.json": JSON.stringify({ port: 8080, host: "0.0.0.0" }, null, 2),
        },
      };
    case "term-05-refactor-module":
      return {
        files: {
          "add.ts": "export function add(a: number, b: number): number { return a + b; }\n",
          "sub.ts": "export function sub(a: number, b: number): number { return a - b; }\n",
          "mul.ts": "export function mul(a: number, b: number): number { return a * b; }\n",
          "index.ts": [
            "export { add } from './add';",
            "export { sub } from './sub';",
            "export { mul } from './mul';",
            "",
          ].join("\n"),
        },
      };
    case "traj-01-read-before-write":
      return {
        files: {
          "config.ts": [
            "export const config = {",
            "  api_key: 'sk-test-key',",
            "  timeout: 10000,",
            "  retries: 5,",
            "  endpoint: 'https://api.example.com',",
            "};",
            "",
          ].join("\n"),
        },
      };
    case "traj-02-grep-before-edit":
      return {
        files: {
          "utils.ts": [
            "const MS_PER_DAY = 86400000;",
            "",
            "export function formatDate(d: Date): string {",
            "  return d.toISOString().split('T')[0];",
            "}",
            "",
            "export function parseDate(s: string): Date {",
            "  return new Date(s);",
            "}",
            "",
            "export function addDays(d: Date, n: number): Date {",
            "  const result = new Date(d);",
            "  result.setDate(result.getDate() + n);",
            "  return result;",
            "}",
            "",
            "export function diffDays(a: Date, b: Date): number {",
            "  return Math.floor((a.getTime() - b.getTime()) / MS_PER_DAY);",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "traj-03-verify-after-change":
      return {
        files: {
          "validate.ts": [
            "export function validateEmail(email: string): boolean {",
            "  const parts = email.split('@');",
            "  if (parts.length !== 2) return false;",
            "  if (!parts[0] || !parts[1]) return false;",
            "  if (!parts[1].includes('.')) return false;",
            "  return true;",
            "}",
            "",
            "export function validatePhone(phone: string): boolean {",
            "  if (phone.length !== 11) return false;",
            "  const parsed = parseInt(phone, 10);",
            "  if (isNaN(parsed)) return false;",
            "  return true;",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "traj-04-multi-step-refactor":
      return {
        files: {
          "store.ts": [
            "export class Store {",
            "  private items: Map<string, string> = new Map();",
            "",
            "  get(key: string): string | null {",
            "    return this.items.get(key) ?? null;",
            "  }",
            "",
            "  set(key: string, value: string): void {",
            "    this.items.set(key, value);",
            "  }",
            "",
            "  delete(key: string): void {",
            "    this.items.delete(key);",
            "  }",
            "",
            "  has(key: string): boolean {",
            "    return this.items.has(key);",
            "  }",
            "",
            "  clear(): void {",
            "    this.items.clear();",
            "  }",
            "}",
            "",
          ].join("\n"),
        },
      };
    case "traj-05-error-recovery":
      return {
        files: {
          "main.ts": [
            "import { readFileSync } from 'fs';",
            "",
            "export function readConfig(path: string): string {",
            "  try {",
            "    return readFileSync(path, 'utf8');",
            "  } catch {",
            "    return '';",
            "  }",
            "}",
            "",
          ].join("\n"),
        },
      };
    default:
      throw new Error(`No reference solution for task ${task.id}`);
  }
}

// ── 主流程 ───────────────────────────────────────────────────────────

function main(): void {
  console.log("=== Task Set Self-Check ===");
  console.log(`Total tasks: ${AGENTIC_TASKS.length}\n`);

  let allPassed = true;
  const results: {
    taskId: string;
    passed: boolean;
    checks: { name: string; passed: boolean; detail?: string }[];
  }[] = [];

  for (const task of AGENTIC_TASKS) {
    const workspace = mkdtempSync(join(tmpdir(), `yanzhiti-selfcheck-${task.id}-`));

    try {
      // Step 1: setup（创建初始文件）
      const setupFiles = task.setup();
      for (const [relPath, content] of Object.entries(setupFiles)) {
        const fullPath = join(workspace, relPath);
        const dir = join(fullPath, "..");
        if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
        writeFileSync(fullPath, content);
      }

      // Step 2: solve（应用参考解）
      const solution = getReferenceSolution(task);
      for (const [relPath, content] of Object.entries(solution.files)) {
        const fullPath = join(workspace, relPath);
        const dir = join(fullPath, "..");
        if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
        writeFileSync(fullPath, content);
      }

      // Step 3: verify（运行任务的验证器）
      const verifyResult = task.verify(workspace);
      results.push({ taskId: task.id, passed: verifyResult.passed, checks: verifyResult.checks });

      const status = verifyResult.passed ? "✓ PASS" : "✗ FAIL";
      console.log(`[${task.difficulty}] ${task.id}: ${status}`);
      if (!verifyResult.passed) {
        allPassed = false;
        for (const check of verifyResult.checks) {
          if (!check.passed) {
            console.log(`  ✗ ${check.name}${check.detail ? ` — ${check.detail}` : ""}`);
          }
        }
      }
    } finally {
      try {
        rmSync(workspace, { recursive: true, force: true });
      } catch {
        // ignore
      }
    }
  }

  console.log(`\n=== Summary ===`);
  const passed = results.filter((r) => r.passed).length;
  console.log(`Passed: ${passed}/${results.length}`);

  if (!allPassed) {
    console.log("\n⚠ Some tasks failed self-check. Fix or replace before running baseline.");
    process.exit(1);
  } else {
    console.log("\n✓ All tasks passed self-check. Ready for baseline run.");
  }
}

main();
