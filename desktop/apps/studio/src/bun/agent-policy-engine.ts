/**
 * 外置策略引擎（对齐文档 P3 第 8 条）。
 *
 * 把 Agent 的策略/规则从硬编码变成外置 JSON 配置，用户不用改代码就能定义策略。
 * 与现有 permissions.ts 的权限引擎并列：策略引擎是额外检查层，在权限引擎之前评估。
 *
 * 策略规则格式（JSON）：
 * {
 *   "id": "no-rm-rf-root",
 *   "description": "禁止递归删除根目录",
 *   "enabled": true,
 *   "condition": { "tool": "bash", "paramPattern": { "command": "rm\\s+-rf?\\s+/" } },
 *   "action": "deny",
 *   "message": "禁止递归删除根目录"
 * }
 *
 * 支持的动作：allow / deny / ask / modify
 * 支持的条件：tool（工具名）、paramPattern（参数名 → 正则）
 *
 * 评估逻辑：按规则顺序评估，第一个匹配的规则决定动作，没有匹配返回 allow。
 * 模式：off（关）/ shadow（只记录）/ enforce（实际执行）。
 */
import { getSetting, updateSettings } from "./db/settings";
import { logEvent } from "./app-log";

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

export type PolicyMode = "off" | "shadow" | "enforce";
export type PolicyAction = "allow" | "deny" | "ask" | "modify";

export interface PolicyCondition {
  /** 工具名（精确匹配，如 "bash"）。 */
  tool?: string;
  /** 参数名 → 正则字符串，所有条件都满足才匹配。 */
  paramPattern?: Record<string, string>;
}

export interface PolicyRule {
  id: string;
  description: string;
  enabled: boolean;
  condition: PolicyCondition;
  action: PolicyAction;
  message?: string;
  /** modify 动作时的新参数（替换原始参数）。 */
  modifyParams?: Record<string, unknown>;
}

export interface PolicyEvaluationInput {
  tool: string;
  params: Record<string, unknown>;
  workspace?: string;
  conversationId?: number;
}

export interface PolicyDecision {
  action: PolicyAction;
  ruleId: string | null;
  message: string | null;
  modifiedParams?: Record<string, unknown>;
  matchedRule: PolicyRule | null;
}

// ---------------------------------------------------------------------------
// 配置
// ---------------------------------------------------------------------------

export function policyMode(): PolicyMode {
  const raw = getSetting("POLICY_ENGINE_MODE");
  return raw === "shadow" || raw === "enforce" ? raw : "off";
}

/** 从设置项加载策略规则。*/
export function loadPolicyRules(): PolicyRule[] {
  const raw = getSetting("POLICY_ENGINE_RULES") || "[]";
  // 热路径缓存：evaluatePolicy 每次 tool call 都调，JSON.parse + filter 不该重做。
  // raw 字符串不变就复用上次的解析结果（设置变了 getSetting 会返回新值，缓存自动失效）。
  if (raw === rulesCacheRaw) return rulesCache;
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      rulesCacheRaw = raw;
      rulesCache = [];
      return [];
    }
    const rules = parsed.filter((r): r is PolicyRule => {
      return (
        r &&
        typeof r.id === "string" &&
        typeof r.action === "string" &&
        VALID_POLICY_ACTIONS.has(r.action as PolicyAction) &&
        r.condition &&
        typeof r.condition === "object"
      );
    });
    rulesCacheRaw = raw;
    rulesCache = rules;
    return rules;
  } catch {
    rulesCacheRaw = raw;
    rulesCache = [];
    return [];
  }
}

let rulesCacheRaw = "";
let rulesCache: PolicyRule[] = [];

const VALID_POLICY_ACTIONS = new Set<PolicyAction>(["allow", "deny", "ask", "modify"]);

/** 净化参数对象：移除 __proto__ / constructor / prototype 等可能原型污染的 key。 */
function sanitizeParams(
  params: Record<string, unknown> | undefined,
): Record<string, unknown> | undefined {
  if (!params || typeof params !== "object") return params;
  const safe: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(params)) {
    if (k === "__proto__" || k === "constructor" || k === "prototype") continue;
    safe[k] = v;
  }
  return safe;
}

/** 预编译正则缓存：同 pattern 复用 RegExp 对象，避免每次 tool call 重新编译。 */
const regexCache = new Map<string, RegExp>();
function getRegex(pattern: string): RegExp | null {
  // 限制 pattern 长度防止 ReDoS：超长正则更可能含灾难性回溯模式
  if (pattern.length > 200) return null;
  let re = regexCache.get(pattern);
  if (re) return re;
  try {
    re = new RegExp(pattern, "i");
  } catch {
    return null;
  }
  // 限制缓存大小防止用户刷一堆无效 pattern 撑爆内存
  if (regexCache.size > 256) regexCache.clear();
  regexCache.set(pattern, re);
  return re;
}

/** 保存策略规则到设置项。 */
export function savePolicyRules(rules: PolicyRule[]): { ok: boolean; error?: string } {
  if (!Array.isArray(rules)) {
    return { ok: false, error: "rules 必须是数组" };
  }
  for (const r of rules) {
    if (!r || typeof r.id !== "string" || !r.id) {
      return { ok: false, error: "每条规则需要非空 string id" };
    }
    if (typeof r.action !== "string" || !VALID_POLICY_ACTIONS.has(r.action as PolicyAction)) {
      return {
        ok: false,
        error: `规则 ${r.id} 的 action 非法：${String(r?.action)}（允许 allow/deny/ask/modify）`,
      };
    }
    if (!r.condition || typeof r.condition !== "object") {
      return { ok: false, error: `规则 ${r.id} 缺少 condition 对象` };
    }
  }
  try {
    updateSettings({ POLICY_ENGINE_RULES: JSON.stringify(rules) });
    return { ok: true };
  } catch (error) {
    const err = error instanceof Error ? error.message : String(error);
    logEvent({ source: "agent", level: "warn", event: "policy_engine.save_failed", message: err });
    return { ok: false, error: err };
  }
}

// ---------------------------------------------------------------------------
// 条件匹配
// ---------------------------------------------------------------------------

/** 检查一个工具调用是否匹配策略规则的条件。 */
export function matchesCondition(
  input: PolicyEvaluationInput,
  condition: PolicyCondition,
): boolean {
  // 工具名匹配
  if (condition.tool && input.tool !== condition.tool) return false;

  // 参数模式匹配
  if (condition.paramPattern) {
    for (const [paramName, pattern] of Object.entries(condition.paramPattern)) {
      const value = input.params[paramName];
      if (value === undefined || value === null) return false;
      const regex = getRegex(pattern);
      if (!regex || !regex.test(String(value).slice(0, 10_000))) return false;
    }
  }

  return true;
}

// ---------------------------------------------------------------------------
// 策略评估
// ---------------------------------------------------------------------------

/**
 * 评估一个工具调用，返回策略决策。
 *
 * 按规则顺序评估，第一个匹配的规则决定动作。没有匹配返回 allow。
 * off 模式直接返回 allow；shadow 模式记录但不改变动作（始终返回 allow）。
 */
export function evaluatePolicy(input: PolicyEvaluationInput): PolicyDecision {
  const mode = policyMode();
  if (mode === "off") {
    return { action: "allow", ruleId: null, message: null, matchedRule: null };
  }

  const rules = loadPolicyRules();
  for (const rule of rules) {
    if (!rule.enabled) continue;
    let matched: boolean;
    try {
      matched = matchesCondition(input, rule.condition);
    } catch {
      // 条件匹配异常（如正则编译失败）：跳过此规则，不阻断工具调用
      continue;
    }
    if (!matched) continue;

    // 匹配到规则
    const decision: PolicyDecision = {
      action: rule.action,
      ruleId: rule.id,
      message: rule.message ?? null,
      matchedRule: rule,
      modifiedParams: rule.action === "modify" ? sanitizeParams(rule.modifyParams) : undefined,
    };

    if (mode === "shadow") {
      // shadow 模式：记录决策但不实际执行（始终返回 allow）
      logEvent({
        level: "info",
        source: "agent",
        event: "policy.shadow",
        message: `策略引擎 shadow：规则 ${rule.id} 匹配，动作 ${rule.action}（不执行）`,
        detail: { ruleId: rule.id, action: rule.action, tool: input.tool },
      });
      return { action: "allow", ruleId: rule.id, message: rule.message ?? null, matchedRule: rule };
    }

    // enforce 模式：实际执行决策
    logEvent({
      level: rule.action === "deny" ? "warn" : "info",
      source: "agent",
      event: "policy.evaluate",
      message: `策略引擎：规则 ${rule.id} 匹配，动作 ${rule.action}`,
      detail: { ruleId: rule.id, action: rule.action, tool: input.tool },
    });
    return decision;
  }

  // 没有匹配的规则
  return { action: "allow", ruleId: null, message: null, matchedRule: null };
}

// ---------------------------------------------------------------------------
// 状态查询
// ---------------------------------------------------------------------------

export interface PolicyEngineState {
  mode: PolicyMode;
  ruleCount: number;
  enabledRuleCount: number;
  rules: PolicyRule[];
}

export function getPolicyEngineState(): PolicyEngineState {
  try {
    const rules = loadPolicyRules();
    return {
      mode: policyMode(),
      ruleCount: rules.length,
      enabledRuleCount: rules.filter((r) => r.enabled).length,
      rules,
    };
  } catch {
    return { mode: "off", ruleCount: 0, enabledRuleCount: 0, rules: [] };
  }
}

// ---------------------------------------------------------------------------
// 内置策略规则模板（供用户参考）
// ---------------------------------------------------------------------------

export const BUILTIN_POLICY_TEMPLATES: PolicyRule[] = [
  {
    id: "no-rm-rf-root",
    description: "禁止递归删除根目录",
    enabled: true,
    condition: { tool: "bash", paramPattern: { command: "rm\\s+-rf?\\s+(/|\\\\)(\\s|$)" } },
    action: "deny",
    message: "禁止递归删除根目录",
  },
  {
    id: "no-force-push-main",
    description: "禁止 force push 到 main/master",
    enabled: true,
    condition: {
      tool: "bash",
      paramPattern: {
        command:
          "git\\s+push.*(--force|-f).*\\s+(main|master)|(git\\s+push.*\\s+(main|master).*(--force|-f))",
      },
    },
    action: "deny",
    message: "禁止 force push 到 main/master 分支",
  },
  {
    id: "no-write-to-system32",
    description: "禁止写入系统目录",
    enabled: true,
    condition: { tool: "write_file", paramPattern: { path: "(system32|/etc/|/boot/)" } },
    action: "deny",
    message: "禁止写入系统目录",
  },
  {
    id: "ask-before-delete",
    description: "删除文件前需要确认",
    enabled: false,
    condition: { tool: "delete_file" },
    action: "ask",
    message: "删除文件需要确认",
  },
];
