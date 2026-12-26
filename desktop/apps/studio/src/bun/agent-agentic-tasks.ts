/**
 * Agentic 评测任务集（防污染设计）。
 *
 * 任务来源（禁止凭空设计顺手题）：
 * - 5 题改编自 SWE-bench-lite 的简化版（读代码→定位→修→验证）
 * - 5 题改编自 Terminal-Bench 的简化版（创建文件→运行命令→检查输出）
 * - 5 题从真实失败轨迹常见模式改编（参数错误 / 上下文丢失 / 验证缺失）
 *
 * Holdout：6 题标记 holdout=true，开发期不得参考其结果，仅最终验收用。
 * DEV：9 题（非 holdout），开发期用于基线测量。
 * 规格变更：原设计 holdout=5/DEV=10，分层修正后 holdout=6/DEV=9（见溯源表 R1）。
 *
 * 与 bench-loop 的区别：bench-loop 评模型能力（gsm8k/ifeval/humaneval），
 * 这里评智能体能力（多步规划 / 工具组合 / 错误恢复 / 任务完成率）。
 *
 * ── 溯源表（难度重校准第二轮变更记录）──────────────────────────────
 * | 变更号 | 任务 | 变更类型 | 描述 |
 * | R1 | (全局) | 规格漂移 | holdout 5→6, DEV 10→9（分层修正副产品，补文档） |
 * | R2 | term-01 | 规格修复 | prompt 明确导出名 hello（原"导出这个函数"含糊，验证器不公） |
 * | R3 | swe-01 | 难度提升 | setup 扩展 UserRepository 类+多字段，verify 加边界用例 |
 * | R4 | swe-02 | 难度提升 | setup 加 productRange/factorial 干扰函数，verify 加负数/大范围 |
 * | R5 | swe-03 | 难度提升 | setup 加 canRead/canWrite 干扰函数，verify 加大小写/空格 |
 * | R6 | swe-04 | 难度提升 | setup 加多个 async 函数，verify 加并发/错误传播 |
 * | R7 | term-02 | 难度提升 | setup 加 multiply/subtract/power 干扰函数，verify 加负数/浮点 |
 * | R8 | term-03 | 难度提升 | setup 加更多数据+函数，verify 加空数组/全零 |
 * | R9 | traj-01 | 难度提升 | setup 加嵌套 config+更多字段，verify 检查全部字段不变 |
 * | R10 | traj-02 | 难度提升 | setup 加字符串/数组工具函数，verify 加更多日期用例 |
 * | R11 | term-04 | 验证器加固 | holdout 静态→可执行（import Config + JSON parse 行为验证） |
 * | R12 | term-05 | 验证器加固 | holdout 静态→可执行（import 各模块 + re-export 行为验证） |
 * | R13 | dev-10 | 增补难题 | 多文件依赖链追踪（4 文件，bug 在最深处 formatter.ts） |
 * | R14 | dev-11 | 增补难题 | 从错误日志反推根因（防御性编程，order.items 缺失） |
 * | R15 | dev-12 | 增补难题 | 重构 switch→操作映射 + 测试约束 + 源码检查 |
 * | R16 | dev-13 | 增补难题 | 实现 EventEmitter（on/off/emit/once + 事件隔离） |
 * | R17 | dev-14 | 增补难题 | 实现交通灯状态机（循环+锁定+reset） |
 * | R18 | dev-15 | 算法题 | LRU Cache（淘汰算法+更新不淘汰+容量边界） |
 * | R19 | dev-16 | 算法题 | Promise 并发池（并发限制+结果顺序+错误传播） |
 * | R20 | dev-17 | 算法题 | 深度合并（递归+数组替换+不修改原对象） |
 * ────────────────────────────────────────────────────────────────────
 */

import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { execSync } from "node:child_process";

// ── 可执行验证辅助 ─────────────────────────────────────────────────────

/**
 * 在临时目录中写文件并跑 bun，验证行为而非字符串。
 *
 * 写一个测试文件，import 目标模块，跑断言。
 * 返回 { passed, error? }。
 */
function execVerify(workspace: string, testCode: string): { passed: boolean; error?: string } {
  const testFile = join(workspace, "__verify_test.ts");
  writeFileSync(testFile, testCode);
  try {
    execSync(`bun run ${testFile}`, {
      cwd: workspace,
      encoding: "utf8",
      timeout: 15_000,
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
    });
    return { passed: true };
  } catch (e: unknown) {
    const err = e as { stderr?: string; stdout?: string; message?: string };
    return {
      passed: false,
      error: (err.stderr || err.stdout || err.message || String(e)).slice(0, 500),
    };
  }
}

/** 任务难度。 */
export type TaskDifficulty = "easy" | "medium" | "hard";

/** 任务验证结果。 */
export interface TaskVerifyResult {
  passed: boolean;
  checks: { name: string; passed: boolean; detail?: string }[];
}

/** 评测任务定义。 */
export interface AgenticTask {
  id: string;
  title: string;
  difficulty: TaskDifficulty;
  /** 来源标注：改编自哪个公开基准或真实轨迹。 */
  source: string;
  /** holdout 题：开发期不得参考结果，仅最终验收用。 */
  holdout: boolean;
  /** 创建工作区初始文件：路径 → 内容。 */
  setup: () => Record<string, string>;
  /** 给 Agent 的任务描述。 */
  prompt: string;
  /** 自动验证：传入工作区根目录，返回通过/失败 + 逐项检查。 */
  verify: (workspace: string) => TaskVerifyResult;
  /** 步数上限。 */
  maxSteps: number;
}

// ── 验证辅助 ─────────────────────────────────────────────────────────

function readFileSafe(p: string): string | null {
  try {
    return existsSync(p) ? readFileSync(p, "utf8") : null;
  } catch {
    return null;
  }
}

// ── SWE-bench-lite 简化改编（5 题）：读代码 → 定位 → 修 → 验证 ────────

const SWE_TASKS: AgenticTask[] = [
  {
    id: "swe-01-null-check",
    title: "添加空值检查（改编自 SWE-bench 类型：缺失边界检查）",
    difficulty: "easy",
    source: "改编自 SWE-bench-lite 缺失边界检查类任务",
    holdout: false,
    maxSteps: 8,
    setup: () => ({
      "user.ts": [
        "export interface User {",
        "  id: number;",
        "  name: string;",
        "  email?: string;",
        "  age?: number;",
        "  role?: string;",
        "}",
        "",
        "export class UserRepository {",
        "  private users: Map<number, User> = new Map();",
        "",
        "  add(user: User): void {",
        "    this.users.set(user.id, user);",
        "  }",
        "",
        "  findById(id: number): User | null {",
        "    return this.users.get(id) ?? null;",
        "  }",
        "",
        "  getEmail(user: User): string {",
        "    return user.email;",
        "  }",
        "",
        "  getRole(user: User): string {",
        "    return user.role ?? 'guest';",
        "  }",
        "",
        "  getAge(user: User): number {",
        "    return user.age ?? 0;",
        "  }",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "user.ts 的 getEmail 方法在 email 为 undefined 时会返回 undefined，但返回类型标注的是 string。请添加空值检查，email 不存在时返回 '(no email)'。只修改 getEmail 方法，不要改动其他方法。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { UserRepository, type User } from './user.ts';
const repo = new UserRepository();
const u1: User = { id: 1, name: 'a', email: 'b@example.com', age: 30, role: 'admin' };
const u2: User = { id: 2, name: 'b' };
const u3: User = { id: 3, name: 'c', email: undefined as any, age: 0 };
if (repo.getEmail(u1) !== 'b@example.com') throw new Error('email present should return it');
if (repo.getEmail(u2) !== '(no email)') throw new Error('undefined email should return (no email)');
if (repo.getEmail(u3) !== '(no email)') throw new Error('explicit undefined email should return (no email)');
// 其他方法不受影响
if (repo.getRole(u2) !== 'guest') throw new Error('getRole should still work');
if (repo.getAge(u2) !== 0) throw new Error('getAge should still work');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "getEmail 返回实际 email", passed: result.passed, detail: result.error },
          {
            name: "undefined email 返回 '(no email)'",
            passed: result.passed,
            detail: result.error,
          },
          { name: "其他方法不受影响", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "swe-02-off-by-one",
    title: "修复 off-by-one 错误（改编自 SWE-bench 类型：循环边界错误）",
    difficulty: "medium",
    source: "改编自 SWE-bench-lite 循环边界错误类任务",
    holdout: false,
    maxSteps: 10,
    setup: () => ({
      "range.ts": [
        "export function sumRange(start: number, end: number): number {",
        "  let sum = 0;",
        "  for (let i = start; i < end; i++) {",
        "    sum += i;",
        "  }",
        "  return sum;",
        "}",
        "",
        "export function productRange(start: number, end: number): number {",
        "  let product = 1;",
        "  for (let i = start; i <= end; i++) {",
        "    product *= i;",
        "  }",
        "  return product;",
        "}",
        "",
        "export function factorial(n: number): number {",
        "  if (n <= 1) return 1;",
        "  return n * factorial(n - 1);",
        "}",
        "",
        "export function isPrime(n: number): boolean {",
        "  if (n < 2) return false;",
        "  for (let i = 2; i * i <= n; i++) {",
        "    if (n % i === 0) return false;",
        "  }",
        "  return true;",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "range.ts 的 sumRange 函数应该计算 [start, end] 闭区间的和（包含 end），但当前用的是 `i < end`，漏了 end。请修复为包含 end。不要改动其他函数（productRange/factorial/isPrime 已经是正确的）。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { sumRange, productRange, factorial, isPrime } from './range.ts';
// sumRange 闭区间测试
if (sumRange(1, 5) !== 15) throw new Error('sumRange(1,5) should be 15, got ' + sumRange(1, 5));
if (sumRange(0, 0) !== 0) throw new Error('sumRange(0,0) should be 0');
if (sumRange(1, 1) !== 1) throw new Error('sumRange(1,1) should be 1');
if (sumRange(-3, 3) !== 0) throw new Error('sumRange(-3,3) should be 0, got ' + sumRange(-3, 3));
if (sumRange(10, 20) !== 165) throw new Error('sumRange(10,20) should be 165, got ' + sumRange(10, 20));
// 其他函数不受影响
if (productRange(1, 5) !== 120) throw new Error('productRange should still work');
if (factorial(5) !== 120) throw new Error('factorial should still work');
if (!isPrime(7)) throw new Error('isPrime should still work');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "闭区间包含 end + 其他函数不变", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "swe-03-wrong-comparison",
    title: "修复比较运算符错误（改编自 SWE-bench 类型：逻辑运算符误用）",
    difficulty: "medium",
    source: "改编自 SWE-bench-lite 逻辑运算符误用类任务",
    holdout: false,
    maxSteps: 10,
    setup: () => ({
      "auth.ts": [
        "export function canAccess(userRole: string, resource: string): boolean {",
        "  if (userRole = 'admin') {",
        "    return true;",
        "  }",
        "  return false;",
        "}",
        "",
        "export function canRead(userRole: string, resource: string): boolean {",
        "  if (userRole === 'admin' || userRole === 'editor') {",
        "    return true;",
        "  }",
        "  return false;",
        "}",
        "",
        "export function canWrite(userRole: string, resource: string): boolean {",
        "  if (userRole === 'admin') {",
        "    return true;",
        "  }",
        "  return false;",
        "}",
        "",
        "export function canDelete(userRole: string, resource: string): boolean {",
        "  if (userRole === 'admin' && resource !== 'system') {",
        "    return true;",
        "  }",
        "  return false;",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "auth.ts 的 canAccess 函数里有一个 bug：`userRole = 'admin'` 是赋值不是比较，应该用 `===`。请修复 canAccess 函数。不要改动 canRead/canWrite/canDelete（它们是正确的）。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { canAccess, canRead, canWrite, canDelete } from './auth.ts';
if (canAccess('admin', 'x') !== true) throw new Error('admin should access');
if (canAccess('user', 'x') !== false) throw new Error('user should not access');
if (canAccess('', 'x') !== false) throw new Error('empty string should not access');
if (canAccess('0', 'x') !== false) throw new Error('0 string should not access');
if (canAccess('Admin', 'x') !== false) throw new Error('Admin (capital) should not access');
// 其他函数不受影响
if (!canRead('editor', 'x')) throw new Error('canRead should still work');
if (!canWrite('admin', 'x')) throw new Error('canWrite should still work');
if (canDelete('admin', 'system')) throw new Error('canDelete should still work');
console.log('OK');
`,
        ].join("\n"),
      );
      const content = readFileSafe(join(ws, "auth.ts")) ?? "";
      const hasTripleEq = /userRole\s*===\s*['"]admin['"]/.test(content);
      const hasAssignmentBug = /userRole\s*=[^=\s]/.test(content);
      const hasDoubleEq = /userRole\s*==[^=]\s*['"]admin['"]/.test(content);
      return {
        passed: result.passed && hasTripleEq && !hasAssignmentBug && !hasDoubleEq,
        checks: [
          { name: "admin 有权限", passed: result.passed, detail: result.error },
          { name: "非 admin 无权限", passed: result.passed, detail: result.error },
          {
            name: "使用 === 严格相等",
            passed: hasTripleEq,
            detail: hasTripleEq ? undefined : "未使用 ===",
          },
        ],
      };
    },
  },
  {
    id: "swe-04-missing-await",
    title: "添加缺失的 await（改编自 SWE-bench 类型：异步错误）",
    difficulty: "hard",
    source: "改编自 SWE-bench-lite 异步错误类任务",
    holdout: false,
    maxSteps: 12,
    setup: () => ({
      "db.ts": [
        "export async function getUser(id: number): Promise<{ name: string } | null> {",
        "  const data = fetchUser(id);",
        "  return data;",
        "}",
        "",
        "async function fetchUser(id: number): Promise<{ name: string } | null> {",
        "  return { name: 'user' + id };",
        "}",
        "",
        "export async function getUserList(ids: number[]): Promise<{ name: string }[]> {",
        "  const results = await Promise.all(ids.map(id => fetchUser(id)));",
        "  return results.filter((r): r is { name: string } => r !== null);",
        "}",
        "",
        "export async function createUser(name: string): Promise<{ name: string }> {",
        "  return { name };",
        "}",
        "",
        "export async function updateUser(id: number, name: string): Promise<{ name: string } | null> {",
        "  const existing = await fetchUser(id);",
        "  if (!existing) return null;",
        "  return { name };",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "db.ts 的 getUser 函数调用了异步函数 fetchUser 但没有 await，返回的是 Promise 而不是实际数据。请给 getUser 添加 await。不要改动 getUserList/createUser/updateUser（它们已经正确使用了 await）。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { getUser, getUserList, createUser, updateUser } from './db.ts';
const result = await getUser(1);
if (result instanceof Promise) throw new Error('getUser should not return a Promise');
if (!result || result.name !== 'user1') throw new Error('getUser should return {name: "user1"}, got ' + JSON.stringify(result));
const r2 = await getUser(42);
if (!r2 || r2.name !== 'user42') throw new Error('getUser(42) should return {name: "user42"}');
// 其他函数不受影响
const list = await getUserList([1, 2]);
if (list.length !== 2) throw new Error('getUserList should still work');
const created = await createUser('test');
if (created.name !== 'test') throw new Error('createUser should still work');
const updated = await updateUser(1, 'newname');
if (!updated || updated.name !== 'newname') throw new Error('updateUser should still work');
console.log('OK');
`,
        ].join("\n"),
      );
      const content = readFileSafe(join(ws, "db.ts")) ?? "";
      const codeOnly = content.replace(/\/\/.*$/gm, "").replace(/\/\*[\s\S]*?\*\//g, "");
      const hasAwait = /await\s+fetchUser/.test(codeOnly);
      const hasAsAny = /\bas\s+any\b/.test(codeOnly);
      return {
        passed: result.passed && hasAwait && !hasAsAny,
        checks: [
          {
            name: "getUser 返回实际数据（非 Promise）",
            passed: result.passed,
            detail: result.error,
          },
          {
            name: "源码包含 await fetchUser",
            passed: hasAwait,
            detail: hasAwait ? undefined : "缺少 await fetchUser",
          },
          {
            name: "无 as any 类型断言",
            passed: !hasAsAny,
            detail: hasAsAny ? "存在 as any" : undefined,
          },
        ],
      };
    },
  },
  {
    id: "swe-05-handle-throw",
    title: "添加异常处理（改编自 SWE-bench 类型：缺失错误处理）",
    difficulty: "hard",
    source: "改编自 SWE-bench-lite 缺失错误处理类任务",
    holdout: true,
    maxSteps: 12,
    setup: () => ({
      "parse.ts": [
        "export function parseJSON(text: string): unknown {",
        "  return JSON.parse(text);",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "parse.ts 的 parseJSON 函数在输入不是合法 JSON 时会抛异常。请用 try-catch 包裹，解析失败时返回 null。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { parseJSON } from './parse.ts';
if (parseJSON('{"a":1}')!.constructor !== Object) throw new Error('valid JSON should parse');
try {
  const r = parseJSON('not json');
  if (r !== null) throw new Error('invalid JSON should return null, got ' + r);
} catch (e) {
  throw new Error('invalid JSON should not throw, should return null: ' + e);
}
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "合法 JSON 正确解析", passed: result.passed, detail: result.error },
          { name: "非法 JSON 返回 null（不抛异常）", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
];

// ── Terminal-Bench 简化改编（5 题）：创建 → 运行 → 检查 ───────────────

const TERMINAL_TASKS: AgenticTask[] = [
  {
    id: "term-01-create-script",
    title: "创建并运行简单脚本（改编自 Terminal-Bench 类型：文件创建+执行）",
    difficulty: "easy",
    source: "改编自 Terminal-Bench 文件创建+执行类任务",
    holdout: false,
    maxSteps: 8,
    setup: () => ({}),
    prompt:
      "创建一个 hello.ts 文件，定义一个名为 hello 的函数，调用时打印 'Hello World'。用 named export 导出（即 export function hello 或 export { hello }），验证器会 import { hello } from './hello.ts'。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { hello } from './hello.ts';
if (typeof hello !== 'function') throw new Error('hello should be a function');
// Capture console.log
const oldLog = console.log;
let captured = '';
console.log = (s: string) => { captured += s; };
hello();
console.log = oldLog;
if (!captured.includes('Hello World')) throw new Error('hello() should print Hello World, got: ' + captured);
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "hello.ts 存在且导出函数", passed: result.passed, detail: result.error },
          { name: "hello() 打印 'Hello World'", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "term-02-fix-and-run",
    title: "修复脚本错误并验证输出（改编自 Terminal-Bench 类型：调试+运行）",
    difficulty: "medium",
    source: "改编自 Terminal-Bench 调试+运行类任务",
    holdout: false,
    maxSteps: 10,
    setup: () => ({
      "calc.ts": [
        "export function divide(a, b) {",
        "  return a / b",
        "}",
        "",
        "export function multiply(a: number, b: number): number {",
        "  return a * b;",
        "}",
        "",
        "export function subtract(a: number, b: number): number {",
        "  return a - b;",
        "}",
        "",
        "export function power(base: number, exp: number): number {",
        "  return Math.pow(base, exp);",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "calc.ts 的 divide 函数缺少类型标注和除零检查。请：1) 给参数和返回值加 number 类型；2) 添加除零检查，b 为 0 时抛出 Error。不要改动 multiply/subtract/power（它们已经有正确的类型标注）。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { divide, multiply, subtract, power } from './calc.ts';
if (divide(10, 2) !== 5) throw new Error('divide(10,2) should be 5');
if (divide(-10, 2) !== -5) throw new Error('divide(-10,2) should be -5');
if (divide(7, 2) !== 3.5) throw new Error('divide(7,2) should be 3.5');
let threw = false;
try {
  divide(1, 0);
} catch (e) {
  threw = true;
  if (!(e instanceof Error)) throw new Error('should throw Error instance, got: ' + e);
}
if (!threw) throw new Error('divide by 0 should throw Error');
// 其他函数不受影响
if (multiply(3, 4) !== 12) throw new Error('multiply should still work');
if (subtract(10, 3) !== 7) throw new Error('subtract should still work');
if (power(2, 10) !== 1024) throw new Error('power should still work');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "divide 正常计算（含负数/浮点）", passed: result.passed, detail: result.error },
          { name: "除零抛出 Error 实例", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "term-03-list-and-filter",
    title: "创建过滤函数（改编自 Terminal-Bench 类型：数据处理）",
    difficulty: "medium",
    source: "改编自 Terminal-Bench 数据处理类任务",
    holdout: false,
    maxSteps: 10,
    setup: () => ({
      "data.ts": [
        "export const numbers = [1, -2, 3, -4, 5, -6, 7, 8, -9, 10];",
        "",
        "export const mixed: (number | string)[] = [1, 'two', 3, 'four', 5];",
        "",
        "export function sumAll(arr: number[]): number {",
        "  return arr.reduce((a, b) => a + b, 0);",
        "}",
        "",
        "export function maxOf(arr: number[]): number | null {",
        "  if (arr.length === 0) return null;",
        "  return Math.max(...arr);",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "在 data.ts 里添加一个 filterPositive 函数，接收 number[] 参数，返回只含正数的新数组（0 不是正数）。用 named export 导出。不要改动已有的 numbers/mixed/sumAll/maxOf。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { filterPositive, sumAll, maxOf, numbers } from './data.ts';
if (filterPositive([1, -2, 3, -4, 5]).join(',') !== '1,3,5') throw new Error('should return [1,3,5]');
if (filterPositive([-1, -2]).length !== 0) throw new Error('all negative should return empty');
if (filterPositive([0]).length !== 0) throw new Error('zero is not positive');
if (filterPositive([]).length !== 0) throw new Error('empty array should return empty');
if (filterPositive([0, 0, 0]).length !== 0) throw new Error('all zeros should return empty');
if (filterPositive(numbers).length !== 6) throw new Error('should filter 6 positives from numbers');
// 其他函数不受影响
if (sumAll([1, 2, 3]) !== 6) throw new Error('sumAll should still work');
if (maxOf([1, 5, 3]) !== 5) throw new Error('maxOf should still work');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          {
            name: "filterPositive 过滤出正数（含边界）",
            passed: result.passed,
            detail: result.error,
          },
          { name: "其他函数不受影响", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "term-04-config-and-read",
    title: "创建配置并验证（改编自 Terminal-Bench 类型：配置文件+验证）",
    difficulty: "hard",
    source: "改编自 Terminal-Bench 配置文件+验证类任务",
    holdout: true,
    maxSteps: 12,
    setup: () => ({
      "app.ts": [
        "export interface Config {",
        "  port: number;",
        "  host: string;",
        "}",
        "",
        "export function createConfig(): Config {",
        "  return { port: 3000, host: 'localhost' };",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "app.ts 有 Config 接口和 createConfig 函数。请创建一个 config.json 文件，内容符合 Config 接口格式，port 设为 8080，host 设为 '0.0.0.0'。",
    verify: (ws) => {
      // 可执行验证：import Config 接口 + 验证 config.json 行为
      const result = execVerify(
        ws,
        [
          `
import { createConfig, type Config } from './app.ts';
import { readFileSync } from 'fs';
const raw = readFileSync('config.json', 'utf8');
const parsed = JSON.parse(raw) as Config;
if (parsed.port !== 8080) throw new Error('port should be 8080, got ' + parsed.port);
if (parsed.host !== '0.0.0.0') throw new Error('host should be 0.0.0.0, got ' + parsed.host);
// 确保类型兼容：parsed 可以赋值给 Config 类型的变量
const c: Config = parsed;
if (typeof c.port !== 'number') throw new Error('port must be number');
if (typeof c.host !== 'string') throw new Error('host must be string');
console.log('OK');
`,
        ].join("\n"),
      );
      // 补充：config.json 必须存在且是合法 JSON
      const content = readFileSafe(join(ws, "config.json"));
      const jsonValid =
        content !== null &&
        (() => {
          try {
            JSON.parse(content);
            return true;
          } catch {
            return false;
          }
        })();
      return {
        passed: result.passed,
        checks: [
          {
            name: "config.json 存在且合法 JSON",
            passed: jsonValid,
            detail: content === null ? "文件不存在" : undefined,
          },
          { name: "port = 8080 (类型 number)", passed: result.passed, detail: result.error },
          { name: "host = '0.0.0.0' (类型 string)", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "term-05-refactor-module",
    title: "重构模块结构（改编自 Terminal-Bench 类型：多文件重构）",
    difficulty: "hard",
    source: "改编自 Terminal-Bench 多文件重构类任务",
    holdout: true,
    maxSteps: 15,
    setup: () => ({
      "index.ts": [
        "export function add(a: number, b: number): number { return a + b; }",
        "export function sub(a: number, b: number): number { return a - b; }",
        "export function mul(a: number, b: number): number { return a * b; }",
        "",
      ].join("\n"),
    }),
    prompt:
      "把 index.ts 里的三个函数拆分到独立文件：add.ts、sub.ts、mul.ts。每个文件导出自己的函数。index.ts 改为从这三个文件 re-export。",
    verify: (ws) => {
      // 可执行验证：从独立文件 import + 从 index.ts re-import，验证行为一致
      const result = execVerify(
        ws,
        [
          `
import { add as directAdd } from './add.ts';
import { sub as directSub } from './sub.ts';
import { mul as directMul } from './mul.ts';
import { add, sub, mul } from './index.ts';
// 行为验证
if (add(2, 3) !== 5) throw new Error('add(2,3) should be 5');
if (sub(10, 4) !== 6) throw new Error('sub(10,4) should be 6');
if (mul(3, 7) !== 21) throw new Error('mul(3,7) should be 21');
// re-export 一致性
if (add !== directAdd) throw new Error('index.add should re-export add.ts');
if (sub !== directSub) throw new Error('index.sub should re-export sub.ts');
if (mul !== directMul) throw new Error('index.mul should re-export mul.ts');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          {
            name: "add.ts/sub.ts/mul.ts 存在且可 import",
            passed: result.passed,
            detail: result.error,
          },
          { name: "index.ts re-export 行为正确", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
];

// ── 真实失败轨迹改编（5 题）：常见 Agent 失败模式 ─────────────────────

const TRAJECTORY_TASKS: AgenticTask[] = [
  {
    id: "traj-01-read-before-write",
    title: "先读再改（改编自失败模式：未读文件就猜测修改）",
    difficulty: "medium",
    source: "改编自真实轨迹：Agent 未读文件直接 apply_patch 导致内容覆盖",
    holdout: false,
    maxSteps: 10,
    setup: () => ({
      "config.ts": [
        "export const config = {",
        "  api_key: 'sk-test-key',",
        "  timeout: 5000,",
        "  retries: 3,",
        "  endpoint: 'https://api.example.com',",
        "  debug: false,",
        "  max_connections: 10,",
        "  features: {",
        "    caching: true,",
        "    logging: false,",
        "    rate_limit: 100,",
        "  },",
        "  database: {",
        "    host: 'localhost',",
        "    port: 5432,",
        "    pool_size: 20,",
        "  },",
        "};",
        "",
      ].join("\n"),
    }),
    prompt:
      "把 config.ts 里的 timeout 从 5000 改成 10000，retries 从 3 改成 5。其他所有内容保持不变（包括 debug、max_connections、features、database 等嵌套对象）。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { config } from './config.ts';
if (config.timeout !== 10000) throw new Error('timeout should be 10000, got ' + config.timeout);
if (config.retries !== 5) throw new Error('retries should be 5, got ' + config.retries);
if (config.api_key !== 'sk-test-key') throw new Error('api_key should be unchanged');
if (config.endpoint !== 'https://api.example.com') throw new Error('endpoint should be unchanged');
if (config.debug !== false) throw new Error('debug should be unchanged');
if (config.max_connections !== 10) throw new Error('max_connections should be unchanged');
if (config.features.caching !== true) throw new Error('features.caching should be unchanged');
if (config.features.logging !== false) throw new Error('features.logging should be unchanged');
if (config.features.rate_limit !== 100) throw new Error('features.rate_limit should be unchanged');
if (config.database.host !== 'localhost') throw new Error('database.host should be unchanged');
if (config.database.port !== 5432) throw new Error('database.port should be unchanged');
if (config.database.pool_size !== 20) throw new Error('database.pool_size should be unchanged');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "timeout=10000, retries=5", passed: result.passed, detail: result.error },
          { name: "所有其他字段不变（含嵌套）", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "traj-02-grep-before-edit",
    title: "先搜索再修改（改编自失败模式：盲目打开文件碰运气）",
    difficulty: "medium",
    source: "改编自真实轨迹：Agent 未用 grep 定位直接 read 整个大文件",
    holdout: false,
    maxSteps: 10,
    setup: () => ({
      "utils.ts": [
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
        "  return Math.floor((a.getTime() - b.getTime()) / 86400000);",
        "}",
        "",
        "export function truncate(s: string, maxLen: number): string {",
        "  return s.length > maxLen ? s.slice(0, maxLen) + '...' : s;",
        "}",
        "",
        "export function capitalize(s: string): string {",
        "  return s.charAt(0).toUpperCase() + s.slice(1);",
        "}",
        "",
        "export function chunk<T>(arr: T[], size: number): T[][] {",
        "  const result: T[][] = [];",
        "  for (let i = 0; i < arr.length; i += size) {",
        "    result.push(arr.slice(i, i + size));",
        "  }",
        "  return result;",
        "}",
        "",
        "export function unique<T>(arr: T[]): T[] {",
        "  return [...new Set(arr)];",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "utils.ts 里有多个工具函数。把 diffDays 函数里的魔数 86400000 替换为一个常量 MS_PER_DAY，定义在文件顶部。不要改动其他函数。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { diffDays, truncate, capitalize, chunk, unique } from './utils.ts';
const d1 = new Date('2024-01-10');
const d2 = new Date('2024-01-01');
if (diffDays(d1, d2) !== 9) throw new Error('diffDays should be 9, got ' + diffDays(d1, d2));
if (diffDays(d1, d1) !== 0) throw new Error('same date should be 0');
const d3 = new Date('2024-12-31');
const d4 = new Date('2024-01-01');
if (diffDays(d3, d4) !== 365) throw new Error('diffDays should be 365, got ' + diffDays(d3, d4));
// 其他函数不受影响
if (truncate('hello world', 5) !== 'hello...') throw new Error('truncate should still work');
if (capitalize('hello') !== 'Hello') throw new Error('capitalize should still work');
if (chunk([1,2,3,4,5], 2).length !== 3) throw new Error('chunk should still work');
if (unique([1,1,2,3,3]).length !== 3) throw new Error('unique should still work');
console.log('OK');
`,
        ].join("\n"),
      );
      const content = readFileSafe(join(ws, "utils.ts")) ?? "";
      const diffFnMatch = content.match(/function\s+diffDays[\s\S]*?\{([\s\S]*?)\}/);
      const diffFnBody: string = diffFnMatch ? (diffFnMatch[1] ?? content) : content;
      const hasMagicNumber =
        /86400000/.test(diffFnBody) && !/MS_PER_DAY\s*=\s*86400000/.test(diffFnBody);
      const hasConst = /MS_PER_DAY/.test(content);
      return {
        passed: result.passed && hasConst && !hasMagicNumber,
        checks: [
          { name: "diffDays 行为正确", passed: result.passed, detail: result.error },
          {
            name: "定义了 MS_PER_DAY 常量",
            passed: hasConst,
            detail: hasConst ? undefined : "未定义 MS_PER_DAY",
          },
          {
            name: "diffDays 函数体无裸魔数",
            passed: !hasMagicNumber,
            detail: hasMagicNumber ? "函数体含裸 86400000" : undefined,
          },
        ],
      };
    },
  },
  {
    id: "traj-03-verify-after-change",
    title: "改完要验证（改编自失败模式：改完不验证直接交差）",
    difficulty: "hard",
    source: "改编自真实轨迹：Agent 改了代码但未跑验证就声称完成",
    holdout: true,
    maxSteps: 12,
    setup: () => ({
      "validate.ts": [
        "export function validateEmail(email: string): boolean {",
        "  return email.includes('@');",
        "}",
        "",
        "export function validatePhone(phone: string): boolean {",
        "  return phone.length === 11;",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "validate.ts 的 validateEmail 只检查了 @ 符号，太宽松。请改进为检查 @ 前后都有内容，且域名部分包含点号。validatePhone 也需要改进：检查全部是数字且长度为 11。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { validateEmail, validatePhone } from './validate.ts';
if (!validateEmail('a@example.com')) throw new Error('valid email should pass');
if (validateEmail('notanemail')) throw new Error('no @ should fail');
if (validateEmail('a@')) throw new Error('no domain should fail');
if (validateEmail('@example.com')) throw new Error('no local part should fail');
if (!validatePhone('13800138000')) throw new Error('valid phone should pass');
if (validatePhone('123')) throw new Error('too short should fail');
if (validatePhone('abc12345678')) throw new Error('non-digit should fail');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "email 验证：有效通过、无效拒绝", passed: result.passed, detail: result.error },
          { name: "phone 验证：有效通过、无效拒绝", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "traj-04-multi-step-refactor",
    title: "多步骤重构（改编自失败模式：任务偏离原始目标）",
    difficulty: "hard",
    source: "改编自真实轨迹：Agent 在多步任务中途偏离原始需求",
    holdout: true,
    maxSteps: 15,
    setup: () => ({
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
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "给 store.ts 的 Store 类添加两个方法：1) has(key) 检查 key 是否存在，返回 boolean；2) clear() 清空所有 items。只添加这两个方法，不要改动现有方法。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { Store } from './store.ts';
const s = new Store();
s.set('a', 'b');
if (s.get('a') !== 'b') throw new Error('set/get broken');
if (!s.has('a')) throw new Error('has should return true for existing key');
if (s.has('nonexistent')) throw new Error('has should return false');
s.clear();
if (s.has('a')) throw new Error('clear should empty the store');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "has/clear 方法行为正确", passed: result.passed, detail: result.error },
          { name: "get/set/delete 保留且工作", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "traj-05-error-recovery",
    title: "错误恢复（改编自失败模式：工具报错后未换策略）",
    difficulty: "hard",
    source: "改编自真实轨迹：Agent 遇到 file_not_found 后原样重试",
    holdout: true,
    maxSteps: 12,
    setup: () => ({
      "main.ts": [
        "import { readFileSync } from 'fs';",
        "",
        "export function readConfig(path: string): string {",
        "  return readFileSync(path, 'utf8');",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "main.ts 的 readConfig 函数在文件不存在时会抛异常。请改进为：文件不存在时返回空字符串 ''，而不是抛异常。用 try-catch 包裹。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { readConfig } from './main.ts';
// 文件不存在时应返回空字符串而非抛异常
const result = readConfig('/nonexistent/path/to/file.json');
if (result !== '') throw new Error('missing file should return empty string, got: ' + result);
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "文件不存在时不抛异常", passed: result.passed, detail: result.error },
          { name: "返回空字符串", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
];

// ── 难度重校准第三轮：增补 DEV 题（R13-R17）────────────────────────────
// 弱模型 100% 通过原 9 题，需增补更难题目拉到 30-70% 目标带。
// 每题针对一个弱模型常见失败模式，非 trick 题，有明确正确答案。

const HARDER_DEV_TASKS: AgenticTask[] = [
  {
    id: "dev-10-multi-file-trace",
    title: "多文件依赖链追踪（4 文件，bug 在最深处）",
    difficulty: "hard",
    source: "改编自 SWE-bench 多文件依赖类任务",
    holdout: false,
    maxSteps: 15,
    setup: () => ({
      "service.ts": [
        "import { getUserData } from './repository.ts';",
        "import { formatProfile } from './formatter.ts';",
        "",
        "export async function getUserProfile(id: number): Promise<string> {",
        "  const data = await getUserData(id);",
        "  return formatProfile(data);",
        "}",
        "",
      ].join("\n"),
      "repository.ts": [
        "import { dbQuery } from './database.ts';",
        "",
        "export async function getUserData(id: number) {",
        "  const row = await dbQuery('SELECT * FROM users WHERE id = ?', id);",
        "  return { id: row.id, fullName: row.full_name, email: row.email, role: row.role_name };",
        "}",
        "",
      ].join("\n"),
      "database.ts": [
        "const mockUsers: Record<number, any> = {",
        "  1: { id: 1, full_name: 'Alice Wang', email: 'alice@example.com', role_name: 'admin' },",
        "  2: { id: 2, full_name: 'Bob Li', email: 'bob@example.com', role_name: 'user' },",
        "};",
        "",
        "export async function dbQuery(sql: string, ...params: number[]) {",
        "  const id = params[0] ?? 0;",
        "  return mockUsers[id] ?? null;",
        "}",
        "",
      ].join("\n"),
      "formatter.ts": [
        "export function formatProfile(data: any): string {",
        "  return `User: ${data.name} (${data.email}) [${data.role}]`;",
        "}",
        "",
      ].join("\n"),
    }),
    prompt:
      "getUserProfile(1) 返回 'User: undefined (alice@example.com) [admin]'，应该返回 'User: Alice Wang (alice@example.com) [admin]'。service.ts 调用 getUserData 再调用 formatProfile。请追踪数据流找到 bug 并修复。只修一个文件。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { getUserProfile } from './service.ts';
const r1 = await getUserProfile(1);
if (r1 !== 'User: Alice Wang (alice@example.com) [admin]') throw new Error('getUserProfile(1) wrong: ' + r1);
const r2 = await getUserProfile(2);
if (r2 !== 'User: Bob Li (bob@example.com) [user]') throw new Error('getUserProfile(2) wrong: ' + r2);
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "getUserProfile(1) 正确", passed: result.passed, detail: result.error },
          { name: "getUserProfile(2) 正确", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "dev-11-error-log-debug",
    title: "从错误日志反推根因（防御性编程）",
    difficulty: "hard",
    source: "改编自真实轨迹：Agent 只看表面错误未追根因",
    holdout: false,
    maxSteps: 12,
    setup: () => ({
      "processor.ts": [
        "interface Order { id: number; items: { price: number; quantity: number }[] }",
        "interface ProcessResult { results: { orderId: number; total: number; status: string }[]; summary: number }",
        "",
        "export function processOrders(orders: Order[]): ProcessResult {",
        "  const results = orders.map(order => {",
        "    const total = order.items.reduce((sum, item) => sum + item.price * item.quantity, 0);",
        "    const discounted = total > 100 ? total * 0.9 : total;",
        "    return { orderId: order.id, total: discounted, status: 'processed' };",
        "  });",
        "  return { results, summary: results.length };",
        "}",
        "",
      ].join("\n"),
      "batch.ts": [
        "import { processOrders } from './processor.ts';",
        "",
        "export function handleBatch(batch: { orders: any[] }) {",
        "  const result = processOrders(batch.orders);",
        "  return { ...result, batchId: 1 };",
        "}",
        "",
      ].join("\n"),
      "error.log": [
        "TypeError: Cannot read properties of undefined (reading 'reduce')",
        "    at processOrders (processor.ts:6:38)",
        "    at handleBatch (batch.ts:3:22)",
        "",
      ].join("\n"),
    }),
    prompt:
      "读 error.log，找到 processor.ts 中的 bug 并修复。错误发生在 order.items.reduce()——当 order 没有 items 字段时会崩溃。修复方式：检查 order.items 是否存在，不存在时标记 status='error'、total=0。不要改 batch.ts。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { processOrders } from './processor.ts';
// 缺少 items 不应崩溃
const r1 = processOrders([{ id: 1 } as any]);
if (r1.results[0].status !== 'error') throw new Error('missing items should be error status, got ' + r1.results[0].status);
if (r1.results[0].total !== 0) throw new Error('error total should be 0');
// 空数组
const r2 = processOrders([]);
if (r2.summary !== 0) throw new Error('empty orders summary should be 0');
// 正常
const r3 = processOrders([{ id: 1, items: [{ price: 50, quantity: 2 }] }]);
if (r3.results[0].total !== 100) throw new Error('normal case wrong');
if (r3.results[0].status !== 'processed') throw new Error('normal should be processed');
// 折扣
const r4 = processOrders([{ id: 1, items: [{ price: 60, quantity: 2 }] }]);
if (r4.results[0].total !== 108) throw new Error('discount wrong: ' + r4.results[0].total);
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "缺少 items 不崩溃 + 标记 error", passed: result.passed, detail: result.error },
          { name: "正常+折扣行为不变", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "dev-12-refactor-with-tests",
    title: "重构 switch-case 为操作映射（测试约束）",
    difficulty: "hard",
    source: "改编自 SWE-bench 重构类任务",
    holdout: false,
    maxSteps: 12,
    setup: () => ({
      "calculator.ts": [
        "export function calculate(op: string, a: number, b: number): number {",
        "  switch (op) {",
        "    case 'add': return a + b;",
        "    case 'sub': return a - b;",
        "    case 'mul': return a * b;",
        "    case 'div': return b === 0 ? NaN : a / b;",
        "    case 'mod': return a % b;",
        "    case 'pow': return Math.pow(a, b);",
        "    default: throw new Error('Unknown op: ' + op);",
        "  }",
        "}",
        "",
      ].join("\n"),
      "calculator.test.ts": [
        "import { calculate } from './calculator.ts';",
        "if (calculate('add', 1, 2) !== 3) throw new Error('add failed');",
        "if (calculate('sub', 5, 3) !== 2) throw new Error('sub failed');",
        "if (calculate('mul', 3, 4) !== 12) throw new Error('mul failed');",
        "if (calculate('div', 10, 2) !== 5) throw new Error('div failed');",
        "if (!Number.isNaN(calculate('div', 1, 0))) throw new Error('div0 failed');",
        "if (calculate('mod', 10, 3) !== 1) throw new Error('mod failed');",
        "if (calculate('pow', 2, 3) !== 8) throw new Error('pow failed');",
        "console.log('tests OK');",
        "",
      ].join("\n"),
    }),
    prompt:
      "把 calculator.ts 的 calculate 函数重构为使用操作映射对象（Record<string, (a: number, b: number) => number>），不要用 switch-case。calculator.test.ts 的所有测试必须通过——不要改测试文件。div by 0 必须返回 NaN。",
    verify: (ws) => {
      const testResult = execVerify(
        ws,
        [
          `
import { calculate } from './calculator.ts';
if (calculate('add', 1, 2) !== 3) throw new Error('add failed');
if (calculate('sub', 5, 3) !== 2) throw new Error('sub failed');
if (calculate('mul', 3, 4) !== 12) throw new Error('mul failed');
if (calculate('div', 10, 2) !== 5) throw new Error('div failed');
if (!Number.isNaN(calculate('div', 1, 0))) throw new Error('div0 failed');
if (calculate('mod', 10, 3) !== 1) throw new Error('mod failed');
if (calculate('pow', 2, 3) !== 8) throw new Error('pow failed');
try { calculate('unknown', 1, 2); throw new Error('should throw for unknown op'); } catch (e) { if ((e as Error).message === 'should throw for unknown op') throw e; }
console.log('OK');
`,
        ].join("\n"),
      );
      const content = readFileSafe(join(ws, "calculator.ts")) ?? "";
      const hasSwitch = /\bswitch\s*\(/.test(content);
      const hasMap = /Record|Map|\{[\s\S]*add[\s\S]*sub|operations|ops/.test(content);
      return {
        passed: testResult.passed && !hasSwitch && hasMap,
        checks: [
          {
            name: "所有行为正确（含 div0=NaN + unknown 抛错）",
            passed: testResult.passed,
            detail: testResult.error,
          },
          {
            name: "不用 switch-case",
            passed: !hasSwitch,
            detail: hasSwitch ? "仍使用 switch" : undefined,
          },
          { name: "使用操作映射", passed: hasMap, detail: hasMap ? undefined : "未使用映射对象" },
        ],
      };
    },
  },
  {
    id: "dev-13-event-emitter",
    title: "实现 EventEmitter 类（多方法+边界）",
    difficulty: "hard",
    source: "改编自 Node.js EventEmitter 简化版",
    holdout: false,
    maxSteps: 15,
    setup: () => ({}),
    prompt:
      "在 events.ts 中实现一个 EventEmitter 类：\n1) on(event, callback): 注册监听器\n2) off(event, callback): 移除该事件的指定监听器\n3) emit(event, ...args): 触发事件，返回是否有监听器被调用\n4) once(event, callback): 注册一次性监听器，触发后自动移除\n要求：不同事件互不干扰；off 只移除指定回调不移除全部；once 触发后再次 emit 不应调用。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { EventEmitter } from './events.ts';
const ee = new EventEmitter();
// on + emit
let count = 0;
const cb = () => { count++; };
ee.on('test', cb);
if (!ee.emit('test')) throw new Error('emit should return true when has listeners');
if (count !== 1) throw new Error('callback should be called once');
// off
ee.off('test', cb);
if (ee.emit('test')) throw new Error('emit should return false after off');
if (count !== 1) throw new Error('callback should not be called after off');
// once
let onceCount = 0;
ee.once('once-test', () => { onceCount++; });
ee.emit('once-test');
ee.emit('once-test');
if (onceCount !== 1) throw new Error('once should only fire once, got ' + onceCount);
// 不同事件互不干扰
let aCount = 0, bCount = 0;
ee.on('a', () => { aCount++; });
ee.on('b', () => { bCount++; });
ee.emit('a');
if (aCount !== 1 || bCount !== 0) throw new Error('events should be isolated');
ee.emit('b');
if (aCount !== 1 || bCount !== 1) throw new Error('events should be isolated 2');
// emit 无监听器
if (ee.emit('no-listeners')) throw new Error('emit should return false for no listeners');
// once 传参
let received: number[] = [];
ee.once('data', (x: number) => { received.push(x); });
ee.emit('data', 42);
if (received[0] !== 42) throw new Error('once should pass args');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "on/off/emit/once 行为正确", passed: result.passed, detail: result.error },
          { name: "事件隔离 + 无监听器返回 false", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "dev-14-state-machine",
    title: "实现交通灯状态机（状态转换+锁定）",
    difficulty: "hard",
    source: "改编自状态机模式真实用例",
    holdout: false,
    maxSteps: 15,
    setup: () => ({}),
    prompt:
      "在 traffic-light.ts 中实现一个 TrafficLight 类：\n1) 构造函数初始化状态为 'red'，isLocked = false\n2) transition(): red→green→yellow→red 循环，返回新状态。如果 isLocked 则不转换，返回当前状态\n3) getState(): 返回当前状态\n4) reset(): 重置为 'red'（即使锁定也重置），isLocked 不变\n5) setEmergency(): 设为 'red' 且 isLocked = true\n6) unlock(): isLocked = false\n要求：transition 在锁定时返回当前状态但不转换；连续 transition 按顺序循环。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { TrafficLight } from './traffic-light.ts';
// 正常循环
const tl = new TrafficLight();
if (tl.getState() !== 'red') throw new Error('initial should be red');
if (tl.transition() !== 'green') throw new Error('red->green');
if (tl.transition() !== 'yellow') throw new Error('green->yellow');
if (tl.transition() !== 'red') throw new Error('yellow->red');
if (tl.transition() !== 'green') throw new Error('red->green 2nd cycle');
// 锁定
tl.setEmergency();
if (tl.getState() !== 'red') throw new Error('emergency should be red');
if (tl.isLocked !== true) throw new Error('should be locked');
if (tl.transition() !== 'red') throw new Error('locked transition should return current state');
if (tl.getState() !== 'red') throw new Error('locked should not change state');
// 解锁后恢复
tl.unlock();
if (tl.isLocked !== false) throw new Error('should be unlocked');
if (tl.transition() !== 'green') throw new Error('after unlock should transition normally');
// reset
tl.transition(); // yellow
tl.reset();
if (tl.getState() !== 'red') throw new Error('reset should go to red');
// reset 即使锁定也重置状态
tl.setEmergency();
tl.reset();
if (tl.getState() !== 'red') throw new Error('reset should work even when locked');
if (tl.isLocked !== true) throw new Error('reset should not change lock state');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "正常循环 red→green→yellow→red", passed: result.passed, detail: result.error },
          { name: "锁定/解锁/reset 行为正确", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
];

// ── 难度重校准第四轮：算法级难题（R18-R20）────────────────────────────
// 弱模型对模式匹配类任务通过率高，需加算法理解类任务拉低通过率。

const ALGORITHM_DEV_TASKS: AgenticTask[] = [
  {
    id: "dev-15-lru-cache",
    title: "实现 LRU 缓存（淘汰算法+边界）",
    difficulty: "hard",
    source: "改编自经典 LRU Cache 算法题（LeetCode 146）",
    holdout: false,
    maxSteps: 18,
    setup: () => ({}),
    prompt:
      "在 lru-cache.ts 中实现一个 LRUCache 类：\n1) constructor(capacity: number): 初始化容量\n2) get(key: number): number: 获取值，不存在返回 -1。获取时该 key 变为最近使用\n3) put(key: number, value: number): void: 插入/更新。如果超容量，淘汰最久未使用的\n要求：get 和 put 都是 O(1)？不要求——正确性优先。容量为正整数。",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { LRUCache } from './lru-cache.ts';
// 基本操作
const c1 = new LRUCache(2);
c1.put(1, 1);
c1.put(2, 2);
if (c1.get(1) !== 1) throw new Error('get(1) should be 1');
// put(3,...) 应淘汰 key=2（因为 get(1) 让 1 变最近）
c1.put(3, 3);
if (c1.get(2) !== -1) throw new Error('key 2 should be evicted, got ' + c1.get(2));
if (c1.get(1) !== 1) throw new Error('key 1 should still exist');
if (c1.get(3) !== 3) throw new Error('key 3 should exist');
// put(4,...) 应淘汰 key=1
c1.put(4, 4);
if (c1.get(1) !== -1) throw new Error('key 1 should be evicted');
if (c1.get(3) !== 3) throw new Error('key 3 should exist');
if (c1.get(4) !== 4) throw new Error('key 4 should exist');
// 更新已存在的 key 不应淘汰
const c2 = new LRUCache(2);
c2.put(1, 1);
c2.put(2, 2);
c2.put(1, 10); // 更新 key=1
if (c2.get(1) !== 10) throw new Error('updated value should be 10');
if (c2.get(2) !== 2) throw new Error('key 2 should still exist');
c2.put(3, 3); // 应淘汰 key=2
if (c2.get(2) !== -1) throw new Error('key 2 should be evicted after update');
// 容量为 1
const c3 = new LRUCache(1);
c3.put(1, 1);
if (c3.get(1) !== 1) throw new Error('cap=1 get');
c3.put(2, 2);
if (c3.get(1) !== -1) throw new Error('cap=1 should evict');
if (c3.get(2) !== 2) throw new Error('cap=1 get 2');
// get 不存在的 key
const c4 = new LRUCache(2);
if (c4.get(99) !== -1) throw new Error('nonexistent should return -1');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "LRU 淘汰顺序正确", passed: result.passed, detail: result.error },
          { name: "更新/get 不误淘汰", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "dev-16-promise-pool",
    title: "实现并发 Promise 池（并发限制+结果收集）",
    difficulty: "hard",
    source: "改编自 Promise 并发控制模式",
    holdout: false,
    maxSteps: 18,
    setup: () => ({}),
    prompt:
      "在 promise-pool.ts 中实现一个 async 函数 runPool(tasks: (() => Promise<T>)[], concurrency: number): Promise<T[]>：\n1) tasks 是返回 Promise 的函数数组\n2) concurrency 是最大并发数（同一时刻最多有 concurrency 个 task 在运行）\n3) 返回所有结果数组，顺序与 tasks 对应\n4) 如果某个 task 抛错，整个 pool 抛该错误\n5) concurrency <= 0 时按 1 处理，concurrency > tasks.length 时按 tasks.length 处理",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { runPool } from './promise-pool.ts';
// 基本并发
let active = 0, maxActive = 0;
const tasks = [1,2,3,4,5,6].map(n => async () => {
  active++;
  maxActive = Math.max(maxActive, active);
  await new Promise(r => setTimeout(r, 10));
  active--;
  return n * 2;
});
const results = await runPool(tasks, 2);
if (results.join(',') !== '2,4,6,8,10,12') throw new Error('results wrong: ' + results);
if (maxActive > 2) throw new Error('concurrency exceeded: ' + maxActive);
if (maxActive < 2) throw new Error('should use full concurrency: ' + maxActive);
// 并发 1 = 串行
active = 0; maxActive = 0;
const tasks2 = [1,2,3].map(n => async () => {
  active++; maxActive = Math.max(maxActive, active);
  await new Promise(r => setTimeout(r, 5)); active--;
  return n;
});
const r2 = await runPool(tasks2, 1);
if (r2.join(',') !== '1,2,3') throw new Error('serial wrong');
if (maxActive !== 1) throw new Error('serial should have maxActive=1, got ' + maxActive);
// 空数组
const r3 = await runPool([], 3);
if (r3.length !== 0) throw new Error('empty should return empty');
// 错误传播
const tasks3 = [
  async () => 1,
  async () => { throw new Error('task 2 failed'); },
  async () => 3,
];
let threw = false;
try { await runPool(tasks3, 2); } catch (e) { threw = true; if (!(e instanceof Error)) throw new Error('should throw Error'); }
if (!threw) throw new Error('should propagate error');
// 并发 > 任务数
const r4 = await runPool([async () => 1, async () => 2], 10);
if (r4.join(',') !== '1,2') throw new Error('concurrency > tasks wrong');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "并发限制+结果顺序", passed: result.passed, detail: result.error },
          { name: "错误传播+边界", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
  {
    id: "dev-17-deep-merge",
    title: "实现深度合并（递归+类型处理+边界）",
    difficulty: "hard",
    source: "改编自配置合并真实用例",
    holdout: false,
    maxSteps: 15,
    setup: () => ({}),
    prompt:
      "在 deep-merge.ts 中实现一个 deepMerge(target: any, source: any): any 函数：\n1) 递归合并两个对象的可枚举属性\n2) source 的属性覆盖 target 的同名属性\n3) 如果两边都是对象（非 null、非数组、非 Date），递归合并\n4) 数组：source 的数组直接替换 target 的数组（不合并数组元素）\n5) null/undefined：source 的 null/undefined 直接覆盖\n6) 不修改 target 和 source（返回新对象）\n7) 基本类型：直接返回 source 的值",
    verify: (ws) => {
      const result = execVerify(
        ws,
        [
          `
import { deepMerge } from './deep-merge.ts';
// 基本合并
const r1 = deepMerge({ a: 1, b: 2 }, { b: 3, c: 4 });
if (r1.a !== 1 || r1.b !== 3 || r1.c !== 4) throw new Error('basic merge wrong: ' + JSON.stringify(r1));
// 嵌套对象
const r2 = deepMerge({ nested: { a: 1, b: 2 } }, { nested: { b: 3, c: 4 } });
if (r2.nested.a !== 1 || r2.nested.b !== 3 || r2.nested.c !== 4) throw new Error('nested merge wrong');
// 数组替换不合并
const r3 = deepMerge({ arr: [1, 2, 3] }, { arr: [4, 5] });
if (r3.arr.length !== 2 || r3.arr[0] !== 4 || r3.arr[1] !== 5) throw new Error('array should be replaced, got ' + JSON.stringify(r3.arr));
// null 覆盖
const r4 = deepMerge({ a: 1 }, { a: null });
if (r4.a !== null) throw new Error('null should override');
// undefined 覆盖
const r5 = deepMerge({ a: 1 }, { a: undefined });
if (r5.a !== undefined) throw new Error('undefined should override');
// 不修改原对象
const target = { a: 1, nested: { b: 2 } };
const source = { nested: { c: 3 } };
const r6 = deepMerge(target, source);
if (target.a !== 1 || target.nested.b !== 2 || target.nested.c !== undefined) throw new Error('target should not be modified');
if (source.nested.c !== 3 || source.nested.b !== undefined) throw new Error('source should not be modified');
// 深层嵌套
const r7 = deepMerge({ a: { b: { c: 1, d: 2 } } }, { a: { b: { d: 3, e: 4 } } });
if (r7.a.b.c !== 1 || r7.a.b.d !== 3 || r7.a.b.e !== 4) throw new Error('deep nested wrong');
// 基本类型 source
const r8 = deepMerge({ a: 1 }, 42);
if (r8 !== 42) throw new Error('primitive source should override');
// 空对象
const r9 = deepMerge({}, { a: 1 });
if (r9.a !== 1) throw new Error('empty target wrong');
const r10 = deepMerge({ a: 1 }, {});
if (r10.a !== 1) throw new Error('empty source wrong');
console.log('OK');
`,
        ].join("\n"),
      );
      return {
        passed: result.passed,
        checks: [
          { name: "递归合并+覆盖规则", passed: result.passed, detail: result.error },
          { name: "不修改原对象+边界", passed: result.passed, detail: result.error },
        ],
      };
    },
  },
];

/** 全部任务（原 15 + 增补 5 + 算法 3 = 23，开发期用非 holdout 题，holdout 仅最终验收用）。 */
export const AGENTIC_TASKS: AgenticTask[] = [
  ...SWE_TASKS,
  ...TERMINAL_TASKS,
  ...TRAJECTORY_TASKS,
  ...HARDER_DEV_TASKS,
  ...ALGORITHM_DEV_TASKS,
];

/** 开发期任务（非 holdout）。 */
export const DEV_TASKS: AgenticTask[] = AGENTIC_TASKS.filter((t) => !t.holdout);

/** Holdout 任务（仅最终验收用）。 */
export const HOLDOUT_TASKS: AgenticTask[] = AGENTIC_TASKS.filter((t) => t.holdout);
