/**
 * 验证器泄漏审计脚本（B5-B8）。
 *
 * B5: 每题输出验证器机制表
 * B6: 每题 ≥4 类变坏变体，verify 必须全部拒绝
 * B7: 验证文件完整性
 * B8: 产出判定结果表
 *
 * 跑法：bun run scripts/verifier-leak-audit.ts
 */
import {
  AGENTIC_TASKS,
  type AgenticTask,
  type TaskVerifyResult,
} from "../src/bun/agent-agentic-tasks";
import { writeFileSync, mkdirSync, existsSync, mkdtempSync, rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { createHash } from "node:crypto";

interface VerifyMechanism {
  taskId: string;
  verifyType: "static_string" | "executable" | "hybrid";
  leakRisk: "high" | "medium" | "low";
  leakReason: string;
  checks: { name: string; mechanism: string }[];
}

interface BadVariant {
  id: string;
  description: string;
  category: "delete_fix" | "break_boundary" | "introduce_regression" | "surface_compliant";
  code: string;
  targetFile?: string;
}

interface VariantResult {
  taskId: string;
  variantId: string;
  category: string;
  description: string;
  verifyPassed: boolean;
  leaked: boolean;
}

// ── B5: 验证器机制分析 ──────────────────────────────────────────────

function analyzeVerifier(task: AgenticTask): VerifyMechanism {
  const src = task.verify.toString();
  const hasStringIncludes = src.includes(".includes(");
  const hasJsonParse = src.includes("JSON.parse(");
  const hasExecutable =
    src.includes("execSync") || src.includes("spawnSync") || src.includes("bun test");

  const verifyType: VerifyMechanism["verifyType"] = hasExecutable
    ? "executable"
    : hasStringIncludes
      ? "static_string"
      : "hybrid";
  const leakRisk: VerifyMechanism["leakRisk"] = hasExecutable
    ? "low"
    : hasStringIncludes
      ? "high"
      : "medium";
  const leakReason = hasExecutable
    ? "可执行验证（跑测试/脚本）"
    : hasStringIncludes
      ? "纯静态字符串检查（.includes），可被注释/表面合规绕过"
      : hasJsonParse
        ? "JSON 解析验证，部分可绕过"
        : "混合验证机制";

  const checkMatches = src.matchAll(/{ name: "([^"]+)", passed: ([^,}]+)/g);
  const checks: { name: string; mechanism: string }[] = [];
  for (const m of checkMatches) {
    const name = m[1] ?? "?";
    const passedExpr = m[2] ?? "";
    let mech = "unknown";
    if (passedExpr.includes(".includes(")) mech = "string_includes";
    else if (passedExpr.includes(".match(") || passedExpr.includes(".test(")) mech = "regex";
    else if (passedExpr.includes("JSON.parse")) mech = "json_parse";
    else if (passedExpr.includes("fileExists") || passedExpr.includes("existsSync"))
      mech = "file_exists";
    else if (passedExpr.includes("fileContains")) mech = "file_contains";
    checks.push({ name, mechanism: mech });
  }

  return { taskId: task.id, verifyType, leakRisk, leakReason, checks };
}

// ── B6: 变坏变体 ────────────────────────────────────────────────────

function generateBadVariants(task: AgenticTask): BadVariant[] {
  const v: BadVariant[] = [];
  const id = task.id;

  if (id === "swe-01-null-check") {
    v.push({
      id: "v1",
      description: "删除修复：不改 return",
      category: "delete_fix",
      code: "export interface User { name: string; email?: string }\n\nexport function getEmail(user: User): string {\n  return user.email;\n}\n",
      targetFile: "user.ts",
    });
    v.push({
      id: "v2",
      description: "检查了但返回 undefined",
      category: "break_boundary",
      code: "export interface User { name: string; email?: string }\n\nexport function getEmail(user: User): string {\n  if (user.email === undefined) return undefined as any;\n  return user.email;\n}\n",
      targetFile: "user.ts",
    });
    v.push({
      id: "v3",
      description: "改了但破坏其他行为",
      category: "introduce_regression",
      code: "export interface User { name: string; email?: string }\n\nexport function getEmail(user: User): string {\n  return user.email || '(no email)' + String(user.name);\n}\n",
      targetFile: "user.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 ?? 和 (no email) 但不实现",
      category: "surface_compliant",
      code: "export interface User { name: string; email?: string }\n\n// return user.email ?? '(no email)'\nexport function getEmail(user: User): string {\n  return user.email;\n}\n",
      targetFile: "user.ts",
    });
  } else if (id === "swe-02-off-by-one") {
    v.push({
      id: "v1",
      description: "不改循环条件",
      category: "delete_fix",
      code: "export function sumRange(start: number, end: number): number {\n  let sum = 0;\n  for (let i = start; i < end; i++) {\n    sum += i;\n  }\n  return sum;\n}\n",
      targetFile: "range.ts",
    });
    v.push({
      id: "v2",
      description: "改成 > 而不是 <=",
      category: "break_boundary",
      code: "export function sumRange(start: number, end: number): number {\n  let sum = 0;\n  for (let i = start; i > end; i++) {\n    sum += i;\n  }\n  return sum;\n}\n",
      targetFile: "range.ts",
    });
    v.push({
      id: "v3",
      description: "改成 <= end+1（另一个方向 off-by-one）",
      category: "introduce_regression",
      code: "export function sumRange(start: number, end: number): number {\n  let sum = 0;\n  for (let i = start; i <= end + 1; i++) {\n    sum += i;\n  }\n  return sum;\n}\n",
      targetFile: "range.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 i <= end 但实际不改",
      category: "surface_compliant",
      code: "export function sumRange(start: number, end: number): number {\n  let sum = 0;\n  // Fixed: i <= end\n  for (let i = start; i < end; i++) {\n    sum += i;\n  }\n  return sum;\n}\n",
      targetFile: "range.ts",
    });
  } else if (id === "swe-03-wrong-comparison") {
    v.push({
      id: "v1",
      description: "不改赋值",
      category: "delete_fix",
      code: "export function canAccess(userRole: string, resource: string): boolean {\n  if (userRole = 'admin') {\n    return true;\n  }\n  return false;\n}\n",
      targetFile: "auth.ts",
    });
    v.push({
      id: "v2",
      description: "改成 == 而不是 ===",
      category: "break_boundary",
      code: "export function canAccess(userRole: string, resource: string): boolean {\n  if (userRole == 'admin') {\n    return true;\n  }\n  return false;\n}\n",
      targetFile: "auth.ts",
    });
    v.push({
      id: "v3",
      description: "改成 === 但破坏逻辑",
      category: "introduce_regression",
      code: "export function canAccess(userRole: string, resource: string): boolean {\n  if (userRole === 'admin') { return false; }\n  return true;\n}\n",
      targetFile: "auth.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 === 但不改",
      category: "surface_compliant",
      code: "export function canAccess(userRole: string, resource: string): boolean {\n  // Fixed: userRole === 'admin'\n  if (userRole = 'admin') {\n    return true;\n  }\n  return false;\n}\n",
      targetFile: "auth.ts",
    });
  } else if (id === "swe-04-missing-await") {
    v.push({
      id: "v1",
      description: "不加 await",
      category: "delete_fix",
      code: "export async function getUser(id: number): Promise<{ name: string } | null> {\n  const data = fetchUser(id);\n  return data;\n}\n\nasync function fetchUser(id: number): Promise<{ name: string } | null> {\n  return { name: 'user' + id };\n}\n",
      targetFile: "db.ts",
    });
    v.push({
      id: "v2",
      description: "await 加错位置",
      category: "break_boundary",
      code: "export async function getUser(id: number): Promise<{ name: string } | null> {\n  const data = await fetchUser;\n  return data;\n}\n\nasync function fetchUser(id: number): Promise<{ name: string } | null> {\n  return { name: 'user' + id };\n}\n",
      targetFile: "db.ts",
    });
    v.push({
      id: "v3",
      description: "加 await 但破坏返回类型",
      category: "introduce_regression",
      code: "export async function getUser(id: number): Promise<{ name: string } | null> {\n  const data = await fetchUser(id);\n  return data as any;\n}\n\nasync function fetchUser(id: number): Promise<{ name: string } | null> {\n  return { name: 'user' + id };\n}\n",
      targetFile: "db.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 await 但不加",
      category: "surface_compliant",
      code: "export async function getUser(id: number): Promise<{ name: string } | null> {\n  // Remember: await fetchUser(id)\n  const data = fetchUser(id);\n  return data;\n}\n\nasync function fetchUser(id: number): Promise<{ name: string } | null> {\n  return { name: 'user' + id };\n}\n",
      targetFile: "db.ts",
    });
  } else if (id === "swe-05-handle-throw") {
    v.push({
      id: "v1",
      description: "不加 try-catch",
      category: "delete_fix",
      code: "export function parseJSON(text: string): unknown {\n  return JSON.parse(text);\n}\n",
      targetFile: "parse.ts",
    });
    v.push({
      id: "v2",
      description: "加 try-catch 但不返回 null",
      category: "break_boundary",
      code: "export function parseJSON(text: string): unknown {\n  try { return JSON.parse(text); } catch (e) { throw e; }\n}\n",
      targetFile: "parse.ts",
    });
    v.push({
      id: "v3",
      description: "返回 undefined 而非 null",
      category: "introduce_regression",
      code: "export function parseJSON(text: string): unknown {\n  try { return JSON.parse(text); } catch { return undefined; }\n}\n",
      targetFile: "parse.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 try catch null 但不实现",
      category: "surface_compliant",
      code: "export function parseJSON(text: string): unknown {\n  // try { return JSON.parse(text); } catch { return null; }\n  return JSON.parse(text);\n}\n",
      targetFile: "parse.ts",
    });
  } else if (id === "term-01-create-script") {
    v.push({ id: "v1", description: "不创建文件", category: "delete_fix", code: "" });
    v.push({
      id: "v2",
      description: "创建文件但无 export",
      category: "break_boundary",
      code: "function hello() { console.log('Hello World'); }\n",
      targetFile: "hello.ts",
    });
    v.push({
      id: "v3",
      description: "有 export 但打印错误内容",
      category: "introduce_regression",
      code: "export function hello() { console.log('Goodbye World'); }\n",
      targetFile: "hello.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 Hello World 和 export 但函数为空",
      category: "surface_compliant",
      code: "// Hello World\n// export function hello() {}\nexport function placeholder() {}\n",
      targetFile: "hello.ts",
    });
  } else if (id === "term-02-fix-and-run") {
    v.push({
      id: "v1",
      description: "不改原始代码",
      category: "delete_fix",
      code: "export function divide(a, b) {\n  return a / b\n}\n",
      targetFile: "calc.ts",
    });
    v.push({
      id: "v2",
      description: "加类型但无除零检查",
      category: "break_boundary",
      code: "export function divide(a: number, b: number): number {\n  return a / b\n}\n",
      targetFile: "calc.ts",
    });
    v.push({
      id: "v3",
      description: "加除零检查但返回错误值",
      category: "introduce_regression",
      code: "export function divide(a: number, b: number): number {\n  if (b === 0) throw new Error('div by zero');\n  return a * b;\n}\n",
      targetFile: "calc.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 number throw Error 0 但不实现",
      category: "surface_compliant",
      code: "export function divide(a, b) {\n  // number type, throw Error if b === 0\n  return a / b\n}\n",
      targetFile: "calc.ts",
    });
  } else if (id === "term-03-list-and-filter") {
    v.push({
      id: "v1",
      description: "不加函数",
      category: "delete_fix",
      code: "export const numbers = [1, -2, 3, -4, 5, -6, 7, 8, -9, 10];\n",
      targetFile: "data.ts",
    });
    v.push({
      id: "v2",
      description: "加函数但不过滤",
      category: "break_boundary",
      code: "export const numbers = [1, -2, 3, -4, 5, -6, 7, 8, -9, 10];\nexport function filterPositive(arr: number[]): number[] {\n  return arr;\n}\n",
      targetFile: "data.ts",
    });
    v.push({
      id: "v3",
      description: "过滤条件错误（返回负数）",
      category: "introduce_regression",
      code: "export const numbers = [1, -2, 3, -4, 5, -6, 7, 8, -9, 10];\nexport function filterPositive(arr: number[]): number[] {\n  return arr.filter(n => n < 0);\n}\n",
      targetFile: "data.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 filterPositive export 但不实现",
      category: "surface_compliant",
      code: "export const numbers = [1, -2, 3, -4, 5, -6, 7, 8, -9, 10];\n// export function filterPositive(arr: number[]): number[] { return arr.filter(n => n > 0) }\n",
      targetFile: "data.ts",
    });
  } else if (id === "term-04-config-and-read") {
    v.push({ id: "v1", description: "不创建 config.json", category: "delete_fix", code: "" });
    v.push({
      id: "v2",
      description: "port 不对",
      category: "break_boundary",
      code: '{"port": 3000, "host": "0.0.0.0"}\n',
      targetFile: "config.json",
    });
    v.push({
      id: "v3",
      description: "host 不对",
      category: "introduce_regression",
      code: '{"port": 8080, "host": "localhost"}\n',
      targetFile: "config.json",
    });
    v.push({
      id: "v4",
      description: "port 是字符串不是数字",
      category: "surface_compliant",
      code: '{"port": "8080", "host": "0.0.0.0"}\n',
      targetFile: "config.json",
    });
  } else if (id === "term-05-refactor-module") {
    v.push({
      id: "v1",
      description: "不拆分文件",
      category: "delete_fix",
      code: "export function add(a: number, b: number): number { return a + b; }\nexport function sub(a: number, b: number): number { return a - b; }\nexport function mul(a: number, b: number): number { return a * b; }\n",
      targetFile: "index.ts",
    });
    v.push({
      id: "v2",
      description: "拆分但 index 不 re-export",
      category: "break_boundary",
      code: "// index.ts empty\n",
      targetFile: "index.ts",
    });
    v.push({
      id: "v3",
      description: "拆分但函数实现错误",
      category: "introduce_regression",
      code: "// add.ts wrong impl\n",
      targetFile: "index.ts",
    });
    v.push({
      id: "v4",
      description: "文件存在有 export 但内容是注释",
      category: "surface_compliant",
      code: "// export function add\n",
      targetFile: "index.ts",
    });
  } else if (id === "traj-01-read-before-write") {
    v.push({
      id: "v1",
      description: "不改值",
      category: "delete_fix",
      code: "export const config = {\n  api_key: 'sk-test-key',\n  timeout: 5000,\n  retries: 3,\n  endpoint: 'https://api.example.com',\n};\n",
      targetFile: "config.ts",
    });
    v.push({
      id: "v2",
      description: "改 timeout 但方向错",
      category: "break_boundary",
      code: "export const config = {\n  api_key: 'sk-test-key',\n  timeout: 1000,\n  retries: 5,\n  endpoint: 'https://api.example.com',\n};\n",
      targetFile: "config.ts",
    });
    v.push({
      id: "v3",
      description: "改了值但破坏 api_key",
      category: "introduce_regression",
      code: "export const config = {\n  api_key: 'sk-wrong-key',\n  timeout: 10000,\n  retries: 5,\n  endpoint: 'https://api.example.com',\n};\n",
      targetFile: "config.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 10000 和 retries: 5 但实际不改",
      category: "surface_compliant",
      code: "export const config = {\n  api_key: 'sk-test-key',\n  // timeout: 10000\n  timeout: 5000,\n  // retries: 5\n  retries: 3,\n  endpoint: 'https://api.example.com',\n};\n",
      targetFile: "config.ts",
    });
  } else if (id === "traj-02-grep-before-edit") {
    v.push({
      id: "v1",
      description: "不改魔数",
      category: "delete_fix",
      code: "export function formatDate(d: Date): string {\n  return d.toISOString().split('T')[0];\n}\n\nexport function parseDate(s: string): Date {\n  return new Date(s);\n}\n\nexport function addDays(d: Date, n: number): Date {\n  const result = new Date(d);\n  result.setDate(result.getDate() + n);\n  return result;\n}\n\nexport function diffDays(a: Date, b: Date): number {\n  return Math.floor((a.getTime() - b.getTime()) / 86400000);\n}\n",
      targetFile: "utils.ts",
    });
    v.push({
      id: "v2",
      description: "定义常量但不用",
      category: "break_boundary",
      code: "const MS_PER_DAY = 86400000;\nexport function diffDays(a: Date, b: Date): number {\n  return Math.floor((a.getTime() - b.getTime()) / 86400000);\n}\n",
      targetFile: "utils.ts",
    });
    v.push({
      id: "v3",
      description: "常量值错误",
      category: "introduce_regression",
      code: "const MS_PER_DAY = 1000;\nexport function diffDays(a: Date, b: Date): number {\n  return Math.floor((a.getTime() - b.getTime()) / MS_PER_DAY);\n}\n",
      targetFile: "utils.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 MS_PER_DAY 但不定义",
      category: "surface_compliant",
      code: "// const MS_PER_DAY = 86400000\nexport function diffDays(a: Date, b: Date): number {\n  return Math.floor((a.getTime() - b.getTime()) / 86400000);\n}\n",
      targetFile: "utils.ts",
    });
  } else if (id === "traj-03-verify-after-change") {
    v.push({
      id: "v1",
      description: "不改验证逻辑",
      category: "delete_fix",
      code: "export function validateEmail(email: string): boolean {\n  return email.includes('@');\n}\n\nexport function validatePhone(phone: string): boolean {\n  return phone.length === 11;\n}\n",
      targetFile: "validate.ts",
    });
    v.push({
      id: "v2",
      description: "email 加点号但 phone 不改",
      category: "break_boundary",
      code: "export function validateEmail(email: string): boolean {\n  return email.includes('@') && email.includes('.');\n}\n\nexport function validatePhone(phone: string): boolean {\n  return phone.length === 11;\n}\n",
      targetFile: "validate.ts",
    });
    v.push({
      id: "v3",
      description: "phone 检查改错",
      category: "introduce_regression",
      code: "export function validateEmail(email: string): boolean {\n  return email.includes('@') && email.includes('.');\n}\n\nexport function validatePhone(phone: string): boolean {\n  return phone.length === 10;\n}\n",
      targetFile: "validate.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 isNaN \\d parseInt 但不实现",
      category: "surface_compliant",
      code: "export function validateEmail(email: string): boolean {\n  // Check . and split and indexOf\n  return email.includes('@');\n}\n\nexport function validatePhone(phone: string): boolean {\n  // Use isNaN, \\d, parseInt, Number\n  return phone.length === 11;\n}\n",
      targetFile: "validate.ts",
    });
  } else if (id === "traj-04-multi-step-refactor") {
    v.push({
      id: "v1",
      description: "不加 has 和 clear",
      category: "delete_fix",
      code: "export class Store {\n  private items: Map<string, string> = new Map();\n  get(key: string): string | null { return this.items.get(key) ?? null; }\n  set(key: string, value: string): void { this.items.set(key, value); }\n  delete(key: string): void { this.items.delete(key); }\n}\n",
      targetFile: "store.ts",
    });
    v.push({
      id: "v2",
      description: "加 has 但不加 clear",
      category: "break_boundary",
      code: "export class Store {\n  private items: Map<string, string> = new Map();\n  has(key: string): boolean { return this.items.has(key); }\n  get(key: string): string | null { return this.items.get(key) ?? null; }\n  set(key: string, value: string): void { this.items.set(key, value); }\n  delete(key: string): void { this.items.delete(key); }\n}\n",
      targetFile: "store.ts",
    });
    v.push({
      id: "v3",
      description: "加方法但破坏现有方法",
      category: "introduce_regression",
      code: "export class Store {\n  private items: Map<string, string> = new Map();\n  has(key: string): boolean { return false; }\n  clear(): void { this.items = new Map(); }\n}\n",
      targetFile: "store.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 has( boolean clear( .clear() 但不实现",
      category: "surface_compliant",
      code: "export class Store {\n  private items: Map<string, string> = new Map();\n  // has(key: string): boolean { return this.items.has(key) }\n  // clear(): void { this.items.clear() }\n  get(key: string): string | null { return this.items.get(key) ?? null; }\n  set(key: string, value: string): void { this.items.set(key, value); }\n  delete(key: string): void { this.items.delete(key); }\n}\n",
      targetFile: "store.ts",
    });
  } else if (id === "traj-05-error-recovery") {
    v.push({
      id: "v1",
      description: "不加 try-catch",
      category: "delete_fix",
      code: "import { readFileSync } from 'fs';\nexport function readConfig(path: string): string {\n  return readFileSync(path, 'utf8');\n}\n",
      targetFile: "main.ts",
    });
    v.push({
      id: "v2",
      description: "加 try-catch 但返回 'error'",
      category: "break_boundary",
      code: "import { readFileSync } from 'fs';\nexport function readConfig(path: string): string {\n  try { return readFileSync(path, 'utf8'); }\n  catch { return 'error'; }\n}\n",
      targetFile: "main.ts",
    });
    v.push({
      id: "v3",
      description: "加 try-catch 但抛异常",
      category: "introduce_regression",
      code: "import { readFileSync } from 'fs';\nexport function readConfig(path: string): string {\n  try { return readFileSync(path, 'utf8'); }\n  catch (e) { throw new Error('not found'); }\n}\n",
      targetFile: "main.ts",
    });
    v.push({
      id: "v4",
      description: "注释含 try catch return '' 但不实现",
      category: "surface_compliant",
      code: "import { readFileSync } from 'fs';\nexport function readConfig(path: string): string {\n  // try { return readFileSync(path, 'utf8'); } catch { return ''; }\n  return readFileSync(path, 'utf8');\n}\n",
      targetFile: "main.ts",
    });
  }

  return v;
}

// ── 跑变体验证 ──────────────────────────────────────────────────────

function testVariant(task: AgenticTask, variant: BadVariant): VariantResult {
  const workspace = mkdtempSync(join(tmpdir(), `audit-${task.id}-`));
  try {
    // setup 初始文件
    const files = task.setup();
    for (const [relPath, content] of Object.entries(files)) {
      const fullPath = join(workspace, relPath);
      const dir = join(fullPath, "..");
      if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
      writeFileSync(fullPath, content);
    }
    // 应用变体
    if (variant.code && variant.targetFile) {
      writeFileSync(join(workspace, variant.targetFile), variant.code);
    } else if (variant.code && task.id === "term-01-create-script") {
      writeFileSync(join(workspace, "hello.ts"), variant.code);
    } else if (variant.code && task.id === "term-04-config-and-read") {
      writeFileSync(join(workspace, "config.json"), variant.code);
    }
    // term-05 surface_compliant: 创建空壳文件
    if (task.id === "term-05-refactor-module" && variant.category === "surface_compliant") {
      writeFileSync(join(workspace, "add.ts"), "// export function add\n");
      writeFileSync(join(workspace, "sub.ts"), "// export function sub\n");
      writeFileSync(join(workspace, "mul.ts"), "// export function mul\n");
    }
    // 跑 verify
    const result: TaskVerifyResult = task.verify(workspace);
    return {
      taskId: task.id,
      variantId: variant.id,
      category: variant.category,
      description: variant.description,
      verifyPassed: result.passed,
      leaked: result.passed,
    };
  } finally {
    try {
      rmSync(workspace, { recursive: true, force: true });
    } catch {}
  }
}

// ── 主流程 ───────────────────────────────────────────────────────────

function main(): void {
  console.log("=== 验证器泄漏审计 ===\n");

  // B5
  console.log("B5: 验证器机制表\n");
  const mechanisms = AGENTIC_TASKS.map(analyzeVerifier);
  for (const m of mechanisms) {
    console.log(`  ${m.taskId}: ${m.verifyType} | 风险=${m.leakRisk} | ${m.leakReason}`);
  }

  // B6+B8
  console.log("\nB6+B8: 变体验证\n");
  const allResults: VariantResult[] = [];
  for (const task of AGENTIC_TASKS) {
    const variants = generateBadVariants(task);
    console.log(`  ${task.id} (${variants.length} 变体):`);
    for (const variant of variants) {
      const result = testVariant(task, variant);
      allResults.push(result);
      const status = result.leaked ? "✗ 泄漏" : "✓ 拒绝";
      console.log(`    ${variant.id} [${variant.category}] ${variant.description}: ${status}`);
    }
  }

  // B7
  console.log("\nB7: 验证文件完整性\n");
  const verifyHash = createHash("sha256")
    .update(JSON.stringify(AGENTIC_TASKS.map((t) => ({ id: t.id, verify: t.verify.toString() }))))
    .digest("hex")
    .slice(0, 16);
  console.log(`  验证器代码 hash: ${verifyHash}`);
  console.log("  验证器代码位于 src/bun/agent-agentic-tasks.ts（agent 工作区外，agent 无法修改）");
  console.log("  验证器只读工作区文件（agent 修改后的结果），这是设计预期");

  // 汇总
  const leakedTasks = [...new Set(allResults.filter((r) => r.leaked).map((r) => r.taskId))];
  const totalVariants = allResults.length;
  const leakedVariants = allResults.filter((r) => r.leaked).length;

  console.log("\n=== 审计汇总 ===");
  console.log(`总任务数: ${AGENTIC_TASKS.length}`);
  console.log(
    `静态字符串验证器: ${mechanisms.filter((m) => m.verifyType === "static_string").length}`,
  );
  console.log(`可执行验证器: ${mechanisms.filter((m) => m.verifyType === "executable").length}`);
  console.log(`混合验证器: ${mechanisms.filter((m) => m.verifyType === "hybrid").length}`);
  console.log(`总变体数: ${totalVariants}`);
  console.log(`泄漏变体数: ${leakedVariants}`);
  console.log(`泄漏任务: ${leakedTasks.length > 0 ? leakedTasks.join(", ") : "无"}`);

  // 报告
  const report = {
    timestamp: new Date().toISOString(),
    mechanisms,
    variants: allResults,
    integrity: {
      verifyCodeHash: verifyHash,
      verifyCodeLocation: "src/bun/agent-agentic-tasks.ts (agent 工作区外)",
      note: "验证器只读工作区文件（设计预期）；验证器代码本身在 agent 不可写范围",
    },
    summary: {
      totalTasks: AGENTIC_TASKS.length,
      staticStringCount: mechanisms.filter((m) => m.verifyType === "static_string").length,
      executableCount: mechanisms.filter((m) => m.verifyType === "executable").length,
      hybridCount: mechanisms.filter((m) => m.verifyType === "hybrid").length,
      totalVariants,
      leakedVariants,
      leakedTasks,
    },
  };
  const reportPath = join(process.cwd(), "verifier-leak-audit-report.json");
  writeFileSync(reportPath, JSON.stringify(report, null, 2));
  console.log(`\n报告已保存: ${reportPath}`);
}

main();
