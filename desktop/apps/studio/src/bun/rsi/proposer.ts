/**
 * L1 提议器：把弱点变成可执行、可验证的精确 diff。
 *
 * 移植自 YANZHITI07 的三条硬教训：
 *   1. prompt 必须注入「真实可修改文件清单」——本地小模型分不清工具名与模块路径；
 *   2. prompt 必须显式注入红线与门禁阈值——弱模型不会自己猜；
 *   3. 优先 modify_source_diff（old_text/new_text），并附真实源码摘录，
 *      杜绝幻觉路径与凭空重写。
 */
import { rsiConfig } from "./config";
import { formatCalibrationHint } from "./edit-contract";
import { currentGovernor, effectiveGateParams } from "./gate-governor";
import { isRedLine, repoRelative } from "./invariants";
import { chatJson, type ChatOptions } from "./local-llm";
import { isRecord, truncate, uid } from "./util";
import type { ActionType, Experience, ModelEndpoint, Proposal, RsiResult, Weakness } from "./types";
import type { Observation } from "./observation";

const ACTIONS: ActionType[] = [
  "modify_source_diff",
  "improve_own_code",
  "update_config",
  "update_prompt",
  "add_retry_rule",
  "create_skill",
  "enhance_observation",
  "architecture_change",
];

export interface ProposeOptions extends ChatOptions {
  observation: Observation;
  round?: number;
  inexperienced?: boolean;
  ineffective?: Array<[string, string]>;
  experiences?: Experience[];
  /** 最近被验证门拒绝的原因（失败学习闭环，避免重复同类错误）。 */
  recentFailures?: string[];
  /** 已采纳的既有改进（禁止撤销/改回旧写法）。 */
  preserveNotes?: string[];
  /** 失败签名记忆（被拒多次的路子，禁止原样重提）。 */
  failureMemory?: string;
  maxProposals?: number;
}

function quoteList(items: string[]): string {
  return items.map((item) => `- ${item}`).join("\n");
}

/** 构造带事实清单的进化 prompt。 */
export function buildProposalPrompt(
  weaknesses: Weakness[],
  options: ProposeOptions,
): string {
  const cfg = rsiConfig();
  const files = options.observation.writableFiles();
  const targets = weaknesses
    .map((w) => repoRelative(w.target) ?? w.target)
    .filter((t) => files.includes(t))
    .slice(0, 5);
  // 摘录过长会挤占输出 token：思考模型在 reasoning 上先烧掉一大截，
  // 剩下的 context 不够写 JSON 就报 "Context size has been exceeded"。
  const excerpts = options.observation.excerpts(targets, 4000);

  // 自适应门控治理器：生成端与验收端共读一份 effectiveParams（单一真源）
  const gateParams = effectiveGateParams();
  const governorSnapshot = currentGovernor().snapshot();
  const maxDiffLines = Math.round(gateParams.max_diff_lines);
  // AHE 编辑契约回灌：样本 ≥10 条时把自评命中率/Brier 注入 prompt
  const calibrationHint = formatCalibrationHint();

  const weaknessesText = weaknesses
    .slice(0, 8)
    .map(
      (w, i) =>
        `${i + 1}. [${w.severity}] ${w.description}\n   target=${w.target}\n   evidence=${truncate(w.evidence, 240)}${w.suggestedDirection ? `\n   direction=${w.suggestedDirection}` : ""}`,
    )
    .join("\n");

  const ineffective = (options.ineffective ?? [])
    .slice(0, 12)
    .map(([action, target]) => `- ${action} -> ${target}`)
    .join("\n");

  const experience = (options.experiences ?? [])
    .slice(0, 5)
    .map(
      (e) =>
        `- 模式: ${truncate(e.pattern, 160)}\n  适用: ${truncate(e.applicableWhen, 120)}\n  边界: ${truncate(e.failureBoundary, 120)}`,
    )
    .join("\n");

  return `你是 YANZHITI DESK 的代码自进化引擎。基于下面的弱点，生成**小而准**的源码改进动作。

## 弱点清单
${weaknessesText || "（暂无明确弱点，可选择一个可写文件做结构性小改进）"}

## 可修改的真实文件清单（只有这些文件真实存在，禁止使用清单外的路径）
${quoteList(files) || "（当前沙箱为空）"}

红线文件（禁止作为 target，写了也会被丢弃）：
${quoteList(cfg.redlineSuffixes.filter((s) => files.some((f) => f.endsWith(s)))) || "（当前沙箱无红线文件）"}

## 真实源码摘录（old_text 必须从摘录里逐字复制，不得改写、不得猜测缩进）
${excerpts || "（无可用摘录；此时请改用 update_config / update_prompt 等非源码动作）"}

## 门禁硬约束（违反即整轮浪费）
1. 单次 old_text→new_text 改动不超过 ${maxDiffLines} 行；做外科式修改，不要大重构。
2. **最重要**：圈复杂度不得明显增加（当前容忍：基准+${gateParams.cc_tolerance} 或 ×${gateParams.cc_ratio} 取大，最好保持不增）。
   优先用「提取辅助函数」降复杂度：把一段连续逻辑搬进新私有方法，原函数体变短。
   严禁引入新的 switch/case、if 链、&&、||、catch；查表/映射已经存在时不可改回分支。
   若无法在不增加复杂度的前提下修改，**输出 [] 空转，不要硬改**。
3. 不得删除或改名任何现有顶层 export（函数/类/常量/type/interface）。
4. 不得新增零引用的函数/常量；加了没人调用视为空心化，会被拒绝。
5. old_text 必须在上面的摘录中逐字存在（包括空格、换行）；找不到就换一个弱点。
6. new_text 必须保留原文件剩余内容，只替换 old_text 那一段。
7. 不得修改测试来"让验证通过"；测试表达需求。
8. **悬空符号自检**：new_text 里调用的每个函数、引用的每个类型，必须要么在下面摘录的真实源码里已定义/已 import，要么是 JS/TS 内置（Promise/Map/String/console 等）。严禁凭空发明 buildSeedModules、Candidate、computeKeepRate 这类源码里不存在的名字——落地前有专门的悬空符号门会直接拒绝，编了就是整轮浪费。

## 已采纳的既有改进（绝对禁止撤销或改回旧写法）
${(options.preserveNotes ?? []).slice(0, 8).map((n) => `- ${truncate(n, 180)}`).join("\n") || "（无）"}
特别注意：查表/映射/分派对象是已经验证通过的优化，**严禁**把它们改回 switch/if 分支链。

## 最近被验证门拒绝的改动（务必避免同类错误）
${(options.recentFailures ?? []).slice(0, 6).map((f) => `- ${truncate(f, 200)}`).join("\n") || "（无）"}
特别注意：复杂度门按「不得增加」判定，箭头函数不算判定点；提取辅助函数是唯一被允许的降复杂度手段。

## 已证明无效的动作（禁止重复）
${ineffective || "（无）"}

## 失败签名记忆（同一条路子被拒多次 → 必须换策略类别或换目标）
${options.failureMemory || "（无）"}

## 历史经验
${experience || "（无）"}

## 自适应门控引导（来自最近被拒的语义门）
${governorSnapshot.guidance || "（无）"}
${calibrationHint ? `
${calibrationHint}
` : ""}
## 输出格式（严格 JSON 数组，不要围栏/解释）
[
  {
    "action": "modify_source_diff",
    "target": "上面清单中的路径，一字不差",
    "params": { "file_path": "同 target", "old_text": "逐字复制的原文片段", "new_text": "替换后的片段" },
    "reason": "为什么这样改能解决弱点",
    "confidence": 0.6,
    "should_adopt": true
  }
]

confidence（0~1）与 should_adopt（你自评本条能否通过验证门）仅用于事后校准审计，不决定采纳；机器四件套（真实净 diff + 回归 + 真 fitness 实证）才是唯一采纳依据。

必须输出至少 1 个动作（最多 ${options.maxProposals ?? 3} 个）。只有当你完全无法从摘录中逐字复制 old_text 时才输出 []。
`;
}

/**
 * 规范化单条提案，并**返回具体失败原因**（对标 07 SemanticCodeGenerator._validate）。
 * 旧版这里静默 return undefined，模型永远不知道哪里错了 → 整轮空转。
 */
function normalizeProposalDetailed(
  raw: unknown,
  files: string[],
  round?: number,
): { proposal?: Proposal; reason?: string } {
  if (!isRecord(raw)) return { reason: "提案不是 JSON 对象" };
  const action = String(raw.action ?? "") as ActionType;
  if (!ACTIONS.includes(action)) {
    return { reason: `action="${action}" 不在允许清单 [${ACTIONS.join(", ")}]` };
  }
  const target = String(raw.target ?? "");
  const params = isRecord(raw.params) ? raw.params : {};
  const sourceAction = action === "modify_source_diff" || action === "improve_own_code" || action === "architecture_change";
  if (sourceAction) {
    if (!target) return { reason: `源码类 action="${action}" 的 target 为空` };
    if (!files.includes(target)) {
      return { reason: `target="${target}" 不在真实可写文件清单里` };
    }
    if (isRedLine(target)) return { reason: `target="${target}" 命中红线文件` };
  }
  const confidenceRaw = Number(raw.confidence ?? 0.5);
  const confidence = Number.isFinite(confidenceRaw)
    ? Math.max(0, Math.min(1, confidenceRaw))
    : 0.5;
  // AHE 编辑契约的预测侧：只接受真 boolean（模型没写就是无预测，不猜）
  const shouldAdoptRaw = raw.should_adopt ?? raw.shouldAdopt;
  const shouldAdopt = typeof shouldAdoptRaw === "boolean" ? shouldAdoptRaw : undefined;
  return {
    proposal: {
      id: uid("p-"),
      action,
      target,
      params,
      reason: String(raw.reason ?? "").slice(0, 1000),
      confidence,
      shouldAdopt,
      source: "local-model",
      round,
    },
  };
}

/** 可注入的模型生成函数（测试用桩替换，零网络）。 */
export type ProposalGenerateFn = (
  prompt: string,
  temperature: number,
) => Promise<RsiResult<unknown>>;

/**
 * 把规范化失败原因回灌 prompt，构造下一轮的重试提示（对标 07 _build_retry_prompt）。
 * 反馈内容是代码确定性校验产生的，弱模型无法伪造。
 */
export function buildRetryPrompt(
  basePrompt: string,
  failures: string[],
  files: string[],
): string {
  const lines = failures.slice(0, 8).map((f) => `- ${truncate(f, 200)}`).join("\n");
  return `${basePrompt}\n\n## 上一次输出未通过校验（请逐条修正，不要重复同样的错误）\n${lines}\n\n可写文件清单仍然只有这些（target 必须一字不差地从中选）：\n${quoteList(files)}\n\n如果修正后仍无法给出合法提案，就输出 []。仍只输出严格 JSON。`;
}

/**
 * 提案生成 + 失败反馈重试闭环。对标 07 SemanticCodeGenerator.generate 的
 * "生成→验证→错误回灌→重试"，温度按 attempt 递增（0.2→0.35→0.5）。
 * generate 注入是为了单测能用桩函数、零网络。
 */
export async function proposeWithRetry(
  basePrompt: string,
  generate: ProposalGenerateFn,
  options: ProposeOptions,
): Promise<RsiResult<Proposal[]>> {
  const cfg = rsiConfig();
  const attempts = Math.max(1, cfg.proposalRetryAttempts);
  const files = options.observation.writableFiles();
  const limit = options.maxProposals ?? 3;
  let prompt = basePrompt;

  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const temperature = Math.min(0.5, 0.2 + (attempt - 1) * 0.15);
    const result = await generate(prompt, temperature);
    // 传输/JSON 解析硬错误直接返回——重试同样的 prompt 救不回传输层问题
    if (!result.ok) return result;

    const parsed: unknown = result.data;
    const list = Array.isArray(parsed)
      ? parsed
      : isRecord(parsed) && Array.isArray(parsed.proposals)
        ? parsed.proposals
        : [];
    const normalized: Proposal[] = [];
    const failures: string[] = [];
    for (const raw of list) {
      const detail = normalizeProposalDetailed(raw, files, options.round);
      if (detail.proposal) normalized.push(detail.proposal);
      else if (detail.reason) failures.push(detail.reason);
    }

    if (process.env.YZT_RSI_DEBUG) {
      console.log(`[propose] attempt=${attempt} list=${list.length} ok=${normalized.length} fail=${failures.length}`);
    }
    // 有合法提案：立即采纳（即使同时有失败项，也只取合法的）
    if (normalized.length > 0) return { ok: true, data: normalized.slice(0, limit) };
    // 模型主动输出 []（list=0 且无失败原因）：无错可回灌，重试只是浪费 token，直接停
    if (failures.length === 0) return { ok: true, data: [] };
    // 还有重试预算且有明确失败原因：把原因回灌，下一轮重生成
    if (attempt < attempts) {
      prompt = buildRetryPrompt(basePrompt, failures, files);
    }
  }
  return { ok: true, data: [] };
}

/** 提案 JSON schema：本地模型（尤其小模型/思考模型）靠 json_schema 才能稳定产出可解析结构。 */
const PROPOSAL_SCHEMA = {
  type: "object",
  properties: {
    proposals: {
      type: "array",
      items: {
        type: "object",
        properties: {
          action: {
            type: "string",
            enum: [...ACTIONS],
          },
          target: { type: "string" },
          params: { type: "object" },
          reason: { type: "string" },
          confidence: { type: "number" },
          should_adopt: { type: "boolean" },
        },
        required: ["action", "target", "params", "reason"],
      },
    },
  },
  required: ["proposals"],
};

/** 调用本地模型生成改进候选。 */
export async function propose(
  weaknesses: Weakness[],
  options: ProposeOptions,
): Promise<RsiResult<Proposal[]>> {
  const prompt = buildProposalPrompt(weaknesses, options);
  const generate: ProposalGenerateFn = (p, temperature) =>
    chatJson(p, {
      system:
        "你是严谨的资深工程师。必须从可修改清单中选一个文件，输出至少 1 个小而准的改动提案；不要编造文件内容，old_text 必须来自真实摘录。只输出严格 JSON。",
      endpoint: options.endpoint as ModelEndpoint | undefined,
      maxTokens: options.maxTokens,
      temperature,
      timeoutMs: options.timeoutMs,
      jsonSchema: PROPOSAL_SCHEMA,
    });
  return proposeWithRetry(prompt, generate, options);
}
