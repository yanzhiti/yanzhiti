/**
 * P2/P3 脚手架参数冻结文件（pending P1 基线数据回填）。
 *
 * 指令 A2：所有已定稿的阈值、关键词表、预算默认值、完成判定规则，
 * 在 P1 基线数据回填前不得进入 shadow / on。
 *
 * 数值移入此文件，各模块从这里读取——不内联在模块逻辑里。
 * 等 P1 基线数据产出后，用真实轨迹的 p95 × 1.5–2 回填。
 *
 * 【回填状态】：P2 参数已回填（doom-loop maxSteps/maxTokens/maxTimeMs/window、
 * goal-anchor stepThreshold、bench perTaskTimeout）。其余仍冻结，待 A/B 或 shadow 数据。
 */

// ── agent-doom-loop.ts 参数 ──────────────────────────────────────────

/** 连续重复阈值：同一签名连续重复 N 次且最后一次 error → doom-loop。 */
export const PENDING_DOOM_LOOP_REPEAT_THRESHOLD = 3; // 【P2 回填：bench 轨迹验证，3 次重复 = doom-loop】

/**
 * 「成功但无进展」的重复阈值：同一签名连续 N 次且都成功。
 *
 * 与失败重复（3 次）分开，且阈值更高：成功的重复调用（如弱模型反复跑同一条
 * 输出超大的命令、反复读同一文件）不是"失败重试"，注入换策略提示它也不听，
 * 只能直接终止。阈值取 5 而非 3，避免误伤"偶尔重读同一文件 2-3 次"的合法场景。
 * 由 12-04 Qwen4 学习源码任务触发：同一 bash 命令成功执行 6 次仍不收敛。
 */
export const PENDING_DOOM_LOOP_NO_PROGRESS_THRESHOLD = 5;

/**
 * 分级循环纠正阈值（对齐 oh-my-pi PR #3981 的 Warn/Block/Abort 三级）。
 *
 * 弱模型陷入"反复写同一份 todo / 反复跑同一命令"时，一次性 terminate 太粗暴：
 * 改成渐进——先提醒（不拦），再拦下这次调用并注入纠正消息逼它换策略，
 * 最后才强制收尾。5 = 现有 NO_PROGRESS_THRESHOLD（Warn 级别，保持兼容）。
 *
 * 阈值差取 2：给模型两次被推一把的机会；连续 9 次同签名成功还不停就是真天花板，
 * 此时 Abort（终止 + 上下文回退 + 要求收尾）。
 */
export const PENDING_DOOM_LOOP_WARN_THRESHOLD = 5;
export const PENDING_DOOM_LOOP_BLOCK_THRESHOLD = 7;
export const PENDING_DOOM_LOOP_ABORT_THRESHOLD = 9;

/** 最大步数预算（0 = 不限制）。用户可在设置页按需开启。 */
export const PENDING_DOOM_LOOP_MAX_STEPS = 0; // 【调整：默认不限制，避免复杂任务被误杀。模式识别仍保留防死循环】

/** token 预算（0 = 不限制）。
 * 语义：单回合累计消耗（input + output，含缓存命中）。
 * 默认不限制：本地模型 token 成本不是问题，云端模型用户可自行设置预算。 */
export const PENDING_DOOM_LOOP_MAX_TOKENS = 0; // 【调整：默认不限制，用户可按需设上限】

/** 时间预算（ms，0 = 不限制）。 */
export const PENDING_DOOM_LOOP_MAX_TIME_MS = 0; // 【调整：默认不限制，模式识别仍保留防死循环】

/** 滑动窗口大小：保留最近 N 条工具调用记录用于模式识别。 */
export const PENDING_DOOM_LOOP_WINDOW_SIZE = 20; // 【P2 回填：max steps=21，窗口 20 覆盖整轮】

// ── agent-verify-gate.ts 参数 ────────────────────────────────────────

/** verify 失败后最多放行几次（M 次放行规则）。 */
export const PENDING_VERIFY_MAX_BYPASS = 3; // 【冻结：待 A/B 验证误触发率后调整】

/**
 * 声称完成的关键词表——已废弃，改为结构信号判定。
 * 保留此常量仅用于 shadow 模式对照（统计旧关键词法的误触发率 vs 新结构法）。
 * @deprecated 改为结构信号优先（回合即将结束 + 无待处理工具调用 + 否定保护）。
 */
export const DEPRECATED_COMPLETION_KEYWORDS = [
  "完成",
  "已完成",
  "搞定了",
  "已修复",
  "已添加",
  "已创建",
  "done",
  "complete",
  "finished",
  "all done",
]; // 【冻结：仅用于 shadow 对照统计，不再作为判定依据】

// ── agent-goal-anchor.ts 参数 ────────────────────────────────────────

/** 注入目标提醒的步数阈值。 */
export const PENDING_GOAL_ANCHOR_STEP_THRESHOLD = 10; // 【P2 回填：p50=9，阈值设为 10 ≈ p60，过半任务不触发】

/**
 * 目标文本最大长度（超过则压缩）。
 * 2026-11-16 修复：超限先调模型压成摘要并缓存复用（不丢中段约束）；
 * 压缩失败/不可用时才退回中段截断（保留头尾各半）。注入文案标明是摘要，不冒充原文。
 */
export const PENDING_GOAL_ANCHOR_MAX_CHARS = 500; // 【冻结：待 P1 长任务目标分析后调整】

/** 重注入间隔：锚定注入后每隔 N 步检查是否需要再次注入。 */
export const PENDING_GOAL_ANCHOR_REINJECT_INTERVAL = 5; // 【冻结：待 P1 步数分布数据回填】

// ── agent-context-bm25.ts 参数 ───────────────────────────────────────

/** BM25 参数 k1。 */
export const PENDING_BM25_K1 = 1.5; // 【冻结：标准值，A/B 验证后可调】

/** BM25 参数 b。 */
export const PENDING_BM25_B = 0.75; // 【冻结：标准值，A/B 验证后可调】

// ── agent-model-tier.ts 参数 ─────────────────────────────────────────

/** 强模型参数量阈值（>此值 = 强模型）。 */
export const PENDING_STRONG_MODEL_PARAM_THRESHOLD = 30; // 【冻结：待 P1 分模型基线验证】

/**
 * 模型 label 白名单（兜底 detectStrongModel 的参数量启发式）。
 * 参数量启发式对"qwen-2.5-coder"这类不含数字的名称会误判为弱模型，
 * 白名单兜底：label 命中白名单 → 直接判为强模型。
 */
export const PENDING_STRONG_MODEL_LABEL_WHITELIST: string[] = [
  // 云端常见强模型 label 前缀
  "gpt-4",
  "gpt-4o",
  "gpt-4-turbo",
  "gpt-4.1",
  "claude-3",
  "claude-sonnet",
  "claude-opus",
  "claude-3.5",
  "gemini-pro",
  "gemini-1.5",
  "gemini-2",
  "deepseek-v2",
  "deepseek-v3",
  "deepseek-r1",
  "qwen-2.5-coder",
  "qwen-max",
  "qwen-plus",
  "llama-3.1-405b",
  "llama-3.1-70b",
]; // 【冻结：待 P1 分模型基线验证后补充】

/**
 * 弱云模型 label 模式（子串匹配）。
 * SERVER_MODE="remote" 时，模型 label 命中这些模式 → 判为弱模型，自动开脚手架。
 * 兜底"云端 API 一定是强模型"的过度假设：gpt-4o-mini / claude-3-haiku /
 * gemini-flash / glm-flash 等弱云模型也需要脚手架辅助。
 */
export const PENDING_WEAK_CLOUD_MODEL_PATTERNS: string[] = [
  "flash",
  "mini",
  "haiku",
  "lite",
  "small",
  "nano",
  "gpt-3",
]; // 【冻结：待 P1 分模型基线验证后补充】

// ── agent-verify-gate.ts 参数（A4 改造后移入冻结清单）──────────────

/**
 * 正文最小长度：短于此不算声称完成（如"好的"/"收到"）。
 * 中文字符信息密度高（1 个字 ≈ 2-3 个英文词），所以阈值设低一些。
 * 当前值 10 是基于中文信息密度的估算，待 shadow 模式统计真实轨迹中
 * "声称完成"的正文字长分布后用 p5 回填。
 */
export const PENDING_VERIFY_MIN_TEXT_LENGTH = 10; // 【冻结：待 shadow 数据回填】

/**
 * 否定词表：正文包含这些词时不算声称完成（否定保护）。
 * 防止"尚未完成"/"无法完成"/"还没搞定"等误触发。
 * 待 shadow 模式统计误触发案例后补充。
 */
/**
 * 未解析的伪工具调用协议标签。
 *
 * 背景：本地弱模型（2-bit 量化）常把工具调用写成纯文本协议标签而非结构化 tool_calls：
 *   <tool_call>\n<function=bash>\n<parameter=command>...
 * pi-agent-core 只认结构化 tool_calls，这类文本会被当成正文 →
 *   1) verify gate 误判为"声称完成"，反复要求 verify；
 *   2) 拦 3 次后静默 bypass → 假完成（其实一个工具都没执行）。
 * 这些标签用于识别该现象，让失败显式报错而不是伪装成完成。
 * 只列协议标签（非泛化关键词），降低误伤正文/代码讨论的概率。
 */
export const UNPARSED_TOOL_CALL_TAGS: string[] = [
  "<tool_call",
  "</tool_call",
  "<function=",
  "<parameter=",
];

export const PENDING_VERIFY_NEGATION_PATTERNS: string[] = [
  // 中文否定
  "未完成",
  "无法完成",
  "还没完成",
  "尚未完成",
  "完成不了",
  "没完成",
  "无法解决",
  "没解决",
  "还没解决",
  "暂时不能",
  "失败了",
  "做不了",
  "做不到",
  // 英文否定
  "not done",
  "can't complete",
  "cannot complete",
  "unable to",
  "not finished",
  "didn't finish",
  "haven't finished",
  "failed to",
  "couldn't",
  "unable",
]; // 【冻结：待 shadow 数据回填后补充】

// ── bench runner 双档参数 ───────────────────────────────────────────

/**
 * 每档 token 花费上限（0 = 不限）。
 * 超限自动中止并输出已完成部分的报告。
 * 待真实基线数据产出后回填。
 */
export const PENDING_BENCH_TOKEN_BUDGET_PER_TIER = 0; // 【冻结：待 P1 基线数据回填】

/**
 * 运营安全上限（ops-safety）：任何档位无有效上限不得开跑。
 *
 * 规则：runner 启动时检查 OPS_SAFETY_TOKEN_CAP_<TIER> > 0，否则拒绝开跑。
 * 这是硬约束，与 PENDING_BENCH_TOKEN_BUDGET_PER_TIER（可冻结的软预算）不同。
 *
 * 当前值基于估算（bench token tracking 已修复，从消息 stats 读取 input+output）：
 * - weak: 9 任务 × 3 轮 × ~7.4 步 × ~1500 token/步 ≈ 300k → ×2 = 600k
 * - strong: 未配置（0），强档开跑前必须设置
 *
 * 待下次 bench 运行后用实测 totalTokensUsed × 2 回填。
 */
export const OPS_SAFETY_TOKEN_CAP_WEAK = 600_000; // 【ops-safety: 估算值，待 bench 实测回填】
export const OPS_SAFETY_TOKEN_CAP_STRONG = 0; // 【ops-safety: 未配置，强档开跑前必须设置】

/**
 * 每题最大步数覆盖（0 = 使用任务自身的 maxSteps）。
 */
export const PENDING_BENCH_MAX_STEPS_OVERRIDE = 0; // 【冻结：待 P1 基线数据回填】

/**
 * 每题超时（ms，0 = 不限）。
 * doom-loop 时间预算已默认不限制（0），bench 超时独立设为 900s（15min）= p95=300s × 3。
 */
export const PENDING_BENCH_PER_TASK_TIMEOUT_MS = 900_000; // 【P2 回填：p95=300s × 3 ≈ 900s】

// ── bench 非交互模式下 ask_user 的行为 ──────────────────────────────

/**
 * bench 非交互模式下 ask_user 的行为定义。
 * - 自动停（不等待用户输入）
 * - 记为失败（task outcome = "aborted:ask_user"）
 * - 不计入完成率
 */
export const BENCH_ASK_USER_BEHAVIOR = {
  action: "auto_stop" as const,
  outcome: "aborted:ask_user" as const,
  countsAsFailure: true,
}; // 【冻结：bench 运行器行为定义】

// ── A4 已完成项（保留留痕，不再追踪）────────────────────────────────

/** TODO-W1 已完成：DoomLoopTracker 已替换旧 recentCalls 指纹检测，recentCalls 字段已删除。 */
export const TODO_W1_DOOM_LOOP_REPLACE =
  "已完成：DoomLoopTracker hook 已接线，旧 recentCalls 已删除";

/** TODO-W2 已完成：isVerifyInDoomLoop 死代码已删除，verify-gate 不再 import DoomLoopTracker。 */
export const TODO_W2_VERIFY_GATE_DOOM_LOOP = "已完成：isVerifyInDoomLoop 已删除，无跨模块引用";
