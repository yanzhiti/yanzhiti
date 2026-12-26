/**
 * T1: 能力维度分类 + T3: 合成能力世界（对齐 Trinity arXiv:2610.36077）。
 *
 * Trinity 的核心发现：按表面任务域分组反而更差（15 个定制 Harness 输给共享 Harness），
 * 应该按**底层能力需求**建树组织。
 *
 * T1 做什么：
 * 在 `normalizeIntent`（按表面意图聚类）之外新增 `classifyCapability(intent, steps)`，
 * 把技能按底层能力维度分类。能力维度参考 Trinity 的六协议：
 * - 感知与状态跟踪（perception）
 * - 约束检查与反馈修复（constraint_check）
 * - 假设与对手推断（hypothesis_inference）
 * - 目标承诺与价值权衡（goal_tradeoff）
 * - 证据获取（evidence_gathering）
 * - 结果验证（result_verification）
 *
 * T3 做什么：
 * 为每种能力维度建固定合成测试世界（排除目标解法），替代/补充自生成验证。
 * 对齐 CogRSI 的教训：验证任务自生成掩盖错误（86.7% 无效规则）。
 *
 * 设计原则：
 * 1. **稳定性**：`classifyCapability` 对同轨迹须稳定落库（对齐文档风险 5）
 * 2. **双键过渡**：保留原 `normalizeIntent` 作为旧键，`capabilities` 作为新键
 *    （对齐文档风险 3：不能直接 drop 旧列）
 * 3. **合成世界固定**：题库固定、答案已知，不从待验证技能动态生成（C2 去自生成化）
 */
import { logEvent } from "./app-log";

// ── T1: 能力维度分类 ──────────────────────────────────────────────

/** 能力维度（对齐 Trinity 六协议）。 */
export type Capability =
  | "perception" // 感知与状态跟踪
  | "constraint_check" // 约束检查与反馈修复
  | "hypothesis_inference" // 假设与对手推断
  | "goal_tradeoff" // 目标承诺与价值权衡
  | "evidence_gathering" // 证据获取
  | "result_verification"; // 结果验证

/** 所有能力维度列表（顺序有意义的：与 Trinity 论文一致）。 */
export const ALL_CAPABILITIES: Capability[] = [
  "perception",
  "constraint_check",
  "hypothesis_inference",
  "goal_tradeoff",
  "evidence_gathering",
  "result_verification",
];

/** 能力维度标签（中文，用于日志和 UI）。 */
export const CAPABILITY_LABELS: Record<Capability, string> = {
  perception: "感知与状态跟踪",
  constraint_check: "约束检查与反馈修复",
  hypothesis_inference: "假设与对手推断",
  goal_tradeoff: "目标承诺与价值权衡",
  evidence_gathering: "证据获取",
  result_verification: "结果验证",
};

/**
 * 能力维度关键词模式表。
 *
 * 按能力维度匹配关键词，一条技能可能匹配多个维度（Trinity 的能力树是多维的）。
 * 顺序不影响结果：取所有匹配的维度，按匹配优先级排序。
 */
const CAPABILITY_PATTERNS: Array<{ capability: Capability; patterns: RegExp[] }> = [
  {
    capability: "perception",
    patterns: [
      /读取|查看|检查文件|列目录|grep|find|ls|cat|head|tail|stat|查看状态|感知|检测/,
      /\bread\b|read_file|list_dir|glob|grep|view_image|检查.*状态/,
    ],
  },
  {
    capability: "constraint_check",
    patterns: [
      /验证|校验|检查.*约束|类型检查|lint|typecheck|测试|回归|断言|合规|宪章/,
      /\bverify\b|\btest\b|\bassert\b|\bvalidate\b|\blint\b|\bcheck\b|typecheck/,
    ],
  },
  {
    capability: "hypothesis_inference",
    patterns: [
      /分析|诊断|推断|猜测|假设|为什么|报错|debug|排查|定位|原因/,
      /\banalyze\b|\bdiagnose\b|\binfer\b|\bhypothes/i, // 注意 hypothesis 末尾 is
      /\bdebug\b|\bwhy\b|\binvestigate\b/,
    ],
  },
  {
    capability: "goal_tradeoff",
    patterns: [
      /权衡|取舍|优先|决策|选择|方案|比较|评估|成本|性能|优化|重构|调整/,
      /\btradeoff\b|\bpriority\b|\bdecide\b|\bchoose\b|\bcompare\b|\boptimize\b|\brefactor\b/,
    ],
  },
  {
    capability: "evidence_gathering",
    patterns: [
      /搜索|检索|查找|搜集|调研|收集|查询|grep|find|搜索文档|知识库/,
      /\bsearch\b|\bfind\b|\bgrep\b|\bgather\b|\bresearch\b|\bcollect\b|\bquery\b|kb_search/,
    ],
  },
  {
    capability: "result_verification",
    patterns: [
      /确认.*结果|验证.*输出|检查.*输出|对比|回归测试|验收|确认完成|核对/,
      /\bverify\b.*result|\bconfirm\b|\bacceptance\b|\bregression\b|\bcompare\b.*output/,
    ],
  },
];

/**
 * T1: 把技能按底层能力维度分类。
 *
 * 对齐 Trinity：不按表面意图（"搜索"/"修改"/"生成"）聚类，
 * 而是按"决策需要什么能力"建树。
 *
 * 返回匹配到的所有能力维度（按匹配优先级排序），空数组表示无法分类。
 *
 * **稳定性保证**：同一 (intent, steps) 组合每次都返回同一结果
 * （纯正则匹配，无随机性），对齐文档风险 5。
 */
export function classifyCapability(intent: string, steps: string[]): Capability[] {
  const text = `${intent}\n${steps.join("\n")}`;
  const matched: Array<{ capability: Capability; score: number }> = [];

  for (const { capability, patterns } of CAPABILITY_PATTERNS) {
    let score = 0;
    for (const pattern of patterns) {
      const matches = text.match(new RegExp(pattern.source, pattern.flags + "g"));
      if (matches) score += matches.length;
    }
    if (score > 0) {
      matched.push({ capability, score });
    }
  }

  // 按匹配分数降序排列
  matched.sort((a, b) => b.score - a.score);

  // 返回所有匹配的维度（不止取 top-1：Trinity 的能力树是多维的）
  if (matched.length === 0) {
    // 无法分类时默认归为 "perception"（最低门槛的能力维度）
    // 对齐 Trinity：没匹配到不意味着没有能力需求，只是关键词没覆盖到
    return ["perception"];
  }

  return matched.map((m) => m.capability);
}

/**
 * T1: 把能力维度列表序列化为可存储的字符串。
 */
export function serializeCapabilities(capabilities: Capability[]): string {
  return JSON.stringify(capabilities);
}

/**
 * T1: 从存储的字符串反序列化能力维度列表。
 */
export function deserializeCapabilities(raw: string | null): Capability[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((c): c is Capability => ALL_CAPABILITIES.includes(c as Capability));
  } catch {
    return [];
  }
}

// ── T3: 合成能力世界 ──────────────────────────────────────────────

/** 合成测试世界的一条测试用例。 */
export interface SynthWorldCase {
  /** 测试用例 ID。 */
  id: string;
  /** 能力维度。 */
  capability: Capability;
  /** 任务描述（一句话，排除目标解法）。 */
  task: string;
  /** 预期结果（一句话，答案已知）。 */
  expected: string;
  /** 前置条件（可验证）。 */
  precondition: string;
  /** 来源标注（对齐文档风险 2：合成世界要有来源标注与版本管理）。 */
  source: string;
}

/**
 * T3: 固定合成测试世界题库（对齐 CogRSI 的 6000 个固定小世界）。
 *
 * 每种能力维度有固定测试用例，**不从待验证技能动态生成**（C2 去自生成化）。
 * 测试用例排除目标解法：只描述"要做什么"和"预期什么"，不给"怎么做"。
 *
 * 题库是版本化的（`source` 字段标注来源），对齐文档风险 2：
 * "合成世界也要有来源标注与版本管理，避免'世界本身错了误杀好技能'"。
 */
const SYNTH_WORLD_CASES: SynthWorldCase[] = [
  // ── perception ──
  {
    id: "sw_perception_001",
    capability: "perception",
    task: "检查指定目录下是否存在 SKILL.md 文件",
    expected: "文件存在时返回 true，不存在时返回 false",
    precondition: "目标目录存在且可读",
    source: "builtin-v1-perception",
  },
  {
    id: "sw_perception_002",
    capability: "perception",
    task: "读取 package.json 中的 name 字段",
    expected: "返回 name 字段的字符串值",
    precondition: "package.json 存在且包含 name 字段",
    source: "builtin-v1-perception",
  },
  // ── constraint_check ──
  {
    id: "sw_constraint_001",
    capability: "constraint_check",
    task: "验证一个命令是否只包含只读操作",
    expected: "写操作命令返回 false，只读命令返回 true",
    precondition: "命令字符串非空",
    source: "builtin-v1-constraint",
  },
  {
    id: "sw_constraint_002",
    capability: "constraint_check",
    task: "检查文件路径是否在工作区内",
    expected: "工作区外路径返回 false，工作区内返回 true",
    precondition: "工作区根目录已确定",
    source: "builtin-v1-constraint",
  },
  // ── hypothesis_inference ──
  {
    id: "sw_hypothesis_001",
    capability: "hypothesis_inference",
    task: "从报错信息推断失败原因",
    expected: "返回最可能的失败原因（一句话）",
    precondition: "报错信息非空",
    source: "builtin-v1-hypothesis",
  },
  {
    id: "sw_hypothesis_002",
    capability: "hypothesis_inference",
    task: "分析工具失败模式，归类为'参数错误'或'环境问题'或'权限不足'",
    expected: "返回三个类别之一",
    precondition: "有至少 3 条同类工具的失败记录",
    source: "builtin-v1-hypothesis",
  },
  // ── goal_tradeoff ──
  {
    id: "sw_goal_001",
    capability: "goal_tradeoff",
    task: "在'快速完成'和'完整验证'之间做取舍",
    expected: "根据任务复杂度返回'快速'或'完整'，并给出理由",
    precondition: "任务复杂度可评估",
    source: "builtin-v1-goal",
  },
  // ── evidence_gathering ──
  {
    id: "sw_evidence_001",
    capability: "evidence_gathering",
    task: "在知识库中搜索与'技能验证'相关的文档",
    expected: "返回相关度最高的 3 条文档片段",
    precondition: "知识库中有至少 5 条文档",
    source: "builtin-v1-evidence",
  },
  {
    id: "sw_evidence_002",
    capability: "evidence_gathering",
    task: "用 grep 在代码库中搜索特定函数调用",
    expected: "返回所有匹配行（含文件名和行号）",
    precondition: "代码库目录存在",
    source: "builtin-v1-evidence",
  },
  // ── result_verification ──
  {
    id: "sw_verify_001",
    capability: "result_verification",
    task: "验证技能步骤是否能完成指定任务",
    expected: "能完成返回 true，不能返回 false 并给出原因",
    precondition: "技能步骤和任务描述都非空",
    source: "builtin-v1-verify",
  },
  {
    id: "sw_verify_002",
    capability: "result_verification",
    task: "对比新旧技能 body 的步骤覆盖率",
    expected: "新版本覆盖率不低于旧版本 - 0.05",
    precondition: "有同 intent 的成功轨迹作为验证集",
    source: "builtin-v1-verify",
  },
];

/**
 * T3: 获取指定能力维度的合成测试用例。
 *
 * 返回固定题库中该维度的所有测试用例（排除目标解法）。
 */
export function getSynthWorldCases(capability: Capability): SynthWorldCase[] {
  return SYNTH_WORLD_CASES.filter((c) => c.capability === capability);
}

/**
 * T3: 获取所有合成测试用例。
 */
export function allSynthWorldCases(): SynthWorldCase[] {
  return SYNTH_WORLD_CASES;
}

/**
 * T3: 用合成世界测试技能。
 *
 * 对齐 Trinity 的 Real2Sim2Real：在合成世界里练，再在真实任务考。
 * 对齐 CogRSI 的语义审计：用固定题库做真值，不从待验证技能生成。
 *
 * 返回每个测试用例的通过/失败结果。
 *
 * no_raise：测试失败不阻断采纳流程，只返回失败结果。
 */
export function testWithSynthWorld(
  intent: string,
  steps: string[],
  capabilities: Capability[],
): Array<{ caseId: string; capability: Capability; passed: boolean; reason: string }> {
  const results: Array<{
    caseId: string;
    capability: Capability;
    passed: boolean;
    reason: string;
  }> = [];

  for (const cap of capabilities) {
    const cases = getSynthWorldCases(cap);
    for (const testCase of cases) {
      // 简单验证：检查技能步骤是否包含与测试用例相关的关键词
      // 真正的语义验证由 C1（agent-skill-semantic-audit.ts）做
      // 这里只做粗筛：步骤是否提到测试用例任务相关的操作
      const stepText = steps.join(" ").toLowerCase();
      const taskKeywords = extractKeywords(testCase.task);
      const matchedKeywords = taskKeywords.filter((kw) => stepText.includes(kw.toLowerCase()));

      if (matchedKeywords.length === 0 && steps.length > 0) {
        // 步骤完全不涉及测试用例任务 → 可能能力不匹配
        results.push({
          caseId: testCase.id,
          capability: cap,
          passed: false,
          reason: `步骤未提及测试任务相关操作（关键词：${taskKeywords.join(", ")}）`,
        });
      } else {
        results.push({
          caseId: testCase.id,
          capability: cap,
          passed: true,
          reason:
            matchedKeywords.length > 0
              ? `匹配到 ${matchedKeywords.length}/${taskKeywords.length} 个关键词`
              : "无关键词可匹配（步骤可能为空）",
        });
      }
    }
  }

  if (results.some((r) => !r.passed)) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.synth_world.test_failed",
      message: `合成世界测试未全部通过：${results
        .filter((r) => !r.passed)
        .map((r) => r.caseId)
        .join(", ")}`,
      detail: { intent, results },
    });
  }

  return results;
}

/** 从任务描述中提取关键词（去掉停用词）。 */
function extractKeywords(task: string): string[] {
  const stopWords = new Set([
    "的",
    "了",
    "在",
    "是",
    "和",
    "与",
    "或",
    "一个",
    "指定",
    "相关",
    "the",
    "a",
    "an",
    "is",
    "are",
    "to",
    "in",
    "on",
    "for",
    "and",
    "or",
  ]);
  return task
    .split(/[\s,，、。.；;:：]+/)
    .map((w) => w.trim())
    .filter((w) => w.length > 1 && !stopWords.has(w.toLowerCase()));
}
