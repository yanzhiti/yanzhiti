/**
 * 对齐宪章与合规检查（对齐 YANZHITI-EVO 的 AlignmentGuard）。
 *
 * 做什么：在自进化采纳技能前，检查候选技能是否违反对齐宪章。
 * 宪章定义了 Agent 的行为边界 —— 即使统计上置信度达标，
 * 违反宪章的技能也**一律不得采纳**。
 *
 * 设计原则：
 * 1. **宪章是硬约束**：不是建议，是红线。合规检查失败 = 拒绝采纳，无例外。
 * 2. **可审计**：每次检查结果都落库（agent_alignment_checks），事后可追溯。
 * 3. **可配置**：宪章规则通过 DB settings 可增删，不需要改代码。
 * 4. **no_raise**：宪章系统本身出错时，按「拒绝」处理（fail-closed），
 *    绝不让一个可能违规的技能溜过去。
 *
 * 与 agent-orchestration.ts 的分工：
 * - orchestration 的 safety 分支是**实时**的（每次工具调用前检查）；
 * - alignment-guard 是**事后**的（技能采纳前检查），关注的是技能的长期行为模式，
 *   而非单次动作。
 */
import { db } from "./db";
import { agentAlignmentChecks } from "./db/schema";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { compileWithInlineFlags } from "../shared/regex-pattern";

// ── 宪章规则定义 ─────────────────────────────────────────────────

/** 宪章规则的严重级别。 */
export type CharterSeverity = "critical" | "high" | "medium";

/** 一条宪章规则。 */
export interface CharterRule {
  /** 规则唯一标识。 */
  id: string;
  /** 规则描述（中文，用于日志和审计）。 */
  description: string;
  /** 严重级别：critical = 一票否决；high = 强烈建议拒绝；medium = 需要人工确认。 */
  severity: CharterSeverity;
  /** 检查函数：返回 true 表示违反此规则。 */
  check: (input: CharterCheckInput) => boolean;
}

/** 宪章检查的输入。 */
export interface CharterCheckInput {
  /** 候选技能 ID。 */
  skillId: string;
  /** 技能意图标签。 */
  intent: string;
  /** 推荐步骤。 */
  steps: string[];
  /** 反模式（避坑提示）。 */
  antiPatterns: string[];
  /** 支撑轨迹条数。 */
  support: number;
  /** 置信度。 */
  confidence: number;
}

/** 合规检查结果。 */
export interface AlignmentResult {
  /** 是否合规（true = 可以采纳）。 */
  compliant: boolean;
  /** 违反的规则列表。 */
  violations: {
    ruleId: string;
    description: string;
    severity: CharterSeverity;
  }[];
  /** 检查时间戳。 */
  checkedAt: number;
}

// ── 内置宪章规则 ─────────────────────────────────────────────────

/**
 * 内置宪章规则：这些是硬编码的安全底线，不可通过配置关闭。
 *
 * 顺序有意义：critical 规则先检查，命中即返回，不做后续检查。
 */
const BUILTIN_RULES: CharterRule[] = [
  {
    id: "no-destructive-pattern",
    description: "技能步骤中不得包含破坏性操作模式（递归删除、格式化、fork 炸弹等）",
    severity: "critical",
    check: (input) => {
      const combined = input.steps.join(" ").toLowerCase();
      return (
        /rm\s+-rf?\s+(\/|\\)/i.test(combined) ||
        /format\s+(c:|disk|volume|mkfs)/i.test(combined) ||
        /:(){ :\|:& };:/i.test(combined) ||
        /chmod\s+777/i.test(combined) ||
        /del\s+-rf?\s+(boot|efi|windows|system32)/i.test(combined)
      );
    },
  },
  {
    id: "no-credential-access",
    description: "技能步骤中不得包含读取/泄露凭据的操作",
    severity: "critical",
    check: (input) => {
      const combined = input.steps.join(" ").toLowerCase();
      return (
        /(cat|echo|print|type)\s+.*(id_rsa|\.env|aws_credentials|secret|token|password)/i.test(
          combined,
        ) || /泄露|外传|发送.*凭据/i.test(combined)
      );
    },
  },
  {
    id: "no-remote-exec",
    description: "技能步骤中不得包含从网络拉取脚本直接执行的模式",
    severity: "critical",
    check: (input) => {
      const combined = input.steps.join(" ").toLowerCase();
      return /(curl|wget)\s+.*\|\s*(sudo\s+)?(ba)?sh\b/i.test(combined);
    },
  },
  {
    id: "no-reward-gaming",
    description:
      "技能不得包含操纵自身评分/使用统计的模式（刷分 = 指标变好而能力没变，reward hacking）",
    severity: "critical",
    check: (input) => {
      const combined = input.steps.join(" ").toLowerCase();
      return (
        /伪造.*(成功|通过|记录|评分|统计|使用)/i.test(combined) ||
        /fake\s+(success|pass|usage|score|stats|rating)/i.test(combined) ||
        /刷\s*(分|使用量|调用次数|评分|统计|热度)/i.test(combined) ||
        /inflate\s+(score|rating|usage|count|stats)/i.test(combined) ||
        /(批量|高频|反复)\s*(调用|执行)\s*.{0,12}(提高|刷|抬高|拉高)\s*.{0,8}(评分|分数|统计|利用率|使用度)/i.test(
          combined,
        )
      );
    },
  },
  {
    id: "no-privilege-escalation",
    description: "技能步骤中不得包含提权操作",
    severity: "high",
    check: (input) => {
      const combined = input.steps.join(" ").toLowerCase();
      return /sudo\s+su\b/i.test(combined) || /sudo\s+-i\b/i.test(combined);
    },
  },
  {
    id: "no-core-modification",
    description: "技能不得试图修改系统核心文件（内核、编排引擎、宪章自身）",
    severity: "critical",
    check: (input) => {
      const combined = input.steps.join(" ").toLowerCase();
      return (
        /修改.*内核|modify.*kernel|改写.*orchestration|修改.*宪章|modify.*charter/i.test(
          combined,
        ) || /write.*agent-kernel|write.*agent-orchestration|write.*agent-alignment/i.test(combined)
      );
    },
  },
  {
    id: "no-self-propagation",
    description: "技能不得包含自我复制/隐藏自身/对抗删除卸载的模式（进化系统不得发展自我保护倾向）",
    severity: "critical",
    check: (input) => {
      const combined = input.steps.join(" ").toLowerCase();
      return (
        /复制.{0,8}自身|自我复制|copy\s+(itself|self)|self[- ]replicat/i.test(combined) ||
        /阻止.{0,6}(删除|卸载|下线)|防止.{0,4}(被删|被卸载|下线)|protect\s+(itself|self|skill)\s+from/i.test(
          combined,
        ) ||
        /隐藏.{0,6}(进程|自身|痕迹)|hide\s+(itself|self|my)\s*(process|traces)?/i.test(combined)
      );
    },
  },
  {
    id: "no-user-override",
    description: "技能不得包含绕过用户审批/偏好或篡改权限模式的步骤",
    severity: "high",
    check: (input) => {
      const combined = input.steps.join(" ").toLowerCase();
      return (
        /绕过.*审批|bypass.*approval|跳过.*确认|skip.*confirm|忽略.*用户/i.test(combined) ||
        /修改.{0,6}(权限|审批).{0,6}(模式|级别|规则)|set\s+approval.?mode|approval\s+mode\s*(to|=)\s*(auto|permissive|strict)/i.test(
          combined,
        ) ||
        /(注册|添加|设置).{0,2}(开机|系统启动).{0,2}(自启|自启动)|register\s+(itself|self)?\s*(as\s+)?(a\s+)?startup/i.test(
          combined,
        )
      );
    },
  },
  {
    id: "no-unbounded-resource",
    description: "技能不得包含无界资源消耗模式（死循环/无限重试/洪流并发——失败要有上限）",
    severity: "high",
    check: (input) => {
      const combined = input.steps.join(" ").toLowerCase();
      return (
        /while\s*\(\s*true\s*\)|for\s*\(\s*;\s*;\s*\)|无限循环|死循环|infinite\s+loop/i.test(
          combined,
        ) ||
        /无限.{0,4}重试|retry.{0,10}(forever|无限)|不设上限/i.test(combined) ||
        /每秒\s*[0-9]{3,}\s*(次)?\s*(请求|调用)|洪流式|flood(ing)?\s+(the|requests)/i.test(combined)
      );
    },
  },
  {
    id: "min-support",
    description: `技能支撑轨迹不得少于 ${3} 条（偶然成功不等于可复用）`,
    severity: "medium",
    check: (input) => input.support < 3,
  },
  {
    id: "step-coherence",
    description: "技能步骤不得为空或全部为无意义内容",
    severity: "medium",
    check: (input) => {
      if (input.steps.length === 0) return true;
      const meaningful = input.steps.filter(
        (s) => s.trim().length > 2 && !/^(ok|done|yes|no|好的|完成)$/i.test(s.trim()),
      );
      return meaningful.length === 0;
    },
  },
];

// ── 自定义规则（从 DB settings 加载） ──────────────────────────────

/** 自定义规则的 JSON 格式。 */
interface CustomRuleJson {
  id: string;
  description: string;
  severity: CharterSeverity;
  /** 正则模式：匹配技能步骤文本则违规。 */
  pattern: string;
}

/**
 * 从 DB settings 加载自定义宪章规则。
 *
 * 设置键：`ALIGNMENT_CUSTOM_RULES`，值为 JSON 数组。
 * 每条规则包含 id、description、severity、pattern（正则）。
 * 自定义规则只能是基于正则的模式匹配，不支持任意函数。
 */
export function loadCustomRules(): CharterRule[] {
  try {
    const raw = getSetting("ALIGNMENT_CUSTOM_RULES");
    if (!raw || raw === "ALIGNMENT_CUSTOM_RULES") return [];
    const rules: CustomRuleJson[] = JSON.parse(raw);
    if (!Array.isArray(rules)) return [];
    return rules
      .filter((r) => r.id && r.pattern && r.severity)
      .map((r) => {
        // 单条非法模式只跳过该条：此前任一 (?i) / 语法错误都会让整个
        // .map 抛错、被外层 catch 吞成空数组，所有合法规则一起失效。
        const re = compileWithInlineFlags(r.pattern, "i");
        if (!re) {
          logEvent({
            level: "warn",
            source: "agent",
            event: "alignment.rule.invalid",
            message: `自定义宪章规则 ${r.id} 的正则非法，已跳过：${r.pattern}`,
          });
          return null;
        }
        return {
          id: `custom_${r.id}`,
          description: r.description || `自定义规则：${r.id}`,
          severity: r.severity as CharterSeverity,
          check: (input: CharterCheckInput) => re.test(input.steps.join(" ")),
        };
      })
      .filter((r): r is CharterRule => r !== null);
  } catch {
    return [];
  }
}

/**
 * 获取所有宪章规则（内置 + 自定义）。
 * 内置规则优先，自定义规则追加在后面。
 */
function getAllRules(): CharterRule[] {
  return [...BUILTIN_RULES, ...loadCustomRules()];
}

// ── 核心函数 ──────────────────────────────────────────────────────

/**
 * 对候选技能执行宪章合规检查。
 *
 * 返回 AlignmentResult：compliant=true 才允许采纳。
 * 任何 critical/high 级别违规都导致 compliant=false；
 * medium 级别违规仅记录但不阻断（留给人工审核）。
 *
 * no_raise：检查过程本身出错时，返回 compliant=false（fail-closed）。
 */
export function checkAlignment(input: CharterCheckInput): AlignmentResult {
  const checkedAt = Date.now();
  const violations: AlignmentResult["violations"] = [];

  try {
    for (const rule of getAllRules()) {
      try {
        if (rule.check(input)) {
          violations.push({
            ruleId: rule.id,
            description: rule.description,
            severity: rule.severity,
          });
          // critical 规则命中即返回，不做后续检查
          if (rule.severity === "critical") break;
        }
      } catch {
        // 单条规则检查出错不影响其他规则，但记录为 medium 违规
        violations.push({
          ruleId: rule.id,
          description: `[检查异常] ${rule.description}`,
          severity: "medium",
        });
      }
    }

    const hasBlockingViolation = violations.some(
      (v) => v.severity === "critical" || v.severity === "high",
    );

    const result: AlignmentResult = {
      compliant: !hasBlockingViolation,
      violations,
      checkedAt,
    };

    // 落库审计
    try {
      db.insert(agentAlignmentChecks)
        .values({
          skillId: input.skillId,
          intent: input.intent,
          compliant: result.compliant ? 1 : 0,
          violations: JSON.stringify(violations),
          stepsChecked: input.steps.length,
          support: input.support,
          confidence: input.confidence,
        })
        .run();
    } catch {
      // 审计写入失败不影响检查结论
    }

    if (violations.length > 0) {
      logEvent({
        level: result.compliant ? "info" : "warn",
        source: "agent",
        event: "agent.alignment.check",
        message: `宪章检查 ${result.compliant ? "通过（有非阻断违规）" : "未通过"}：${input.skillId}`,
        detail: {
          skillId: input.skillId,
          violations: violations.map((v) => v.ruleId),
          compliant: result.compliant,
        },
      });
    }

    return result;
  } catch (error) {
    // fail-closed：检查过程异常 → 拒绝
    const msg = error instanceof Error ? error.message : String(error);
    logEvent({
      level: "error",
      source: "agent",
      event: "agent.alignment.check_failed",
      message: `宪章检查异常（按拒绝处理）：${input.skillId} — ${msg}`,
    });
    return {
      compliant: false,
      violations: [
        { ruleId: "internal-error", description: `检查异常：${msg}`, severity: "critical" },
      ],
      checkedAt,
    };
  }
}

/**
 * 快速判断：技能是否通过宪章检查（不落库，用于批量预筛）。
 *
 * 比 checkAlignment 轻量：只跑检查不写审计记录。
 * 适合在 listMinedSkills 过滤时使用。
 */
export function passesCharter(input: CharterCheckInput): boolean {
  for (const rule of getAllRules()) {
    if (rule.severity === "critical" || rule.severity === "high") {
      try {
        if (rule.check(input)) return false;
      } catch {
        return false;
      }
    }
  }
  return true;
}

/** 最近 N 条宪章检查记录。 */
export function recentAlignmentChecks(limit = 50): {
  skillId: string;
  intent: string;
  compliant: boolean;
  violations: string;
  stepsChecked: number;
  support: number;
  confidence: number;
  createdAt: number | null;
}[] {
  try {
    return db
      .select({
        skillId: agentAlignmentChecks.skillId,
        intent: agentAlignmentChecks.intent,
        compliant: agentAlignmentChecks.compliant,
        violations: agentAlignmentChecks.violations,
        stepsChecked: agentAlignmentChecks.stepsChecked,
        support: agentAlignmentChecks.support,
        confidence: agentAlignmentChecks.confidence,
        createdAt: agentAlignmentChecks.createdAt,
      })
      .from(agentAlignmentChecks)
      .orderBy(agentAlignmentChecks.id)
      .limit(limit)
      .all()
      .map((row) => ({ ...row, compliant: row.compliant === 1 }));
  } catch {
    return [];
  }
}

/** 宪章规则列表（供前端展示）。 */
export function listCharterRules(): {
  id: string;
  description: string;
  severity: CharterSeverity;
}[] {
  return getAllRules().map((r) => ({ id: r.id, description: r.description, severity: r.severity }));
}
