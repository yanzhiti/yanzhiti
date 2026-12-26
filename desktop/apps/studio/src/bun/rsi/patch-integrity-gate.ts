/**
 * 补丁完整性门（PatchIntegrityGate）—— 移植自 YANZHITI07 `patch_integrity_gate.py`。
 *
 * 把「提案声称的能力」与「diff 实际语义」对齐，补齐旧门查不出的
 * 「挂羊头卖狗肉」（掏空、签名破坏、声称未落地、死字段）：
 *
 *   M-HOLLOWING         旧函数基于状态判定 → 新函数退化为常量返回且丢失状态读取
 *   M-SIGNATURE-BREAK   参数/返回形状变窄，且同文件调用点仍按旧形状使用
 *   M-CLAIM-UNFULFILLED 声称的能力词在新增行里找不到对应实现标记
 *   M-DEAD-FIELD        新增 interface 字段无任何消费者（跨沙箱文件统计引用）
 *
 * TS 无公开 AST 依赖，采用结构索引式的括号配对 + 正则启发（宁松勿误杀），
 * 由 M-NO-OP / G7 / G8 / G9b 与真 fitness 兜底。
 */
import { readdirSync } from "node:fs";
import { resolve } from "node:path";
import { rsiConfig } from "./config";
import { readText } from "./store";

export interface PatchIntegrityResult {
  passed: boolean;
  ruleId: string;
  reason: string;
  details?: Record<string, unknown>;
}

export interface FnInfo {
  name: string;
  params: string[];
  body: string;
}

const KEYWORDS = new Set([
  "if", "for", "while", "switch", "catch", "return", "function", "class", "constructor",
  "else", "do", "try", "finally", "typeof", "new", "await", "with",
]);

/** 从 startIndex（指向 `{`）开始找配对 `}` 的下标。 */
function matchBrace(code: string, openIndex: number): number {
  let depth = 0;
  let i = openIndex;
  let quote: string | undefined;
  while (i < code.length) {
    const ch = code[i] ?? "";
    if (quote) {
      if (ch === "\\") i += 1;
      else if (ch === quote) quote = undefined;
      i += 1;
      continue;
    }
    if (ch === '"' || ch === "'" || ch === "`") {
      quote = ch;
      i += 1;
      continue;
    }
    if (ch === "/" && code[i + 1] === "/") {
      while (i < code.length && code[i] !== "\n") i += 1;
      continue;
    }
    if (ch === "/" && code[i + 1] === "*") {
      i += 2;
      while (i < code.length && !(code[i] === "*" && code[i + 1] === "/")) i += 1;
      i += 2;
      continue;
    }
    if (ch === "{") depth += 1;
    else if (ch === "}") {
      depth -= 1;
      if (depth === 0) return i;
    }
    i += 1;
  }
  return -1;
}

function parseParams(raw: string): string[] {
  const out: string[] = [];
  let depth = 0;
  let chunk = "";
  const flush = (): void => {
    const param = chunk.trim();
    chunk = "";
    if (!param) return;
    const name = param
      .replace(/^\.\.\./, "")
      .split(/[:=?]/)[0]
      ?.trim();
    if (name && /^[A-Za-z_$][\w$]*$/.test(name)) out.push(name.startsWith("...") ? `...${name}` : name);
    else if (param.startsWith("...")) out.push("...rest");
  };
  for (const ch of raw) {
    if (ch === "(" || ch === "{" || ch === "<" || ch === "[") depth += 1;
    else if (ch === ")" || ch === "}" || ch === ">" || ch === "]") depth = Math.max(0, depth - 1);
    if (ch === "," && depth === 0) {
      flush();
      continue;
    }
    chunk += ch;
  }
  flush();
  return out;
}

/** 抽取具名函数 / 类方法 / 箭头函数常量的函数体（同名后者覆盖前者）。 */
export function extractFunctions(code: string): Map<string, FnInfo> {
  const out = new Map<string, FnInfo>();
  const patterns: RegExp[] = [
    /(?:^|\n)[ \t]*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\(([^)]*)\)[^{]*\{/g,
    /(?:^|\n)[ \t]+(?:(?:private|public|protected|static|readonly|async|override|get|set)\s+)*([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*(?::\s*[^{;\n]+)?\{/g,
    /(?:^|\n)[ \t]*(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:<[^>]*>)?\s*\(([^)]*)\)\s*(?::[^=]+)?=>\s*\{/g,
  ];
  for (const pattern of patterns) {
    pattern.lastIndex = 0;
    for (const match of code.matchAll(pattern)) {
      const name = match[1] ?? "";
      if (!name || KEYWORDS.has(name)) continue;
      const open = (match.index ?? 0) + match[0].length - 1;
      const close = matchBrace(code, open);
      if (close < 0) continue;
      const body = code.slice(open + 1, close);
      const prev = out.get(name);
      if (!prev || body.length > prev.body.length) {
        out.set(name, { name, params: parseParams(match[2] ?? ""), body });
      }
    }
  }
  return out;
}

function attrsOf(body: string): Set<string> {
  const out = new Set<string>();
  for (const m of body.matchAll(/\b[A-Za-z_$][\w$]*\.([A-Za-z_$][\w$]*)/g)) {
    if (m[1]) out.add(m[1]);
  }
  return out;
}

function returnsOf(body: string): string[] {
  const out: string[] = [];
  for (const m of body.matchAll(/\breturn\b\s*([^;\n}]+)/g)) {
    const expr = (m[1] ?? "").trim();
    if (expr) out.push(expr);
  }
  return out;
}

const isConstantExpr = (expr: string): boolean =>
  /^(?:true|false|null|undefined|0|-?\d+(?:\.\d+)?|"[^"\n]*"|'[^'\n]*'|`[^`$\n]*`)$/.test(expr.trim());

/** 掏空判定：旧有状态判定/非恒量返回，新全部退化为常量且丢了状态读取。 */
export function isHollowed(oldBody: string, newBody: string): boolean {
  const oldReturns = returnsOf(oldBody);
  const newReturns = returnsOf(newBody);
  if (oldReturns.length === 0 || newReturns.length === 0) return false;
  if (!newReturns.every(isConstantExpr)) return false;
  const oldAttrs = attrsOf(oldBody);
  const newAttrs = attrsOf(newBody);
  const lost = [...oldAttrs].filter((a) => !newAttrs.has(a));
  if (oldReturns.some((r) => !isConstantExpr(r)) && lost.length > 0) return true;
  if (oldAttrs.size > 0 && newAttrs.size === 0) return true;
  return false;
}

/** 统计同一文件内对 `name(...)` 的调用参数个数（排除函数定义行）。 */
function callArgCounts(code: string, name: string): number[] {
  const out: number[] = [];
  const re = new RegExp(`(?<![\\w$.])${name.replace(/\$/g, "\\$")}\\s*\\(([^()]*)\\)`, "g");
  for (const m of code.matchAll(re)) {
    const idx = m.index ?? 0;
    const lineStart = code.lastIndexOf("\n", idx) + 1;
    const line = code.slice(lineStart, idx);
    if (/\bfunction\s*$/.test(line) || /\b(?:const|let|var)\s+$/.test(line)) continue;
    // 方法定义形态：`name(params) {` 或 `): Type {`
    const rest = code.slice((m.index ?? 0) + m[0].length);
    if (/^\s*(?::[^={;]+)?\{/.test(rest) && !/^\s*[.,+\-)]/.test(rest)) continue;
    const raw = (m[1] ?? "").trim();
    if (!raw) {
      out.push(0);
      continue;
    }
    // 实参是表达式（字面量 / 调用 / 对象…），不能按形参名解析 → 只数顶层逗号
    let depth = 0;
    let args = 1;
    for (const ch of raw) {
      if (ch === "(" || ch === "[" || ch === "{" || ch === "<") depth += 1;
      else if (ch === ")" || ch === "]" || ch === "}" || ch === ">") depth = Math.max(0, depth - 1);
      else if (ch === "," && depth === 0) args += 1;
    }
    out.push(args);
  }
  return out;
}

/** 声称的能力 → 新增行必须出现的可执行标记（与 07 `_CAPABILITIES` 同表）。 */
const CAPABILITIES: Array<{ name: string; claim: RegExp; marker: RegExp }> = [
  { name: "retry", claim: /retry|retries|backoff|重试|退避/i, marker: /retry|retries|backoff|attempt|重试|退避|maxRetries/i },
  { name: "cache", claim: /cache|缓存/i, marker: /cache|cached|memo|ttl|expire|缓存|命中/i },
  { name: "preflight", claim: /preflight|预检|预检查|校验/i, marker: /preflight|precheck|validate|verify|check|预检|校验|验证/i },
  { name: "fallback", claim: /fallback|回退|降级|兜底/i, marker: /fallback|catch|default|回退|降级|兜底/i },
  { name: "alert", claim: /alert|告警|报警|通知/i, marker: /alert|warning|notify|告警|报警|通知/i },
  { name: "diagnostic", claim: /diagnos|错误定位|诊断|结构化错误/i, marker: /diagnos|lineno|colno|location|error|定位|诊断/i },
  { name: "timeout", claim: /timeout|超时|限流|速率限制/i, marker: /timeout|deadline|rate.?limit|cooldown|超时|限流|冷却/i },
  { name: "auth", claim: /auth|认证|鉴权/i, marker: /auth|credential|token|password|secret|认证|鉴权|凭证/i },
  { name: "observability", claim: /observab|可观测|日志/i, marker: /logger|logging|log_|日志|metric|trace|rsiLog/i },
];

const CONTEXT_CLAUSE =
  /候选要求|评审建议|暂不可|受.{0,20}限制|故本轮|避免重复|而不做|而不是|不强制|暂停|停止|禁止|不要|避免|收集失败|建立回归集|泛化重复进化/;

export function actionableDescription(description: string): string {
  return description
    .split(/[；;。\n]/)
    .filter((c) => !CONTEXT_CLAUSE.test(c))
    .join("；");
}

/** 取 newCode 里新增的行（不在 oldCode 里的行）。 */
function addedLinesOf(oldCode: string, newCode: string): string {
  const oldSet = new Set((oldCode ?? "").split(/\r?\n/));
  return (newCode ?? "")
    .split(/\r?\n/)
    .filter((line) => line.trim() && !oldSet.has(line))
    .join("\n");
}

function claimGaps(description: string, added: string): string[] {
  const actionable = actionableDescription(description);
  const gaps: string[] = [];
  for (const cap of CAPABILITIES) {
    if (cap.claim.test(actionable) && !cap.marker.test(added)) gaps.push(cap.name);
  }
  return gaps;
}

/** 新增 interface 字段的消费者统计（同文件 + 沙箱其它文件）。 */
function sandboxReferenceCount(field: string, newCode: string): number {
  const re = new RegExp(`\\b${field.replace(/\$/g, "\\$")}\\b`, "g");
  let count = (newCode.match(re) ?? []).length;
  try {
    const cfg = rsiConfig();
    for (const root of cfg.sandboxRoots) {
      const dir = resolve(cfg.repoRoot, root);
      let entries: string[] = [];
      try {
        entries = readdirSync(dir);
      } catch {
        continue;
      }
      for (const entry of entries) {
        if (!/\.(?:ts|tsx)$/.test(entry) || /\.test\.tsx?$/.test(entry)) continue;
        const text = readText(resolve(dir, entry));
        if (!text) continue;
        count += (text.match(re) ?? []).length;
      }
    }
  } catch {
    // no_raise：扫描失败则仅按同文件计数
  }
  return count;
}

function interfaceFieldsOf(code: string): Map<string, string[]> {
  const out = new Map<string, string[]>();
  const re = /(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)[^{]*\{([\s\S]*?)\n?\}/g;
  for (const m of code.matchAll(re)) {
    const name = m[1] ?? "";
    const body = m[2] ?? "";
    const fields: string[] = [];
    for (const line of body.split(/\r?\n/)) {
      const fm = /^\s*(?:readonly\s+)?([A-Za-z_$][\w$]*)\??\s*:/.exec(line);
      if (fm?.[1]) fields.push(fm[1]);
    }
    out.set(name, fields);
  }
  return out;
}

/** 新增 interface 字段中没有任何消费者的字段名。 */
export function deadFieldsOf(oldCode: string, newCode: string): string[] {
  const oldIfaces = interfaceFieldsOf(oldCode);
  const newIfaces = interfaceFieldsOf(newCode);
  const dead: string[] = [];
  for (const [iface, fields] of newIfaces) {
    const oldFields = new Set(oldIfaces.get(iface) ?? []);
    for (const field of fields) {
      if (oldFields.has(field)) continue;
      if (field.startsWith("_")) continue;
      if (sandboxReferenceCount(field, newCode) <= 1) dead.push(field);
    }
  }
  return dead;
}

export class PatchIntegrityGate {
  /** 采纳前置门：拒绝空洞化、签名破坏、声称未落地与死字段。 */
  check(input: {
    filePath: string;
    oldCode: string;
    newCode: string;
    description?: string;
  }): PatchIntegrityResult {
    const oldCode = input.oldCode ?? "";
    const newCode = input.newCode ?? "";
    const description = input.description ?? "";

    const oldFns = extractFunctions(oldCode);
    const newFns = extractFunctions(newCode);
    const changed: string[] = [];
    for (const [name, fn] of newFns) {
      const old = oldFns.get(name);
      if (!old) continue;
      if (old.body !== fn.body || old.params.join(",") !== fn.params.join(",")) changed.push(name);
    }

    // 1) 空洞化
    const hollow = changed.filter((name) => {
      const old = oldFns.get(name);
      const cur = newFns.get(name);
      return old && cur ? isHollowed(old.body, cur.body) : false;
    });
    if (hollow.length > 0) {
      return {
        passed: false,
        ruleId: "M-HOLLOWING",
        reason: `函数 ${hollow.slice(0, 3).join(", ")} 被掏空为常量返回，丢失原有状态判定/副作用`,
        details: { functions: hollow },
      };
    }

    // 2) 签名/返回形状变窄 + 同文件调用点未同步
    const broken: string[] = [];
    for (const name of changed) {
      const old = oldFns.get(name);
      const cur = newFns.get(name);
      if (!old || !cur) continue;
      const narrowedParams = old.params.length > 0 && !old.params.every((p) => cur.params.includes(p));
      const oldTuple = returnsOf(old.body).some((r) => r.trim().startsWith("["));
      const newTuple = returnsOf(cur.body).some((r) => r.trim().startsWith("["));
      const tupleNarrowed = oldTuple && !newTuple;
      if (!narrowedParams && !tupleNarrowed) continue;
      if (cur.params.some((p) => p.startsWith("..."))) continue; // rest 参数可接纳任意个实参
      const arities = callArgCounts(newCode, name);
      if (arities.some((n) => n > cur.params.length)) broken.push(name);
    }
    if (broken.length > 0) {
      return {
        passed: false,
        ruleId: "M-SIGNATURE-BREAK",
        reason: `签名变窄但同文件调用点未同步: ${broken.slice(0, 3).join(", ")}`,
        details: { functions: broken },
      };
    }

    // 3) 声称落地
    if (description.trim()) {
      const added = addedLinesOf(oldCode, newCode);
      const gaps = claimGaps(description, added);
      if (gaps.length > 0) {
        return {
          passed: false,
          ruleId: "M-CLAIM-UNFULFILLED",
          reason: `提案声称的能力未在新增代码中落地: ${gaps.join(", ")}`,
          details: { gaps },
        };
      }
    }

    // 4) 新增 interface 字段必须有消费者
    const dead = deadFieldsOf(oldCode, newCode);
    if (dead.length > 0) {
      return {
        passed: false,
        ruleId: "M-DEAD-FIELD",
        reason: `新增字段/变量无任何生产消费者: ${dead.slice(0, 5).join(", ")}`,
        details: { deadFields: dead },
      };
    }

    return { passed: true, ruleId: "", reason: "补丁完整性通过", details: { changed } };
  }
}