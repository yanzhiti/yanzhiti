/**
 * RSI 引擎通用工具：JSON 提取、源码度量、进程执行、ID/时间。
 * 全部 no_raise：解析失败返回 undefined，进程失败返回 union。
 */
import { homedir, platform } from "node:os";
import { delimiter, join } from "node:path";
import { spawn } from "../proc";

export function nowIso(): string {
  return new Date().toISOString();
}

export function uid(prefix = ""): string {
  const rand = Math.random().toString(36).slice(2, 10);
  return `${prefix}${Date.now().toString(36)}-${rand}`;
}

export function sleep(ms: number): Promise<void> {
  return new Promise((done) => setTimeout(done, Math.max(0, ms)));
}

/** 从可能含 markdown围栏/前后解释的文本里提取第一个完整 JSON 值。 */
export function extractJson(text: string): unknown {
  if (!text) return undefined;
  const fence = text.match(/```(?:json)?\s*([\s\S]*?)```/i);
  const candidates: string[] = [];
  if (fence?.[1]) candidates.push(fence[1].trim());
  candidates.push(text.trim());

  for (const candidate of candidates) {
    for (let start = 0; start < candidate.length; start += 1) {
      const ch = candidate[start];
      if (ch !== "{" && ch !== "[") continue;
      const end = findJsonEnd(candidate, start);
      if (end < 0) continue;
      const slice = candidate.slice(start, end + 1);
      try {
        return JSON.parse(slice);
      } catch {
        // 继续找下一个起点
      }
    }
  }
  return undefined;
}

function findJsonEnd(text: string, start: number): number {
  const open = text[start];
  const close = open === "{" ? "}" : "]";
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let i = start; i < text.length; i += 1) {
    const ch = text[i];
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === '"') {
        inString = false;
      }
      continue;
    }
    if (ch === '"') {
      inString = true;
    } else if (ch === open) {
      depth += 1;
    } else if (ch === close) {
      depth -= 1;
      if (depth === 0) return i;
    }
  }
  return -1;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 有效行：非空、非纯注释。 */
export function effectiveLines(code: string): number {
  return code
    .split(/\r?\n/)
    .filter((line) => {
      const t = line.trim();
      return t.length > 0 && !t.startsWith("//") && !t.startsWith("/*") && !t.startsWith("*");
    }).length;
}

/** 统计两段代码的 unified-diff 变更行数（与 07 `_count_diff_lines` 同口径）。 */
export function countChangedLines(oldCode: string, newCode: string): number {
  const a = (oldCode ?? "").split(/\r?\n/);
  const b = (newCode ?? "").split(/\r?\n/);
  // 先剥公共前后缀，再按行 LCS 近似：行数不大，O(n*m) DP 足够。
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
  let endA = a.length - 1;
  let endB = b.length - 1;
  while (endA >= start && endB >= start && a[endA] === b[endB]) {
    endA -= 1;
    endB -= 1;
  }
  const midA = a.slice(start, endA + 1);
  const midB = b.slice(start, endB + 1);
  if (midA.length === 0 && midB.length === 0) return 0;
  if (midA.length === 0 || midB.length === 0) return midA.length + midB.length;
  // 大文件保护：O(n*m) DP 超过 400 万格时退化为保守估计（不计微小对齐）
  if (midA.length * midB.length > 4_000_000) return Math.max(midA.length, midB.length);
  // LCS 长度 → 变更行数 = 两边长度之和 - 2*LCS
  const dp: number[][] = Array.from({ length: midA.length + 1 }, () =>
    new Array<number>(midB.length + 1).fill(0),
  );
  for (let i = midA.length - 1; i >= 0; i -= 1) {
    for (let j = midB.length - 1; j >= 0; j -= 1) {
      const row = dp[i] as number[];
      row[j] = midA[i] === midB[j]
        ? (dp[i + 1]?.[j + 1] ?? 0) + 1
        : Math.max(dp[i + 1]?.[j] ?? 0, row[j + 1] ?? 0);
    }
  }
  const lcs = dp[0]?.[0] ?? 0;
  return midA.length + midB.length - 2 * lcs;
}

/** 顶层导出符号名（含函数/类/常量/type/interface/enum）。 */
export function topLevelExports(code: string): Set<string> {
  const names = new Set<string>();
  const re =
    /^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let|var|type|interface|enum|abstract\s+class)\s+([A-Za-z_$][\w$]*)/gm;
  for (const match of code.matchAll(re)) {
    const name = match[1];
    if (name) names.add(name);
  }
  for (const match of code.matchAll(/^\s*export\s*\{([^}]+)\}/gm)) {
    for (const piece of (match[1] ?? "").split(",")) {
      const name = piece.trim().split(/\s+as\s+/).pop()?.trim();
      if (name && /^[A-Za-z_$][\w$]*$/.test(name)) names.add(name);
    }
  }
  return names;
}

/** import 进来的局部符号名（named/default/namespace）。 */
export function importedSymbols(code: string): Set<string> {
  const names = new Set<string>();
  for (const match of code.matchAll(/import\s*\{([^}]+)\}\s*from/g)) {
    for (const piece of (match[1] ?? "").split(",")) {
      const name = piece.replace(/\btype\s+/, "").trim().split(/\s+as\s+/).pop()?.trim();
      if (name && /^[A-Za-z_$][\w$]*$/.test(name)) names.add(name);
    }
  }
  for (const match of code.matchAll(/^\s*import\s+([A-Za-z_$][\w$]*)\s+from/gm)) {
    if (match[1]) names.add(match[1]);
  }
  for (const match of code.matchAll(/^\s*import\s+\*\s+as\s+([A-Za-z_$][\w$]*)/gm)) {
    if (match[1]) names.add(match[1]);
  }
  return names;
}

/**
 * 圈复杂度（用于「改动不得增加复杂度」的相对判定）。
 *
 * 修掉一个真实进化瓶颈：旧版把箭头函数 `=>` 也算分支，导致模型把 switch
 * 重构成查表（引入 6 个箭头）后复杂度 50→57，被 G7 误杀 —— 20 次拒绝里
 * 19 次都是这个假阳性。箭头函数不是判定点，不应计数。
 * 同时去掉 `switch` 与 `case` 的重复计数（一个 switch 只算一个判定点）。
 */
export function cyclomaticComplexity(code: string): number {
  const matches = code.match(/\b(if|else\s+if|for|while|case|catch|&&|\|\||\?\?)\b/g);
  return 1 + (matches?.length ?? 0);
}

export interface DiffStats {
  added: number;
  removed: number;
  changed: number;
}

/** 基于 old_text/new_text 的近似 diff 行数。 */
export function diffStats(oldText: string, newText: string): DiffStats {
  const a = oldText.split(/\r?\n/);
  const b = newText.split(/\r?\n/);
  const added = Math.max(0, b.length - a.length);
  const removed = Math.max(0, a.length - b.length);
  return { added, removed, changed: added + removed };
}

export function truncate(text: string, max = 240): string {
  if (text.length <= max) return text;
  return `${text.slice(0, max)}…(${text.length - max} chars)`;
}

/**
 * 源码里「已定义 / 已引入」的符号集合（G9b 悬空符号门的基础）。
 *
 * 借鉴 D:\YANZHITI07 的 `_prefilter_nonexistent_targets` 教训：弱模型爱凭空
 * 引用不存在的类型/函数（`Candidate` / `computeKeepRate` 等）。本函数从
 * **落地后的源码**抽取所有可解析到的名字——声明、导入、类成员——供门判断
 * newText 里的新引用是否悬空。纯正则、no_raise，宁可多收一个名字也不误杀。
 */
export function definedSymbols(code: string): Set<string> {
  const names = new Set<string>();
  // 声明：function/const/let/var/class/type/interface/enum（含 export / async）
  for (const m of code.matchAll(
    /\b(?:export\s+)?(?:declare\s+)?(?:async\s+)?(?:function\*?|const|let|var|class|type|interface|enum)\s+([A-Za-z_$][\w$]*)/g,
  )) {
    if (m[1]) names.add(m[1]);
  }
  // import：具名（含 type 修饰、as 别名）/ 默认 / 命名空间
  for (const m of code.matchAll(/import\s+(?:type\s+)?\{([^}]*)\}\s*from/g)) {
    for (const piece of (m[1] ?? "").split(",")) {
      const name = piece.trim().replace(/^type\s+/, "").split(/\s+as\s+/).pop()?.trim();
      if (name && /^[A-Za-z_$][\w$]*$/.test(name)) names.add(name);
    }
  }
  for (const m of code.matchAll(/^\s*import\s+(?:type\s+)?([A-Za-z_$][\w$]*)\s+from/gm)) {
    if (m[1]) names.add(m[1]);
  }
  for (const m of code.matchAll(/^\s*import\s+\*\s+as\s+([A-Za-z_$][\w$]*)/gm)) {
    if (m[1]) names.add(m[1]);
  }
  // 类方法：必须带可见性/static/async/get/set 等修饰，避免把裸调用 foo( 当成方法定义
  for (const m of code.matchAll(
    /\b(?:private|public|protected|static|readonly|async|get|set)\s+(?:async\s+)?([A-Za-z_$][\w$]*)\s*\(/g,
  )) {
    if (m[1]) names.add(m[1]);
  }
  // 对象字面量属性 name: value（前面是 { 或 , 或行首，收敛误匹配）
  for (const m of code.matchAll(/(?:[{,]|^\s*)([A-Za-z_$][\w$]*)\s*:/gm)) {
    if (m[1]) names.add(m[1]);
  }
  // 函数参数（含可选 / 类型注解），避免把局部形参当悬空
  for (const m of code.matchAll(/\(([^)]*)\)\s*(?::|=>|\{)/g)) {
    for (const param of (m[1] ?? "").split(",")) {
      const name = param.trim().replace(/^\.\.\./, "").split(/[:?=]/)[0]?.trim();
      if (name && /^[A-Za-z_$][\w$]*$/.test(name)) names.add(name);
    }
  }
  return names;
}

/** JS/TS 内置与测试全局，绝不算悬空——防止门误杀合法代码。 */
const BUILTIN_SYMBOLS = new Set<string>([
  // 全局构造器 / 对象
  "Object", "Function", "Boolean", "Symbol", "Error", "EvalError", "RangeError", "ReferenceError",
  "SyntaxError", "TypeError", "URIError", "Number", "BigInt", "Math", "Date", "String", "RegExp",
  "Array", "Int8Array", "Uint8Array", "Uint8ClampedArray", "Int16Array", "Uint16Array", "Int32Array",
  "Uint32Array", "Float32Array", "Float64Array", "BigInt64Array", "BigUint64Array", "Map", "Set",
  "WeakMap", "WeakSet", "ArrayBuffer", "SharedArrayBuffer", "DataView", "Promise", "Generator",
  "Reflect", "Proxy", "Intl", "JSON", "Atomics", "WebAssembly", "NaN", "Infinity", "undefined",
  "null", "globalThis", "console", "process", "require", "module", "exports", "Buffer", "URL",
  "URLSearchParams", "TextEncoder", "TextDecoder", "AbortController", "AbortSignal", "fetch", "setTimeout",
  "setInterval", "clearTimeout", "clearInterval", "queueMicrotask", "structuredClone",
  // TS 工具类型 / 关键字
  "Record", "Partial", "Required", "Readonly", "Pick", "Omit", "Exclude", "Extract", "NonNullable",
  "Parameters", "ConstructorParameters", "ReturnType", "InstanceType", "ThisParameterType",
  "OmitThisParameter", "ThisType", "Uppercase", "Lowercase", "Capitalize", "Uncapitalize",
  "Awaited", "PromiseLike", "ArrayLike", "Iterable", "Iterator", "AsyncIterable", "Keyof",
  // bun:test 全局
  "describe", "test", "it", "expect", "beforeEach", "afterEach", "beforeAll", "afterAll",
  // 控制流 / 表达式关键字（会以 name( 形态出现在裸调用正则里）
  "if", "for", "while", "switch", "catch", "return", "throw", "typeof", "instanceof", "await",
  "yield", "delete", "void", "in", "of", "new", "do", "else", "function", "class", "super", "this",
  // 全局函数
  "parseInt", "parseFloat", "isNaN", "isFinite", "encodeURI", "encodeURIComponent", "decodeURI",
  "decodeURIComponent", "escape", "unescape", "eval", "alert", "print",
  // 类型原语
  "string", "number", "boolean", "bigint", "symbol", "void", "never", "unknown", "any", "object",
]);

function withoutComments(code: string): string {
  return code
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .split(/\r?\n/)
    .map((line) => line.replace(/\/\/.*$/, ""))
    .join("\n");
}

/**
 * 剥掉注释 + 字符串字面量 + 转义序列，用于悬空符号分析。
 * - 字符串：`severity: "HIGH"` / `'PRIORITY: HIGH'` 会被大写类型正则误判；
 * - 转义序列：正则字面量 `CRITICAL_RE = /\b(TODO|FIXME)\b/` 里的 `\b`
 *   会被裸符号提取当成 `b`（实测误杀了纯注释提案两次）。
 * 分析是启发式的（宁可漏判不可误杀），剥掉这些只会让门更宽松，不会误杀合法补丁。
 */
function withoutCommentsAndStrings(code: string): string {
  return withoutComments(code)
    .replace(/"(?:\\.|[^"\\])*"/g, '""')
    .replace(/'(?:\\.|[^'\\])*'/g, "''")
    .replace(/`(?:\\.|[^`\\])*`/g, "``")
    .replace(/\\[\s\S]/g, ""); // 转义序列（\b \d \. \( 等）整体去掉
}

/**
 * 在 newText 里找出「既没定义/导入、又不是内置」的裸函数调用与大写类型引用。
 *
 * 判据（对齐审核脚本 rsi-patch-final.py，已加宽白名单压误报）：
 *   - 裸调用 `(?<![.\w$])name\(` —— 排除 `obj.method()` 这种成员调用；
 *   - 类型引用 `:Type` / `<Type>` / `as Type` / `new Type(` —— 只认大写开头；
 * 两者都减去 definedSymbols(landed) 与 BUILTIN_SYMBOLS。
 * 返回去重后的悬空符号名（可能为空）。
 */
export function danglingSymbolRefs(newText: string, landedSource: string): string[] {
  const defined = definedSymbols(landedSource);
  // 用落地源码的整体定义集合，但分析对象只取 newText 剥掉注释与字符串后的代码；
  // 否则字符串字面量（如 severity: "HIGH"）会被误判为悬空类型。
  const code = withoutCommentsAndStrings(newText);
  const missing = new Set<string>();

  // 裸函数调用：前面不能是 . 或字母/数字/_/$（避免 method() 与关键字）
  for (const m of code.matchAll(/(?<![.\w$])([A-Za-z_$][\w$]*)\s*\(/g)) {
    const name = m[1];
    if (!name) continue;
    if (defined.has(name) || BUILTIN_SYMBOLS.has(name)) continue;
    missing.add(name);
  }
  // 大写类型 / 构造器引用
  for (const re of [
    /:\s*([A-Z][\w$]*)/g,
    /<\s*([A-Z][\w$]*)\s*>/g,
    /\bas\s+([A-Z][\w$]*)/g,
    /\bnew\s+([A-Z][\w$]*)\s*\(/g,
  ]) {
    for (const m of code.matchAll(re)) {
      const name = m[1];
      if (!name) continue;
      if (defined.has(name) || BUILTIN_SYMBOLS.has(name)) continue;
      missing.add(name);
    }
  }
  return [...missing].sort();
}

export interface CommandResult {
  ok: boolean;
  code: number;
  output: string;
}

/** 解析 bun 可执行文件绝对路径（项目脚本都依赖 bun）。 */
export function resolveBun(): string {
  const fromEnv = process.env.BUN_PATH;
  if (fromEnv) return fromEnv;
  const bunLike = Bun as unknown as { which?: (name: string) => string | null };
  const which = bunLike.which?.("bun");
  if (which) return which;
  const candidate = join(homedir(), ".bun", "bin", platform() === "win32" ? "bun.exe" : "bun");
  return candidate;
}

/** 执行验证命令（spawn，超时杀进程），捕获合并输出。 */
export async function runCommand(
  argv: string[],
  cwd: string,
  timeoutMs: number,
): Promise<CommandResult> {
  if (argv.length === 0) return { ok: false, code: -1, output: "empty command" };
  const cmd = argv[0] === "bun" ? [resolveBun(), ...argv.slice(1)] : argv;
  const childEnv = { ...(process.env as Record<string, string>) };
  // 项目所有 .exe shim 都靠 bun 在 PATH 上；安装后新开的终端才有，
  // 这里显式补上，保证 typecheck/test/lint 的子 shim 能找到 bun。
  const bunDir = join(homedir(), ".bun", "bin");
  childEnv.PATH = `${bunDir}${delimiter}${childEnv.PATH ?? ""}`;
  let proc: ReturnType<typeof spawn>;
  try {
    proc = spawn(cmd, {
      cwd,
      stdout: "pipe",
      stderr: "pipe",
      env: childEnv,
    });
  } catch (error) {
    return { ok: false, code: -1, output: `spawn failed: ${String(error)}` };
  }

  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<"timeout">((done) => {
    timer = setTimeout(() => done("timeout"), timeoutMs);
  });
  const collect = async (): Promise<string> => {
    const [out, err] = await Promise.all([
      new Response(proc.stdout as unknown as string).text(),
      new Response(proc.stderr as unknown as string).text(),
    ]);
    return `${out}\n${err}`.trim();
  };
  const finished = (async (): Promise<CommandResult> => {
    const code = await proc.exited;
    const output = await collect();
    return { ok: code === 0, code, output };
  })();

  const result = await Promise.race([finished, timeout]);
  if (timer) clearTimeout(timer);
  if (result === "timeout") {
    try {
      proc.kill();
    } catch {
      // no_raise
    }
    return { ok: false, code: -1, output: `command timed out after ${timeoutMs}ms` };
  }
  return result;
}

/** 提取命令失败摘要（file:line、error/FAIL 行），给反思阶段使用。 */
/**
 * 提取失败的**稳定指纹**。
 *
 * 修掉一个真实缺陷：旧版把含行号的原文当指纹，改了源码后行号漂移，
 * 223 条基线告警里 87 条因行号变化被判「新失败」，导致所有改动都被回滚。
 * 指纹必须：① 去掉行号/列号；② 只取真正的测试失败标记（FAIL/error/✗），
 * 不把警告、命令退出状态行、脚本名当失败。
 */
export function failureSummary(output: string, limit = 30): string[] {
  const picked = new Set<string>();
  for (const raw of output.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    // 只认真正的失败标记；排除 exit code / 脚本退出状态行
    const isFailure =
      /\bFAIL\b|✗|\(fail\)|\bFAILED\b|\bAssertionError\b|\bTest failed\b/i.test(line) ||
      (/\berror\b/i.test(line) && !/exited with code|\bexit \d|error: script/i.test(line));
    if (!isFailure) continue;
    // 稳定化：去掉 file:line:col 中的行号列号，保留文件路径与错误文本
    const stable = line
      .replace(/([\w./\\-]+\.(?:ts|tsx|js|mjs|json)):\d+(?::\d+)?/g, "$1:LINE")
      .replace(/#[0-9a-f]{6,}/gi, "#HASH")
      .replace(/\s+/g, " ")
      .trim();
    picked.add(truncate(stable, 240));
    if (picked.size >= limit) break;
  }
  return [...picked];
}
