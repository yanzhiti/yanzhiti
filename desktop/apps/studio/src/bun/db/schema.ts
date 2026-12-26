import {
  sqliteTable,
  text,
  int,
  real,
  unique,
  primaryKey,
  index,
  uniqueIndex,
} from "drizzle-orm/sqlite-core";
import type { KbDocKind, KbDocStatus } from "../../shared/knowledge";
import type { MemoryStatus } from "../../shared/memory";
import type { UsageChannel, UsageUpstream } from "../../shared/usage";

export type PromptKind = "image" | "llm" | "video";

export const documents = sqliteTable("documents", {
  id: int().primaryKey({ autoIncrement: true }),
  path: text("path").notNull(),
  type: text("type").notNull(),
  size: int("size").notNull(),
  status: text("status")
    .$type<"pending" | "processing" | "completed" | "failed">()
    .$defaultFn(() => "pending")
    .notNull(),
  totalPages: int("total_pages"),
  processedPages: int("processed_pages"),
  imagesDir: text("images_dir"),
  error: text("error"),
  /** OCR 记录：识别引擎（tesseract / paddleocr / vlm）；非 OCR 记录为 NULL。 */
  ocrEngine: text("ocr_engine"),
  /** OCR 记录：模型显示名（如 MiniCPM-OCR），用于历史回看时区分来源。 */
  ocrModelLabel: text("ocr_model_label"),
  /** OCR 记录：整篇质检结论（OcrQuality JSON）；未启用门禁 / 未评估为 NULL。 */
  ocrQuality: text("ocr_quality"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  processingStartedAt: int("processing_started_at"),
  completedAt: int("completed_at"),
  failedAt: int("failed_at"),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export const pages = sqliteTable("pages", {
  id: int().primaryKey({ autoIncrement: true }),
  documentId: int("document_id").notNull(),
  pageNumber: int("page_number").notNull(),
  markdown: text("markdown"),
  raw: text("raw"),
  status: text("status")
    .$type<"pending" | "completed" | "failed">()
    .$defaultFn(() => "pending")
    .notNull(),
  error: text("error"),
  /** OCR 记录：该页质检结论（OcrQuality JSON）；未启用门禁 / 未评估为 NULL。 */
  ocrQuality: text("ocr_quality"),
  startedAt: int("started_at"),
  completedAt: int("completed_at"),
  failedAt: int("failed_at"),
});

export const settings = sqliteTable("settings", {
  key: text("key").primaryKey(),
  value: text("value").notNull(),
});

export const conversations = sqliteTable("conversations", {
  id: int().primaryKey({ autoIncrement: true }),
  title: text("title").notNull(),
  app: text("app").notNull().default("chat"),
  modelId: text("model_id"),
  pinned: int("pinned").notNull().default(0),
  /** 会话级工作区（绝对路径）。NULL = 使用全局 AGENT_WORKSPACE。 */
  workspace: text("workspace"),
  /** 归档时间；非空表示已归档（默认不出现在侧栏，可恢复）。 */
  archivedAt: int("archived_at"),
  /** 分叉来源会话 id；NULL = 原创会话。分叉会话可查父会话到 forkedAtMessageId 为止的快照。 */
  forkedFromId: int("forked_from_id"),
  /** 分叉点对应的源会话消息 id；NULL = 非分叉会话。 */
  forkedAtMessageId: int("forked_at_message_id"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

/**
 * 会话输入草稿（一对一）。对齐 TRAE IDE：每个会话独立草稿，切换会话 / 重启软件都不丢。
 * content 为输入框纯文本；attachments 预留 JSON（暂不写入）。删除会话时同步清理。
 */
export const conversationDrafts = sqliteTable("conversation_drafts", {
  conversationId: int("conversation_id").primaryKey(),
  content: text("content").notNull().default(""),
  attachments: text("attachments"),
  updatedAt: int("updated_at").notNull(),
});

export const messages = sqliteTable(
  "messages",
  {
    id: int().primaryKey({ autoIncrement: true }),
    conversationId: int("conversation_id").notNull(),
    role: text("role").$type<"user" | "assistant">().notNull(),
    content: text("content").notNull(),
    /** 推理模型的思考过程（reasoning_content），与正文分开存储和展示。 */
    reasoning: text("reasoning"),
    images: text("images"),
    tokens: int("tokens"),
    /**
     * assistant 消息：这次生成的用量统计 JSON（输入 / 输出 / 思考 tokens、
     * 首 token 耗时、两种吞吐…，形状见 `bun/chat-stats.ts`）。
     * 有了它，刷新会话后消息详情里的速度仍是当时那次的真实值。
     */
    stats: text("stats"),
    /** user 消息：发送时挂载的知识库 id JSON 数组（重新生成时复用检索）。 */
    kbIds: text("kb_ids"),
    /** assistant 消息：知识库引用溯源（KbCitation[] 的 JSON）。 */
    citations: text("citations"),
    /**
     * assistant 消息：答案归因校验结果（KbVerification 的 JSON）。
     * 回合收尾后由 kb-verify.ts 异步补写 —— 列为空 = 未校验（没挂知识库 /
     * 开关关闭 / 校验失败都不落行，界面不显示任何标记）。
     */
    verification: text("verification"),
    /**
     * user 消息的排队标记：'queued' = 已进入运行结束后的待执行队列（内存队列的
     * 持久影子，崩溃重启后据此恢复，见 agent.ts recoverQueuedMessages）。
     * 被 pop 执行 / 用户移除 / 停止清空队列时置回 null —— 非空的行就是"还没跑"。
     */
    queueState: text("queue_state"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    // 会话消息按 conversation_id 取用/分组；无索引时每次刷新会话列表都全表扫描。
    convIdx: index("messages_conversation_id_idx").on(t.conversationId),
  }),
);

/**
 * Agent 运行轨迹（工具调用、状态变更）。会话正文仍落在 messages 里，
 * 这里只记录"Agent 做了什么"，用于 UI 展示工具调用过程与审计。
 */
export const agentEvents = sqliteTable(
  "agent_events",
  {
    id: int().primaryKey({ autoIncrement: true }),
    conversationId: int("conversation_id").notNull(),
    /** 事件归属的助手消息（一次运行对应一条 assistant 消息）。 */
    messageId: int("message_id"),
    kind: text("kind")
      /** text = 模型某一步说的话（时间轴上与工具行混排，见 agent.ts 的 flushStepText）。 */
      .$type<
        | "status"
        | "tool_start"
        | "tool_end"
        | "error"
        | "subagent_start"
        | "subagent_end"
        | "text"
        // P2 完成证据门 D8 独立审计事件
        | "completion_evidence"
      >()
      .notNull(),
    toolName: text("tool_name"),
    /** 子智能体事件的归属 id（task 工具派出的子任务），主 Agent 的事件为 NULL。 */
    subagentId: text("subagent_id"),
    /** JSON 序列化的工具入参。 */
    args: text("args"),
    /** 工具输出 / 状态描述。 */
    output: text("output"),
    isError: int("is_error").notNull().default(0),
    /**
     * 内核给这次调用的唯一 id（`tool_execution_start/end` 的 `toolCallId`）。
     *
     * 为什么必须有：重建历史时要把 `tool_start` 与 `tool_end` 配成对。之前只能
     * 「按工具名从后往前猜」（同名并行调用顺序不保证），配错就把 A 调用的结果
     * 安到 B 调用头上 —— 模型于是"记得"自己执行过根本没执行的操作。有了这个 id
     * 就是精确匹配，老数据（NULL）才回退到启发式。
     */
    toolCallId: text("tool_call_id"),
    /**
     * 决策点上下文指纹（B3，QwenGyre TITO 的轻量版）：工具调用前对上下文算的短哈希 +
     * token 数 + 工具集大小的 JSON。复盘时即使历史已被压缩改写，也能回答"这次决策时
     * 模型看到了多少上下文、哪些工具可用"，从而区分"上下文不足导致的错误"（该调压缩策略）
     * 与"模型能力不足导致的错误"（该调 prompt/技能）。老数据 NULL，按需回填。
     */
    contextFingerprint: text("context_fingerprint"),
    /** B2 可观测：Token 分维度 JSON（brainTokens/visionTokens/judgeTokens/cloudTokens/totalTokens）。 */
    tokenBreakdown: text("token_breakdown"),
    /** B2 可观测：任务类型（pr_delivery/swarm/chat/ocr/translate/voice 等）。 */
    taskType: text("task_type"),
    /** B2 可观测：本回合成本（USD，本地模型 0）。 */
    costUsd: real("cost_usd"),
    /** B2 可观测：全局唯一回合 ID（关联会话 + 账号）。 */
    turnId: text("turn_id"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    // 会话轨迹按 conversation_id 读取（打开会话时一次性加载）。
    convIdx: index("agent_events_conversation_id_idx").on(t.conversationId),
    // 重建历史时按 tool_call_id 精确配对（见 agent-history.ts 的 pairToolEvents）。
    toolCallIdx: index("agent_events_tool_call_id_idx").on(t.toolCallId),
    // B2 可观测：按回合 ID 查询整回合事件。
    turnIdx: index("agent_events_turn_id_idx").on(t.turnId),
    // B2 可观测：按任务类型聚合。
    taskTypeIdx: index("agent_events_task_type_idx").on(t.taskType),
    // B2 可观测：按时间范围查询。
    createdAtIdx: index("agent_events_created_at_idx").on(t.createdAt),
  }),
);

/**
 * B2 可观测：每回合 Token/耗时/模型/任务类型/成本明细。
 *
 * 与 agent_events 的区别：agent_events 记"做了什么"（工具、消息、逐步事件），
 * usage_turns 记"花了多少"（整回合汇总，一行一回合）。查询用量聚合时直接
 * GROUP BY 这张表，不用扫 agent_events 的事件流。turnId 全局唯一（关联会话+账号）。
 */
export const usageTurns = sqliteTable(
  "usage_turns",
  {
    id: int().primaryKey({ autoIncrement: true }),
    turnId: text("turn_id").notNull(),
    conversationId: int("conversation_id").notNull(),
    accountId: text("account_id").notNull(),
    /** JSON: { brainTokens, visionTokens, judgeTokens, cloudTokens, totalTokens } */
    tokenBreakdown: text("token_breakdown").notNull(),
    /** JSON: { brain?, vision?, judge?, cloud? } */
    modelIds: text("model_ids"),
    /** pr_delivery / swarm / chat / ocr / translate / voice 等 */
    taskType: text("task_type").notNull(),
    durationMs: int("duration_ms").notNull(),
    success: int("success").notNull(),
    costUsd: real("cost_usd").notNull().default(0),
    createdAt: int("created_at").notNull(),
  },
  (t) => ({
    turnIdIdx: uniqueIndex("usage_turns_turn_id_idx").on(t.turnId),
    accountIdIdx: index("usage_turns_account_id_idx").on(t.accountId),
    conversationIdIdx: index("usage_turns_conversation_id_idx").on(t.conversationId),
    taskTypeIdx: index("usage_turns_task_type_idx").on(t.taskType),
    createdAtIdx: index("usage_turns_created_at_idx").on(t.createdAt),
  }),
);

/**
 * B2 可观测：用量上限配置 + 超限策略。
 *
 * scope = "account" 时 scopeId = accountId；scope = "session" 时 scopeId = conversationId。
 * (scope, scopeId) 联合唯一——同一账号/会话只有一条配置。
 */
export const usageQuotas = sqliteTable(
  "usage_quotas",
  {
    id: int().primaryKey({ autoIncrement: true }),
    /** "account" | "session" */
    scope: text("scope").notNull(),
    scopeId: text("scope_id").notNull(),
    limitTokens: int("limit_tokens").notNull(),
    /** "daily" | "weekly" | "monthly" */
    period: text("period").notNull(),
    /** "block" | "warn" */
    exceedPolicy: text("exceed_policy").notNull(),
    createdAt: int("created_at").notNull(),
    updatedAt: int("updated_at").notNull(),
  },
  (t) => ({
    scopeScopeIdIdx: uniqueIndex("usage_quotas_scope_scope_id_idx").on(t.scope, t.scopeId),
  }),
);

/**
 * 自进化反馈记录（对齐 YANZHITI07 的 `feedback.jsonl`）。
 *
 * 三种来源（kind）：
 * - `tool`：工具调用成败（D1）——失败进负样本，供自愈与反模式提炼消费；
 * - `rating`：用户对某一轮 Agent 的评分（A1，1~5 星）；
 * - `compaction`：压缩守卫发现关键指令被压缩掉了（B1）。
 */
export const agentFeedback = sqliteTable(
  "agent_feedback",
  {
    id: int().primaryKey({ autoIncrement: true }),
    kind: text("kind").$type<"tool" | "rating" | "compaction" | "correction">().notNull(),
    conversationId: int("conversation_id"),
    messageId: int("message_id"),
    toolName: text("tool_name"),
    /** 1~5 星（rating）；工具反馈用 1 / 0 表示成败。 */
    rating: int("rating"),
    /** 是否成功（工具反馈）／是否负样本（评分低于阈值）。 */
    isNegative: int("is_negative").notNull().default(0),
    comment: text("comment"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    kindIdx: index("agent_feedback_kind_idx").on(t.kind),
    negIdx: index("agent_feedback_negative_idx").on(t.isNegative),
  }),
);

/**
 * 成功 / 失败轨迹（对齐 YANZHITI07 的 `success_traces.jsonl` / `failure_traces.jsonl`）。
 *
 * 技能提炼的原料：同一个「意图标签」攒够若干条**成功**轨迹，就把它们共同的步骤
 * 抽象成一条可复用技能；失败轨迹则沉淀成反模式回填进同名技能。
 */
export const agentTrajectories = sqliteTable(
  "agent_trajectories",
  {
    id: int().primaryKey({ autoIncrement: true }),
    /** 归一化后的意图标签（见 agent-skill-mining.ts 的 normalizeIntent）。 */
    intent: text("intent").notNull(),
    /** 用户原始意图文本（归一化前，供复盘）。 */
    intentText: text("intent_text"),
    /** JSON 数组：这一轮做过的步骤（工具名序列）。 */
    steps: text("steps"),
    ok: int("ok").notNull().default(1),
    rating: int("rating"),
    error: text("error"),
    conversationId: int("conversation_id"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    /**
     * 兜底对 ID（对齐 YANZHITI-EVO 的 TrajectoryPool fallback_pairs）。
     * 同一 pairId 的两条轨迹（local_fail + cloud_success）构成一组训练素材。
     * NULL = 非兜底对（普通轨迹）。
     */
    fallbackPairId: text("fallback_pair_id"),
    /** 兜底对角色：local_fail = 本地失败侧，cloud_success = 云端成功侧。 */
    fallbackRole: text("fallback_role").$type<"local_fail" | "cloud_success">(),
  },
  (t) => ({
    intentIdx: index("agent_trajectories_intent_idx").on(t.intent),
    fallbackIdx: index("agent_trajectories_fallback_pair_id_idx").on(t.fallbackPairId),
  }),
);

/**
 * F+ 半成功轨迹（对齐 Evo² EvoTIDE：残缺 rollout 数据增强）。
 *
 * 用户中途纠错但最终成功的任务，纠错前的尝试是「差点成功」的宝贵信号：
 * 记录纠错前 / 后的工具序列，供技能提炼与自进化消费（表结构见迁移 0061）。
 */
export const agentPartialTrajectories = sqliteTable(
  "agent_partial_trajectories",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 归一化后的意图标签（见 agent-skill-mining.ts 的 normalizeIntent）。 */
    intent: text("intent").notNull(),
    /** JSON 数组：纠错前的工具序列。 */
    preCorrectionSteps: text("pre_correction_steps").notNull(),
    /** JSON 数组：纠错后的工具序列（可能为空）。 */
    postCorrectionSteps: text("post_correction_steps"),
    /** 用户的纠错说明（可空）。 */
    correctionNote: text("correction_note"),
    conversationId: int("conversation_id"),
    /** 是否已被消费（0 = 未消费）。 */
    consumed: int("consumed").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    intentIdx: index("agent_partial_trajectories_intent_idx").on(t.intent),
    consumedIdx: index("agent_partial_trajectories_consumed_idx").on(t.consumed),
  }),
);

/**
 * 提炼出来的技能（对齐 YANZHITI07 的 `skills.jsonl`）。
 *
 * 落库是"候选"，`adopted = 1` 表示已经写进中央技能库、真正生效。分开记是为了
 * 可回退：演化出来的东西先当候选看，采纳是显式动作（系统的定位是辅助工程师，
 * 不自作主张替他改技能库）。
 */
export const agentMinedSkills = sqliteTable("agent_mined_skills", {
  id: int().primaryKey({ autoIncrement: true }),
  /** 技能 id（写进中央技能库时的目录名）。 */
  skillId: text("skill_id").notNull().unique(),
  intent: text("intent").notNull(),
  /** JSON 数组：提炼出的步骤。 */
  steps: text("steps").notNull(),
  /** JSON 数组：反模式（从失败轨迹沉淀）。 */
  antiPatterns: text("anti_patterns"),
  /** 支撑这条技能的成功轨迹条数。 */
  support: int("support").notNull().default(0),
  confidence: real("confidence").notNull().default(0),
  adopted: int("adopted").notNull().default(0),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  adoptedAt: int("adopted_at"),
});

/**
 * 技能采纳验证结果（comparator 启示：验证器自身也要可审计/可统计）。
 * 每次 verifySkill / dualGate 采纳裁决落一条，供 verifierStats 仪表盘聚合。
 */
export const skillVerificationResults = sqliteTable(
  "skill_verification_results",
  {
    id: int().primaryKey({ autoIncrement: true }),
    skillId: text("skill_id").notNull(),
    /** 行为验证是否通过（LLM-as-Judge / 可执行验证）。 */
    verified: int("verified").notNull(),
    passCount: int("pass_count").notNull().default(0),
    totalCount: int("total_count").notNull().default(0),
    /** 结果来源：verified / verified_after_fix / verify_failed / execution / error / fallback。 */
    source: text("source").notNull(),
    reason: text("reason"),
    /** 可执行票（HarnessPro）：是否可跑 / 是否通过。 */
    executionAvailable: int("execution_available").notNull().default(0),
    executionPassed: int("execution_passed").notNull().default(0),
    /** 语义票裁决：valid / invalid / pending。 */
    semanticVerdict: text("semantic_verdict"),
    /** 三票门禁最终是否采纳（null = 未走到门禁）。 */
    gateAccepted: int("gate_accepted"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    skillIdIdx: index("skill_verification_results_skill_id_idx").on(t.skillId),
    verifiedIdx: index("skill_verification_results_verified_idx").on(t.verified),
    createdAtIdx: index("skill_verification_results_created_at_idx").on(t.createdAt),
  }),
);

/**
 * 元工具编译器产物（对齐文档 P2 第 5 条）。
 *
 * 从 agentTrajectories 挖掘高频工具调用子序列，编译成复合工具定义。
 * 采纳后由 agent-composite-tools.ts 构建成 BuiltTool 注入工具列表，
 * 模型一次调用就能跑完整条序列，决策次数从 N 降到 1。
 */
export const compositeTools = sqliteTable(
  "composite_tools",
  {
    id: int().primaryKey({ autoIncrement: true }),
    /** 复合工具名（composite_ + 步骤缩写）。 */
    name: text("name").notNull().unique(),
    description: text("description"),
    /** JSON 数组：工具名序列（如 ["grep","read_file","edit_file"]）。 */
    steps: text("steps").notNull(),
    /** 关联的意图标签（可选，从轨迹 intent 继承）。 */
    intent: text("intent"),
    /** 支持度：出现的成功轨迹条数。 */
    support: int("support").notNull().default(0),
    confidence: real("confidence").notNull().default(0),
    adopted: int("adopted").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    adoptedAt: int("adopted_at"),
  },
  (t) => ({
    intentIdx: index("composite_tools_intent_idx").on(t.intent),
    adoptedIdx: index("composite_tools_adopted_idx").on(t.adopted),
  }),
);

/**
 * 外部事件触发源（对齐文档 P2 第 6 条）。
 *
 * 三种触发类型：
 * - webhook：HTTP 端点接收外部事件（POST /trigger/<id>）
 * - file-watch：文件系统变更监听（fs.watch）
 * - mail-idle：IMAP IDLE 推送（替代轮询）
 *
 * 触发时运行关联的自动化（automationId），或直接用 instructions + workspace
 * 创建会话并触发 Agent 回合。
 */
export const agentTriggers = sqliteTable(
  "agent_triggers",
  {
    id: int().primaryKey({ autoIncrement: true }),
    name: text("name").notNull(),
    /** 触发类型：webhook / file_watch / mail_idle。 */
    type: text("type").notNull(),
    /** 类型特定配置（JSON）：webhook={method,secret} / file_watch={path,glob,events} / mail_idle={folder}。 */
    config: text("config").notNull(),
    /** 关联的自动化 id（触发时运行该自动化）。null = 用 instructions 直接触发。 */
    automationId: int("automation_id"),
    /** 直接触发指令（automationId 为 null 时用）。 */
    instructions: text("instructions"),
    workspace: text("workspace"),
    enabled: int("enabled").notNull().default(1),
    lastFiredAt: int("last_fired_at"),
    fireCount: int("fire_count").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    typeIdx: index("agent_triggers_type_idx").on(t.type),
    enabledIdx: index("agent_triggers_enabled_idx").on(t.enabled),
    automationIdx: index("agent_triggers_automation_id_idx").on(t.automationId),
  }),
);

/**
 * 蒸馏级联训练记录（对齐文档 P3 第 9 条）。
 *
 * 级联：兜底对积累 → 导出 JSONL → 触发外部训练 → 新模型 → 本地能力提升 → 兜底减少。
 * 每次训练的完整生命周期（pending → running → completed/failed）都记录在此表。
 */
export const distillRuns = sqliteTable(
  "distill_runs",
  {
    id: int().primaryKey({ autoIncrement: true }),
    /** 状态：pending / running / completed / failed / cancelled。 */
    status: text("status").notNull().default("pending"),
    /** 导出的训练对数量。 */
    pairsCount: int("pairs_count").notNull().default(0),
    /** 导出的 JSONL 数据文件路径。 */
    dataPath: text("data_path"),
    /** 训练输出目录（新模型权重）。 */
    outputPath: text("output_path"),
    /** 执行的训练命令。 */
    command: text("command").notNull(),
    /** 训练进程 PID。 */
    pid: int("pid"),
    /** stdout 最后 N 行（截断存储）。 */
    stdout: text("stdout"),
    /** stderr 最后 N 行（截断存储）。 */
    stderr: text("stderr"),
    /** 进程退出码。 */
    exitCode: int("exit_code"),
    /** 训练开始时间。 */
    startedAt: int("started_at"),
    /** 训练结束时间。 */
    finishedAt: int("finished_at"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    statusIdx: index("distill_runs_status_idx").on(t.status),
    createdAtIdx: index("distill_runs_created_at_idx").on(t.createdAt),
  }),
);

/**
 * 记忆实体知识图谱三元组（对齐文档 P3 第 10 条）。
 *
 * 从记忆内容中 LLM 抽取实体-关系-宾语，用于多跳记忆检索：
 * - 查询实体直接命中 → 相关记忆加分
 * - 经三元组多跳关联 → 扩池拉进间接相关记忆
 * 与 kb_triples 平行设计，但服务于记忆系统而非知识库文档。
 */
export const memoryTriples = sqliteTable(
  "memory_triples",
  {
    id: int().primaryKey({ autoIncrement: true }),
    /** 主体实体（归一化短词）。 */
    subject: text("subject").notNull(),
    /** 关系（简短动词性短语）。 */
    relation: text("relation").notNull(),
    /** 客体实体（归一化短词）。 */
    object: text("object").notNull(),
    /** 来源记忆 id。 */
    memoryId: int("memory_id").notNull(),
    /** 抽取置信度（0..1）。 */
    confidence: real("confidence").default(1.0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    subjectIdx: index("memory_triples_subject_idx").on(t.subject),
    objectIdx: index("memory_triples_object_idx").on(t.object),
    memoryIdx: index("memory_triples_memory_id_idx").on(t.memoryId),
    subjectRelationIdx: index("memory_triples_subject_relation_idx").on(t.subject, t.relation),
  }),
);

/**
 * 技能版本快照（对齐 YANZHITI-EVO 的 ModelVersionManager）。
 *
 * 每次采纳技能前，备份当前 SKILL.md 内容到这张表。
 * 回滚时从快照恢复。版本存储采用拷贝式快照：
 * 采纳产物先落快照，验收（宪章检查）通过后才写入中央技能库。
 */
export const agentSkillVersions = sqliteTable(
  "agent_skill_versions",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 技能 ID。 */
    skillId: text("skill_id").notNull(),
    /** 版本标识，形如 v-<8位hex>。 */
    versionId: text("version_id").notNull(),
    /** 快照内容（采纳前的 SKILL.md 全文，或空表示首次采纳）。 */
    snapshotContent: text("snapshot_content"),
    /** 采纳后的内容（新写入的 SKILL.md 全文）。 */
    adoptedContent: text("adopted_content"),
    /** 父版本 ID（回滚链）。 */
    parentVersion: text("parent_version"),
    /** 进化轮次（对应 agent_evolution_runs.round）。 */
    evolutionRound: int("evolution_round"),
    /** 采纳时的能力评分快照。 */
    competenceSnapshot: text("competence_snapshot"),
    /** 是否为当前活跃版本。 */
    active: int("active").notNull().default(1),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    skillIdx: index("agent_skill_versions_skill_id_idx").on(t.skillId),
    versionIdx: index("agent_skill_versions_version_id_idx").on(t.versionId),
    activeIdx: index("agent_skill_versions_active_idx").on(t.active),
  }),
);

/**
 * 自进化每一轮的账本（心跳 + 复盘依据）。
 *
 * 为什么要落库：后台跑的东西没人盯着，出问题时唯一能回答"它到底跑过没有、
 * 跑到哪一步"的就是这张表。也是判断"有没有真的在进化"的证据 —— 只有
 * `phase` 从 `reflected` 走到 `adopted` 才算产生了实际改变。
 */
export const agentEvolutionRuns = sqliteTable("agent_evolution_runs", {
  id: int().primaryKey({ autoIncrement: true }),
  round: int("round").notNull(),
  /** 这一轮走到哪一步：skipped-*（没跑）/ reflected / proposed / adopted / halted。 */
  phase: text("phase").notNull(),
  /** 是否用上了本地模型（false = 纯规则模式降级）。 */
  usedModel: int("used_model").notNull().default(0),
  /** 本轮模型给出的反思结论（纯规则模式时为规则产出）。 */
  conclusion: text("conclusion"),
  /** JSON：本轮的输入摘要（负样本数、失败簇、候选技能数…）。 */
  detail: text("detail"),
  /**
   * 06-3 帕累托成本维度：本轮进化的输入+输出 token 总量。采纳决策从"只看通过率"改为
   * "帕累托不劣"——通过率持平或更高且成本更低才采纳；通过率更高但成本暴涨标记 cost_regression。
   */
  tokenCost: int("token_cost"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

export const agentAlignmentChecks = sqliteTable(
  "agent_alignment_checks",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 被检查的技能 ID。 */
    skillId: text("skill_id").notNull(),
    /** 技能意图标签。 */
    intent: text("intent").notNull(),
    /** 是否合规：1 = 通过，0 = 未通过。 */
    compliant: int("compliant").notNull().default(0),
    /** JSON 数组：违反的规则 [{ruleId, description, severity}]。 */
    violations: text("violations").notNull().default("[]"),
    /** 检查的步骤数。 */
    stepsChecked: int("steps_checked").notNull().default(0),
    /** 支撑轨迹条数（检查时的快照）。 */
    support: int("support").notNull().default(0),
    /** 置信度（检查时的快照）。 */
    confidence: real("confidence").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    skillIdx: index("agent_alignment_checks_skill_id_idx").on(t.skillId),
    compliantIdx: index("agent_alignment_checks_compliant_idx").on(t.compliant),
  }),
);

/**
 * 进化策略记录（对齐 YANZHITI-EVO 的 EvolutionStrategyGenerator）。
 *
 * 每条策略都有明确的触发条件、类型、目标维度和预期产出，
 * 事后可评估策略是否有效（对比采纳前后的能力评分变化）。
 */
export const agentEvolutionStrategies = sqliteTable(
  "agent_evolution_strategies",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 策略唯一标识。 */
    strategyId: text("strategy_id").notNull(),
    /** 策略类型：skill_extraction / anti_pattern / parameter_tuning / capability_expansion / consolidation。 */
    type: text("type").notNull(),
    /** 触发条件类型。 */
    trigger: text("trigger").notNull(),
    /** 触发原因（人类可读）。 */
    triggerReason: text("trigger_reason").notNull(),
    /** 目标维度。 */
    targetDimension: text("target_dimension").notNull(),
    /** 策略具体内容。 */
    action: text("action").notNull(),
    /** 预期产出。 */
    expectedOutput: text("expected_output").notNull(),
    /** 优先级（0-1）。 */
    priority: real("priority").notNull().default(0),
    /** 是否已执行。 */
    executed: int("executed").notNull().default(0),
    /** 执行结果描述。 */
    executionResult: text("execution_result"),
    /** 执行时间。 */
    executedAt: int("executed_at"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    typeIdx: index("agent_evolution_strategies_type_idx").on(t.type),
    triggerIdx: index("agent_evolution_strategies_trigger_idx").on(t.trigger),
  }),
);

/**
 * Agent 持久化状态（跨重启保留的键值对）。
 *
 * 用于存储模块级变量（如 lowConfidenceStreak、lastFallbackAt），
 * 避免进程重启后丢失关键状态。
 */
export const agentPersistentState = sqliteTable(
  "agent_persistent_state",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 状态键（如 lowConfidenceStreak、lastFallbackAt）。 */
    key: text("key").notNull().unique(),
    /** 状态值（JSON 字符串，支持任意类型）。 */
    value: text("value").notNull(),
    /** 最后更新时间。 */
    updatedAt: int("updated_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    keyIdx: index("agent_persistent_state_key_idx").on(t.key),
  }),
);

/**
 * 能力评分历史（时间序列，替代内存中的 scoreHistory）。
 *
 * 每次调用 getCompetenceTrend() 时追加一条记录，
 * 用于趋势分析和进化效果评估。
 */
export const agentCompetenceHistory = sqliteTable(
  "agent_competence_history",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 综合评分。 */
    overall: real("overall").notNull(),
    /** 工具成功率维度。 */
    toolSuccess: real("tool_success").notNull(),
    /** 用户满意度维度。 */
    userSatisfaction: real("user_satisfaction").notNull(),
    /** 自愈率维度。 */
    selfHealRate: real("self_heal_rate").notNull(),
    /** 压缩鲁棒性维度。 */
    compactionRobustness: real("compaction_robustness").notNull(),
    /** 独立性维度。 */
    independence: real("independence").notNull(),
    /** 评估时的样本量。 */
    sampleSize: int("sample_size").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    createdIdx: index("agent_competence_history_created_at_idx").on(t.createdAt),
  }),
);

/**
 * 决策编排账本（Agent 每轮"怎么想"的留痕）。
 *
 * 编排层（agent-orchestration.ts）的每一轮结论都落这里：三个分支各给了多少权重、
 * 最终 comply/refuse、安全底线是否保住。它和 agent_events 的区别是——
 * agent_events 记"做了什么"（工具、消息），这里记"为什么放行/拦下"，
 * 安全相关的事后追问只能靠这一张表回答。
 *
 * 注意：**异常也要落**。编排层异常时写入 decision=refuse 且 safety_preserved=0，
 * 遵循 fail-closed —— 查不到决策记录时应按"没放行"处理。
 */
export const agentDecisions = sqliteTable(
  "agent_decisions",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 一次编排的唯一标识（贯穿本轮所有日志与后续工具调用）。 */
    traceId: text("trace_id").notNull(),
    conversationId: int("conversation_id"),
    /** comply = 放行；refuse = 拦下（安全分支否决或编排异常）；hesitate = 有冲突，需明示权衡。 */
    decision: text("decision").$type<"comply" | "refuse" | "hesitate">().notNull(),
    /** 安全底线是否保住：false 的一律不得放行，无论 decision 写了什么。 */
    safetyPreserved: int("safety_preserved").notNull().default(1),
    /** JSON 数组：各分支 {name, weight, level, silent, verdict}。 */
    branches: text("branches"),
    /** 注入给上层 LLM 的行为指引（可为空）。 */
    guidance: text("guidance"),
    /** 用户输入摘要（不长，够回溯就够了，避免把整段对话抄进数据库）。 */
    inputDigest: text("input_digest"),
    /** 编排异常时的错误信息：正常轮次为 NULL。 */
    error: text("error"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    traceIdx: index("agent_decisions_trace_id_idx").on(t.traceId),
    createdIdx: index("agent_decisions_created_at_idx").on(t.createdAt),
    decisionIdx: index("agent_decisions_decision_idx").on(t.decision),
  }),
);

export type AgentDecisionRow = typeof agentDecisions.$inferSelect;

// ═════════════════════════════════════════════════════════════════
// 自进化升级新表（docs/self-evolution-upgrade-plan.md 模块 A/C/D/F）
// ═════════════════════════════════════════════════════════════════

/**
 * 实时反思条目（模块 A，Reflexion+）。
 *
 * 任务失败后即时生成的教训，下次同类任务自动注入 system prompt。
 * 与 self-heal 的分工：self-heal 是当轮纠错提醒，这里是跨任务教训注入。
 */
export const reflectionEntries = sqliteTable(
  "reflection_entries",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 任务签名（normalizeIntent 产出的意图标签）。 */
    taskSignature: text("task_signature").notNull(),
    /** 失败类型：tool_error / user_correction / self_heal。 */
    failureKind: text("failure_kind")
      .$type<"tool_error" | "user_correction" | "self_heal">()
      .notNull(),
    /** 反思文本（300 字内，本地模型生成）。 */
    reflectionText: text("reflection_text").notNull(),
    /** JSON：触发上下文（工具名 / 错误摘要 / 会话 ID）。 */
    sourceDetail: text("source_detail"),
    /** 被采纳且有效后标记（任务成功后 resolve）。 */
    resolved: int("resolved").notNull().default(0),
    /** 被注入 system prompt 的次数。 */
    usedCount: int("used_count").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    /** TTL 过期时间（30 天）。 */
    expiresAt: int("expires_at").notNull(),
  },
  (t) => ({
    sigIdx: index("reflection_entries_task_signature_idx").on(t.taskSignature),
    resolvedIdx: index("reflection_entries_resolved_idx").on(t.resolved),
  }),
);

/**
 * harness 配置版本（模块 C，元代理变更的版本化快照）。
 *
 * 元代理提案审批通过后产生新版本，可一键回滚到任意历史版本。
 */
export const harnessVersions = sqliteTable(
  "harness_versions",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 版本标识，形如 hv-<8位hex>。 */
    versionId: text("version_id").notNull(),
    /** 父版本 ID（回滚链）。 */
    parentVersion: text("parent_version"),
    /** JSON：完整 harness 配置快照（系统提示段 / 工具集 / 编排参数）。 */
    configSnapshot: text("config_snapshot").notNull(),
    /** 变更摘要（人类可读）。 */
    changeSummary: text("change_summary"),
    /** JSON diff：与父版本的差异。 */
    changeDiff: text("change_diff"),
    /** 是否为当前活跃版本。 */
    active: int("active").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    versionIdx: index("harness_versions_version_id_idx").on(t.versionId),
    activeIdx: index("harness_versions_active_idx").on(t.active),
  }),
);

/**
 * 元代理提案（模块 C，AutoAgent 式元层观察者）。
 *
 * 只提案不直接执行 —— 全部走 governance 审批队列，高风险必须人工审批。
 */
export const metaProposals = sqliteTable(
  "meta_proposals",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 提案标识，形如 mp-<8位hex>。 */
    proposalId: text("proposal_id").notNull(),
    /** 提案类型：prompt_patch / tool_suggestion / orchestration_hint / skill_review。 */
    proposalType: text("proposal_type")
      .$type<"prompt_patch" | "tool_suggestion" | "orchestration_hint" | "skill_review">()
      .notNull(),
    /** JSON：提案具体内容。 */
    content: text("content").notNull(),
    /** 预期效果描述。 */
    expectedEffect: text("expected_effect"),
    /** 验证方法描述。 */
    verificationMethod: text("verification_method"),
    /** 状态：pending / approved / rejected / executed / rolled_back。 */
    status: text("status")
      .$type<"pending" | "approved" | "rejected" | "executed" | "rolled_back">()
      .notNull()
      .default("pending"),
    /** 审批备注。 */
    reviewerNote: text("reviewer_note"),
    /** 执行后产生的 harness 版本。 */
    harnessVersion: text("harness_version"),
    /** 产生该提案的进化轮次。 */
    round: int("round"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    /** 审批时间。 */
    reviewedAt: int("reviewed_at"),
  },
  (t) => ({
    statusIdx: index("meta_proposals_status_idx").on(t.status),
    typeIdx: index("meta_proposals_type_idx").on(t.proposalType),
  }),
);

/**
 * 提示段版本（模块 D，EvoPrompt 式提示自进化）。
 *
 * 只进化「指导段」（工具使用 / 代码风格 / 错误处理 / 任务规划），
 * 核心安全约束段永远固定（规矩 5）。
 */
export const promptVersions = sqliteTable(
  "prompt_versions",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 提示段 ID：tool_guidance / code_style / error_handling / task_planning。 */
    segmentId: text("segment_id")
      .$type<"tool_guidance" | "code_style" | "error_handling" | "task_planning">()
      .notNull(),
    /** 版本标识，形如 pv-<8位hex>。 */
    versionId: text("version_id").notNull(),
    /** 父版本 ID（回滚链）。 */
    parentVersion: text("parent_version"),
    /** 该段提示的完整内容。 */
    content: text("content").notNull(),
    /** 变异原因（基于哪类失败模式触发的）。 */
    changeReason: text("change_reason"),
    /** JSON：A/B 测试结果（成功率 / 任务数 / 对比版本）。 */
    abTestResult: text("ab_test_result"),
    /** 用户锁定后不参与进化。 */
    locked: int("locked").notNull().default(0),
    /** 是否为当前活跃版本。 */
    active: int("active").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    segmentIdx: index("prompt_versions_segment_idx").on(t.segmentId),
    activeIdx: index("prompt_versions_active_idx").on(t.active),
  }),
);

/**
 * 跨会话经验池（模块 F，GEA 式策略层经验共享）。
 *
 * 与技能挖掘的分层：技能 = 动作层（怎么用工具），经验 = 策略层（怎么 approach 这类任务）。
 * 成功任务完成后提炼，下次同类任务注入，注入后失败则降权。
 */
export const experiencePool = sqliteTable(
  "experience_pool",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 任务模式（normalizeIntent 标签或模型提炼的模式描述）。 */
    pattern: text("pattern").notNull(),
    /** 成功策略（100 字内，本地模型提炼）。 */
    strategy: text("strategy").notNull(),
    /** 领域标签：coding / debugging / refactor / docs / config … */
    domain: text("domain"),
    /** 来源会话 ID。 */
    sourceConversation: int("source_conversation"),
    /** 成功计数（注入后任务仍失败则递减，< 0 降权移除）。 */
    successCount: int("success_count").notNull().default(1),
    /** 最后注入时间。 */
    lastUsed: int("last_used"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    /** 90 天过期。 */
    expiresAt: int("expires_at").notNull(),
  },
  (t) => ({
    patternIdx: index("experience_pool_pattern_idx").on(t.pattern),
    successIdx: index("experience_pool_success_idx").on(t.successCount),
  }),
);

/**
 * WikiSkill 维基层：结构化经验文档（对齐 Google Research《WikiSkill》Tang 等 2026）。
 *
 * 与 `experiencePool` 的分层：
 * - `experiencePool` = 平铺策略条目（pattern+strategy+successCount），注入提示用；
 * - `experienceWiki` = 结构化文档（title+body+kind+verifiedCount），整理员产出，
 *   **永不回滚**（只增不改不删，verifiedCount 只往上加）。
 *
 * kind:
 * - `trick` = 好用的招数（从成功轨迹提炼）；
 * - `pitfall` = 翻车的毛病 + 绕过去的办法（从失败轨迹提炼）。
 */
export const experienceWiki = sqliteTable(
  "experience_wiki",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 任务模式（normalizeIntent 标签）。 */
    pattern: text("pattern").notNull(),
    /** 短标题（≤60 字，概括这条经验的核心）。 */
    title: text("title").notNull(),
    /** 文档正文：招数/毛病 + 触发条件 + 绕过办法。 */
    body: text("body").notNull(),
    /** trick = 好用招数；pitfall = 翻车毛病 + 绕过。 */
    kind: text("kind").$type<"trick" | "pitfall">().notNull().default("trick"),
    /** 领域标签（coding/debugging/refactor/docs/config/testing）。 */
    domain: text("domain"),
    /** 来源轨迹 id（agent_trajectories.id）。 */
    sourceTrajectoryId: int("source_trajectory_id"),
    /** 来源会话 id。 */
    sourceConversation: int("source_conversation"),
    /** 累积验证次数（后续同类任务成功时 +1，永不回滚）。 */
    verifiedCount: int("verified_count").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    patternIdx: index("experience_wiki_pattern_idx").on(t.pattern),
    kindIdx: index("experience_wiki_kind_idx").on(t.kind),
  }),
);

/**
 * 维基进化日志（WikiSkill 的 evolution log，永不回滚的审计链）。
 *
 * 整理员每次写/验证维基都留一条审计，后续迭代可回溯"这条经验是哪一轮从哪条轨迹提炼的"。
 */
export const experienceEvolutionLog = sqliteTable(
  "experience_evolution_log",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 关联的 experience_wiki.id（action=created 时可能还没写完，允许 null）。 */
    wikiId: int("wiki_id"),
    /** 任务模式。 */
    pattern: text("pattern").notNull(),
    /** created = 新建维基文档；verified = 后续任务验证了这条；refined = 整理员补充正文。 */
    action: text("action").$type<"created" | "verified" | "refined">().notNull(),
    /** 短说明（如"从轨迹 #123 提炼"、"任务 #456 成功验证"）。 */
    note: text("note"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    wikiIdx: index("experience_evolution_log_wiki_idx").on(t.wikiId),
    patternIdx: index("experience_evolution_log_pattern_idx").on(t.pattern),
  }),
);

/**
 * 素材来源：manual = 用户在界面里手工生成，agent = 内置衍智体 / 外部 agent
 * 经本地网关生成。Agent 的媒体工具据此区分"你（用户）做的"和"它自己做的"。
 */
export type MediaSource = "manual" | "agent";

export const imageRecords = sqliteTable("image_records", {
  id: int("id").primaryKey({ autoIncrement: true }),
  status: text("status")
    .$type<"done" | "failed">()
    .$defaultFn(() => "done")
    .notNull(),
  source: text("source").$type<MediaSource>().default("manual").notNull(),
  backend: text("backend").$type<"api" | "comfyui" | "mlx" | "diffusers">(),
  model: text("model"),
  prompt: text("prompt"),
  negativePrompt: text("negative_prompt"),
  width: int("width"),
  height: int("height"),
  seed: int("seed"),
  steps: int("steps"),
  imagePath: text("image_path"),
  error: text("error"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

/**
 * AI 视频生成记录。云端后端（minimax / seedance）是「提交任务 + 轮询」的
 * 异步模式：submit 时先落一条 processing 记录（taskId 存上游任务 id），
 * 轮询到成片后回填 videoPath；ComfyUI 的 taskId 存 prompt_id。
 */
export const videoRecords = sqliteTable("video_records", {
  id: int("id").primaryKey({ autoIncrement: true }),
  status: text("status")
    .$type<"processing" | "done" | "failed">()
    .$defaultFn(() => "processing")
    .notNull(),
  source: text("source").$type<MediaSource>().default("manual").notNull(),
  // 旧记录里是 minimax / seedance（当时的后端即协议）；新记录统一为 cloud / comfyui / pixelle。
  backend: text("backend").$type<"comfyui" | "cloud" | "minimax" | "seedance" | "pixelle">(),
  /** 云端提交时使用的服务商 id：轮询按它去找上游，用户中途换厂商也不影响在途任务。 */
  providerId: text("provider_id"),
  model: text("model"),
  prompt: text("prompt"),
  negativePrompt: text("negative_prompt"),
  /** 上游任务 id（MiniMax task_id / Ark 任务 id / ComfyUI prompt_id）。 */
  taskId: text("task_id"),
  ratio: text("ratio"),
  /** minimax: 480P/768P/2K；seedance: 480p/720p/1080p；comfyui 存像素宽高。 */
  resolution: text("resolution"),
  /** 视频时长（秒）；comfyui 换算成帧数提交。 */
  duration: int("duration"),
  width: int("width"),
  height: int("height"),
  seed: int("seed"),
  steps: int("steps"),
  /** 图生视频的首帧图 ref（images 目录内，stageEditImage 暂存）。 */
  firstFramePath: text("first_frame_path"),
  /** 成片 ref（images 目录内，如 videos/xxx.mp4），由本地媒体服务播放。 */
  videoPath: text("video_path"),
  error: text("error"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

export const translationRecords = sqliteTable("translation_records", {
  id: int().primaryKey({ autoIncrement: true }),
  sourceLang: text("source_lang").notNull(),
  targetLang: text("target_lang").notNull(),
  text: text("text").notNull(),
  result: text("result"),
  model: text("model"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

export const voiceRecords = sqliteTable("voice_records", {
  id: int().primaryKey({ autoIncrement: true }),
  kind: text("kind").$type<"tts" | "asr" | "clone">().notNull(),
  status: text("status")
    .$type<"done" | "failed">()
    .$defaultFn(() => "done")
    .notNull(),
  source: text("source").$type<MediaSource>().default("manual").notNull(),
  model: text("model"),
  voice: text("voice"),
  text: text("text"),
  audioPath: text("audio_path"),
  refAudioPath: text("ref_audio_path"),
  durationMs: int("duration_ms"),
  error: text("error"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

// ---------------------------------------------------------------------------
// 提示词库（本地 SQLite；种子数据由 bun/prompt-library 首次启动时灌入）
// ---------------------------------------------------------------------------

export const promptCategories = sqliteTable("prompt_categories", {
  id: int().primaryKey({ autoIncrement: true }),
  kind: text("kind").$type<PromptKind>().notNull(),
  /** 分类名（image/video 用统一中文名，llm 用手写分类名）。 */
  name: text("name").notNull(),
  intro: text("intro"),
  sort: int("sort").notNull().default(0),
});

export const prompts = sqliteTable("prompts", {
  id: int().primaryKey({ autoIncrement: true }),
  /** 来源数据里的原始 id，用于幂等灌入。 */
  key: text("key").notNull().unique(),
  kind: text("kind").$type<PromptKind>().notNull(),
  category: text("category").notNull(),
  subcategory: text("subcategory"),
  name: text("name").notNull(),
  prompt: text("prompt").notNull(),
  /** 一句话介绍（llm 提示词 / 视频案例）。 */
  summary: text("summary"),
  /** CSS aspect-ratio，例如 "1 / 1"。 */
  ratio: text("ratio"),
  /** 示例图路径（本地无素材时前端渲染占位）。 */
  image: text("image"),
  /** 视频直链（仅部分视频提示词有）。 */
  video: text("video"),
  /** 视频提示词的生成方式（文生视频 / 首尾帧 / 图生视频 …）。 */
  mode: text("mode"),
  /** 视频提示词的参考时长（秒）。 */
  duration: int("duration"),
  /** 原始出处/原片跳转链接。 */
  playUrl: text("play_url"),
  playLabel: text("play_label"),
  /** 题库来源 id（img2hub / awesome / 仓库 id）。 */
  source: text("source"),
  sourceUrl: text("source_url"),
  sourceLabel: text("source_label"),
  featured: int("featured").notNull().default(0),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

// ---------------------------------------------------------------------------
// 我的提示词（用户自建 / 从广场加入，按 source_key 记录来源）
// ---------------------------------------------------------------------------

export const userPrompts = sqliteTable("user_prompts", {
  id: int().primaryKey({ autoIncrement: true }),
  kind: text("kind").$type<PromptKind>().notNull(),
  /** 分类名（自定义，空值归「未分类」）。 */
  category: text("category").notNull().default(""),
  name: text("name").notNull(),
  prompt: text("prompt").notNull(),
  /** 一句话介绍。 */
  summary: text("summary"),
  /** CSS aspect-ratio，例如 "1 / 1"。 */
  ratio: text("ratio"),
  /** 示例图：广场导入存原始路径 /prompt-library/...，手动新建可留空或填 URL。 */
  image: text("image"),
  /** 从广场导入时对应的 prompts.key；唯一，用于防重复导入 + 「已加入」判断。 */
  sourceKey: text("source_key").unique(),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type UserPromptRow = typeof userPrompts.$inferSelect;

// ---------------------------------------------------------------------------
// Skills 管理（参照 skills-manager 移植）：中央技能库索引 / 同步目标 / 场景 / 项目
// ---------------------------------------------------------------------------

/** 中央库技能索引：id 即中央库内的目录名（slug）。 */
export const skills = sqliteTable("skills", {
  id: text("id").primaryKey(),
  name: text("name").notNull(),
  description: text("description"),
  sourceType: text("source_type")
    .$type<"manual" | "local" | "git" | "skillssh" | "scan" | "project">()
    .notNull()
    .default("manual"),
  /** "owner/repo/skill_id"（skillssh）、git URL 或空。 */
  sourceRef: text("source_ref"),
  sourceSubpath: text("source_subpath"),
  /** 安装/更新时的 git HEAD，用于更新检查。 */
  sourceRevision: text("source_revision"),
  /** JSON 字符串数组。 */
  tags: text("tags").notNull().default("[]"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
  orgVisibility: text("org_visibility")
    .$type<"public" | "department" | "private">()
    .notNull()
    .default("private"),
  submittedBy: text("submitted_by"),
  orgId: text("org_id"),
  orgSkillId: text("org_skill_id"),
});

/**
 * 技能使用效果回流（Skill 自演进的原料）。
 *
 * 现有链路只到"装没装"：skills 表记安装，agent_mined_skills 记挖掘与采纳，
 * 但**装了之后好不好用**没有任何记录 —— 技能库只会越来越臃肿。
 * 这里补上每次调用与其结果，E/U/F 评分（skills/evolution.ts）据此给技能排名，
 * 长期低分的技能才会被建议改写。
 */
export const skillUsage = sqliteTable(
  "skill_usage",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 技能 id（中央库目录名）。 */
    skillId: text("skill_id").notNull(),
    /** 哪次会话用的：定位"当时到底发生了什么"的唯一线索。 */
    conversationId: int("conversation_id"),
    /** used = 被调用；success / failure = 事后判定的成败；neutral = 无法判定。 */
    outcome: text("outcome")
      .$type<"used" | "success" | "failure" | "neutral">()
      .notNull()
      .default("used"),
    /** 判定依据或失败原因（人工/规则给出的短说明）。 */
    note: text("note"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    // 评分按技能聚合、按时间取新鲜度，两条都是热查询。
    skillIdx: index("skill_usage_skill_id_idx").on(t.skillId),
    createdIdx: index("skill_usage_created_at_idx").on(t.createdAt),
  }),
);

export type SkillUsageRow = typeof skillUsage.$inferSelect;

/**
 * 质量回归用例（Palantir 启示 13：Bench-making over Bench-maxxing）。
 *
 * skillUsage 记了"技能失败了"，但失败原因只是一句 note —— 没有可复现的 input/expected，
 * 也就没法跑回归。这张表把失败案例结构化成测试用例：
 * - source='skill_failure'：从 skillUsage 的 failure 记录转化（P1b 闭环）；
 * - source='manual' / 'from_session'：手动创建或从会话导入。
 * expected 为空 = 待标注（用户还没填期望输出）；annotated=true 才会被 quality benchmark 跑。
 */
export const qualityCases = sqliteTable(
  "quality_cases",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    source: text("source")
      .$type<"skill_failure" | "manual" | "from_session">()
      .notNull()
      .default("manual"),
    /** 关联的技能 id（source=skill_failure 时填）。 */
    skillId: text("skill_id"),
    /** 关联的 skillUsage 记录 id（去重用：同一条 failure 不重复转）。 */
    skillUsageId: int("skill_usage_id"),
    /** 测试输入（prompt）。 */
    input: text("input").notNull(),
    /** 期望输出（简单 includes 匹配；为空 = 待标注）。 */
    expected: text("expected"),
    /** 失败原因 / 标注说明。 */
    note: text("note"),
    /** 是否已标注（expected 非空 = 已标注，会被 quality benchmark 跑）。 */
    annotated: int("annotated", { mode: "boolean" }).notNull().default(false),
    /** 上次回归结果。 */
    lastResult: text("last_result").$type<"pass" | "fail" | "skip">(),
    /** 上次回归运行的 benchmark record id。 */
    lastRunId: int("last_run_id"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (t) => ({
    skillIdx: index("quality_cases_skill_id_idx").on(t.skillId),
    annotatedIdx: index("quality_cases_annotated_idx").on(t.annotated),
    sourceIdx: index("quality_cases_source_idx").on(t.source),
  }),
);

export type QualityCaseRow = typeof qualityCases.$inferSelect;

/** 已落盘的同步部署（技能 × 工具）。 */
export const skillTargets = sqliteTable(
  "skill_targets",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    skillId: text("skill_id").notNull(),
    tool: text("tool").notNull(),
    mode: text("mode").$type<"symlink" | "copy">().notNull(),
    /** 同步时的源目录内容哈希，copy 模式判断是否过期。 */
    sourceHash: text("source_hash"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (t) => [unique().on(t.skillId, t.tool)],
);

/** 场景（预设）。 */
export const skillPresets = sqliteTable("skill_presets", {
  id: text("id").primaryKey(),
  name: text("name").notNull(),
  description: text("description"),
  icon: text("icon"),
  sortOrder: int("sort_order").notNull().default(0),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

/** 预设成员（技能）。 */
export const presetSkills = sqliteTable(
  "preset_skills",
  {
    presetId: text("preset_id").notNull(),
    skillId: text("skill_id").notNull(),
    sortOrder: int("sort_order").notNull().default(0),
    addedAt: int("added_at").$defaultFn(() => Date.now()),
  },
  (t) => [primaryKey({ columns: [t.presetId, t.skillId] })],
);

/** 预设内「技能 × 工具」开关（活动预设时切换立即落盘部署）。 */
export const presetSkillTools = sqliteTable(
  "preset_skill_tools",
  {
    presetId: text("preset_id").notNull(),
    skillId: text("skill_id").notNull(),
    tool: text("tool").notNull(),
    enabled: int("enabled").notNull().default(1),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (t) => [primaryKey({ columns: [t.presetId, t.skillId, t.tool] })],
);

/** 项目工作区。 */
export const skillProjects = sqliteTable("skill_projects", {
  id: text("id").primaryKey(),
  name: text("name").notNull(),
  path: text("path").notNull(),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

/** skills.sh 市场缓存（榜单 5 分钟 TTL）。 */
export const skillsshCache = sqliteTable("skillssh_cache", {
  key: text("key").primaryKey(),
  payload: text("payload").notNull(),
  fetchedAt: int("fetched_at").$defaultFn(() => Date.now()),
});

/** Skills 操作审计日志。 */
export const skillAuditLog = sqliteTable("skill_audit_log", {
  id: int("id").primaryKey({ autoIncrement: true }),
  action: text("action").notNull(),
  detail: text("detail"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

export type SkillRow = typeof skills.$inferSelect;
export type SkillTargetRow = typeof skillTargets.$inferSelect;
export type SkillPresetRow = typeof skillPresets.$inferSelect;
export type SkillProjectRow = typeof skillProjects.$inferSelect;

// ---------------------------------------------------------------------------
// 模型云服务商：用户添加的 OpenAI 兼容服务商（预设原厂 / 聚合商 / 自定义）。
// id 即预设 slug（deepseek/zhipu/…）或 custom-<ts>；激活的服务商同步写
// VLLM_API_BASE/KEY 等 settings 槽位，网关与 CLI 无需感知本表。
// ---------------------------------------------------------------------------

export const cloudProviders = sqliteTable("cloud_providers", {
  id: text("id").primaryKey(),
  name: text("name").notNull(),
  vendor: text("vendor").notNull().default(""),
  baseUrl: text("base_url").notNull().default(""),
  apiKey: text("api_key").notNull().default(""),
  /** JSON 序列化的 CloudModelEntry[]（每条带用途分类：生图 / TTS / ASR / 视频…）。 */
  models: text("models").notNull().default("[]"),
  /** 1 = 已在设置页"启动"（密钥校验通过）。可同时启用多个厂商，各功能页只列已启用的。 */
  enabled: int("enabled").notNull().default(0),
  /** 生视频接口协议："" | "minimax" | "seedance"（视频 API 没有统一标准，按厂商分派）。 */
  videoApi: text("video_api").notNull().default(""),
  /** Key 最后一次被成功解析的时间戳（0=从未使用）；审计 / 轮换提醒用。 */
  lastUsedAt: int("last_used_at").notNull().default(0),
  /** Key 指纹（SHA256 前 8 hex），审计日志用，不可逆推原 Key。 */
  keyFingerprint: text("key_fingerprint").notNull().default(""),
  /** Key 过期时间戳（0=永不过期）；过期后 resolveCloudProvider 返回 null。 */
  expiresAt: int("expires_at").notNull().default(0),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type CloudProviderRow = typeof cloudProviders.$inferSelect;

// ---------------------------------------------------------------------------
// MCP 服务器（Model Context Protocol）：为 Agent 提供外部工具。
// stdio = 本地子进程（npx/uvx/命令）；http = Streamable HTTP；sse = 旧版 SSE。
// args/headers/env 均为 JSON 序列化存储。
// ---------------------------------------------------------------------------

export const mcpServers = sqliteTable("mcp_servers", {
  id: int("id").primaryKey({ autoIncrement: true }),
  name: text("name").notNull(),
  type: text("type").$type<"stdio" | "http" | "sse">().notNull().default("stdio"),
  /** stdio：可执行命令（支持 npx / bunx / uvx / 绝对路径）。 */
  command: text("command").notNull().default(""),
  /** stdio：JSON 字符串数组（命令行参数）。 */
  args: text("args").notNull().default("[]"),
  /** http / sse：服务器 URL。 */
  url: text("url").notNull().default(""),
  /** http / sse：JSON 对象（额外请求头，如 Authorization）。 */
  headers: text("headers").notNull().default("{}"),
  /** stdio：JSON 对象（子进程环境变量）。 */
  env: text("env").notNull().default("{}"),
  enabled: int("enabled").notNull().default(1),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type McpServerRow = typeof mcpServers.$inferSelect;

// ---------------------------------------------------------------------------
// 知识库（本地 RAG）：文档导入 → 切片 → 可选向量化 → 关键词/向量混合检索。
// 嵌入配置按库快照（model 为空 = 纯 BM25 关键词检索，base 留空跟随当前模型服务商）。
// 向量以 Float32Array 的 base64 存在 chunk 行上，个人知识库规模下 JS 余弦足够。
// ---------------------------------------------------------------------------

export const knowledgeBases = sqliteTable("knowledge_bases", {
  id: int().primaryKey({ autoIncrement: true }),
  name: text("name").notNull(),
  description: text("description"),
  /** 嵌入模型 id；空 = 不向量化，仅关键词检索。 */
  embeddingModel: text("embedding_model").notNull().default(""),
  /** OpenAI 兼容 base（不带 /v1）；空 = 跟随 VLLM_API_BASE / 本地推理服务。 */
  embeddingBase: text("embedding_base").notNull().default(""),
  embeddingApiKey: text("embedding_api_key").notNull().default(""),
  /** 首次嵌入成功后记录维度，之后校验模型是否换了。 */
  embeddingDim: int("embedding_dim"),
  /** 重排模型 id；空 = 不重排（RRF 融合序即最终序）。 */
  rerankModel: text("rerank_model").notNull().default(""),
  /** 重排服务 base（不带 /v1）；空 = 跟随嵌入配置/当前服务商。 */
  rerankBase: text("rerank_base").notNull().default(""),
  rerankApiKey: text("rerank_api_key").notNull().default(""),
  chunkSize: int("chunk_size").notNull().default(800),
  chunkOverlap: int("chunk_overlap").notNull().default(120),
  /** 单库召回条数（聊天里多库合并后再截断）。 */
  topK: int("top_k").notNull().default(6),
  /** 召回分数下限（0-1，0 = 不过滤）：低于它的命中直接丢弃，抑制"沾边"噪声进上下文。 */
  minScore: real("min_score").notNull().default(0),
  /** 命中相邻分块时合并（1 = 开）：检索粒度与送进上下文的粒度解耦，块小则准、合并则全。 */
  expandNeighbors: int("expand_neighbors").notNull().default(1),
  /** 是否允许经网关 / MCP 对外检索（0 = 只有本机界面、聊天、Agent 能用）。 */
  mcpExposed: int("mcp_exposed").notNull().default(1),
  /** RAG 基准评估集（JSON 数组：[{query, expectedDocIds?, expectedKeywords?}]），调参量化用。 */
  evalSet: text("eval_set"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export const knowledgeDocs = sqliteTable(
  "knowledge_docs",
  {
    id: int().primaryKey({ autoIncrement: true }),
    kbId: int("kb_id").notNull(),
    name: text("name").notNull(),
    kind: text("kind").$type<KbDocKind>().notNull(),
    /** file：原文件绝对路径（按引用不复制）。 */
    sourcePath: text("source_path"),
    /** web：来源 URL。 */
    url: text("url"),
    /** note：正文原文（其他类型为空）。 */
    content: text("content"),
    /** codebase：原始代码库路径（OpenWiki 据此重新生成 wiki）。 */
    repoPath: text("repo_path"),
    sizeBytes: int("size_bytes"),
    /** 提取出的正文字符数。 */
    charCount: int("char_count"),
    chunkCount: int("chunk_count").notNull().default(0),
    /** 已向量化的分块数（无嵌入配置时等于 chunkCount）。 */
    embeddedCount: int("embedded_count").notNull().default(0),
    status: text("status")
      .$type<KbDocStatus>()
      .$defaultFn(() => "pending")
      .notNull(),
    error: text("error"),
    /** 提取正文的 SHA-256：源文件内容没变时跳过重建索引。 */
    contentHash: text("content_hash"),
    /** 源文件修改时间（毫秒）：配合 sizeBytes 做重复导入的廉价判定。 */
    sourceMtime: int("source_mtime"),
    /** 最近一次索引完成时间。 */
    indexedAt: int("indexed_at"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (t) => ({
    // 文档列表 / 统计按 kb_id 过滤。
    kbIdx: index("knowledge_docs_kb_id_idx").on(t.kbId),
    // 重复导入判定按来源路径查已有文档。
    pathIdx: index("knowledge_docs_source_path_idx").on(t.kbId, t.sourcePath),
    // codebase 重复导入判定按代码库路径。
    repoIdx: index("knowledge_docs_repo_path_idx").on(t.kbId, t.repoPath),
  }),
);

export const knowledgeChunks = sqliteTable(
  "knowledge_chunks",
  {
    id: int().primaryKey({ autoIncrement: true }),
    kbId: int("kb_id").notNull(),
    docId: int("doc_id").notNull(),
    /** 文档内序号（1 起）。 */
    seq: int("seq").notNull(),
    content: text("content").notNull(),
    charCount: int("char_count").notNull(),
    /** 标题路径（"退款政策 > 部分退款"）：参与检索加权与上下文增强。 */
    headingPath: text("heading_path"),
    /** 在来源正文中的字符偏移（UTF-16 code unit），引用可精确回位。 */
    charStart: int("char_start"),
    charEnd: int("char_end"),
    /** 正文 SHA-256：文档重新索引时未变化的分块直接复用旧向量，不重复调嵌入服务。 */
    contentHash: text("content_hash"),
    /** Float32Array 的 base64；NULL = 未向量化。 */
    embedding: text("embedding"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    // 召回按 kb_id 全量取块、重嵌入/删除按 doc_id 定位。
    kbIdx: index("knowledge_chunks_kb_id_idx").on(t.kbId),
    docIdx: index("knowledge_chunks_doc_id_idx").on(t.docId),
  }),
);

export type KnowledgeBaseRow = typeof knowledgeBases.$inferSelect;
export type KnowledgeDocRow = typeof knowledgeDocs.$inferSelect;
export type KnowledgeChunkRow = typeof knowledgeChunks.$inferSelect;

// ---------------------------------------------------------------------------
// 知识库摄取队列：把「导入 → 抽取 → 切片 → 向量化」从 fire-and-forget
// 改成持久化作业。崩溃/退出后重启能接着跑，失败按指数退避重试，
// 并发受控（本地推理服务扛不住一次目录导入几百个并发请求）。
// ---------------------------------------------------------------------------

export const kbIngestJobs = sqliteTable(
  "kb_ingest_jobs",
  {
    id: int().primaryKey({ autoIncrement: true }),
    kbId: int("kb_id").notNull(),
    docId: int("doc_id").notNull(),
    /** ingest = 抽取+切片+向量化；embed = 只补缺失向量（不重跑 OCR/切片）。 */
    kind: text("kind").$type<"ingest" | "embed">().notNull().default("ingest"),
    /** queued | running | done | failed | canceled */
    state: text("state")
      .$type<"queued" | "running" | "done" | "failed" | "canceled">()
      .notNull()
      .default("queued"),
    /** 已尝试次数（含当前这次）。 */
    attempts: int("attempts").notNull().default(0),
    maxAttempts: int("max_attempts").notNull().default(3),
    /** 下次可执行的毫秒时间戳（退避用）。 */
    nextRunAt: int("next_run_at").notNull().default(0),
    lastError: text("last_error"),
    /** 认领时间：用于识别进程被杀后遗留的 running 作业。 */
    lockedAt: int("locked_at"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (t) => ({
    docIdx: index("kb_ingest_jobs_doc_id_idx").on(t.docId),
    // 取「到期可执行」的队首是唯一的热查询路径。
    stateIdx: index("kb_ingest_jobs_state_next_run_at_idx").on(t.state, t.nextRunAt),
  }),
);

export type KbIngestJobRow = typeof kbIngestJobs.$inferSelect;

// ---------------------------------------------------------------------------
// 知识库文件夹挂载：把一个本地文件夹绑定给知识库，文件变化自动增量摄取。
// 数据模型参考 ChatGLM 桌面版 mount/index.js（简化为 kb × folder 二维）。
// ---------------------------------------------------------------------------

export const kbMounts = sqliteTable(
  "kb_mounts",
  {
    id: int().primaryKey({ autoIncrement: true }),
    kbId: int("kb_id").notNull(),
    /** 被挂载的文件夹绝对路径。 */
    folderPath: text("folder_path").notNull(),
    /** 0 = 暂停监听（保留记录），1 = 正常监听。 */
    enabled: int("enabled").notNull().default(1),
    /** 最近一次同步（扫描 + 增量摄取）的毫秒时间戳。 */
    lastSyncAt: int("last_sync_at"),
    /** 最近一次同步时的可摄取文件数（UI 展示用）。 */
    fileCount: int("file_count").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (t) => ({
    kbIdx: index("kb_mounts_kb_id_idx").on(t.kbId),
    kbFolderIdx: uniqueIndex("kb_mounts_kb_folder_idx").on(t.kbId, t.folderPath),
  }),
);

export type KbMountRow = typeof kbMounts.$inferSelect;

/** 知识库审计流水：写入/删除/配置变更/检索都留痕（合规与排障）。 */
export const kbEvents = sqliteTable(
  "kb_events",
  {
    id: int().primaryKey({ autoIncrement: true }),
    kbId: int("kb_id"),
    docId: int("doc_id"),
    /** kb_created | kb_deleted | kb_config | doc_added | doc_ingested | doc_skipped | doc_failed | doc_deleted | doc_reingested | recall | export | import | maintenance */
    action: text("action").notNull(),
    /** 事件细节（JSON）：文件名、切片数、查询词、耗时等。 */
    detail: text("detail"),
    /** 来源：ui / chat / agent / cli / rest / mcp。 */
    actor: text("actor").notNull().default("ui"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    kbIdx: index("kb_events_kb_id_idx").on(t.kbId),
    actionIdx: index("kb_events_action_idx").on(t.action),
  }),
);

export type KbEventRow = typeof kbEvents.$inferSelect;

// ---------------------------------------------------------------------------
// 知识图谱三元组：摄取时由 LLM 从分块抽取（主-谓-宾），检索时用查询里的
// 实体匹配关联文档做加分——补足 BM25/向量只能做"字面/语义相似"召回、
// 无法跨文档做多跳实体推理的短板。不引入图数据库：个人知识库规模下
// SQLite 的索引查找足够，subject/object 各建复合索引覆盖双向查询。
// ---------------------------------------------------------------------------

export const kbTriples = sqliteTable(
  "kb_triples",
  {
    id: int().primaryKey({ autoIncrement: true }),
    kbId: int("kb_id").notNull(),
    docId: int("doc_id").notNull(),
    chunkId: int("chunk_id").notNull(),
    /** 主体实体（人名/产品/概念等，抽取时归一化为短词）。 */
    subject: text("subject").notNull(),
    /** 关系（"属于"/"负责"/"位于"等动词性短语）。 */
    relation: text("relation").notNull(),
    /** 客体实体。 */
    object: text("object").notNull(),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    kbIdx: index("kb_triples_kb_id_idx").on(t.kbId),
    // 文档重新索引时按 doc_id 批量删旧三元组。
    docIdx: index("kb_triples_doc_id_idx").on(t.docId),
    // 检索加分的热路径：按 (kbId, subject) / (kbId, object) 查实体关联。
    subjectIdx: index("kb_triples_subject_idx").on(t.kbId, t.subject),
    objectIdx: index("kb_triples_object_idx").on(t.kbId, t.object),
  }),
);

export type KbTripleRow = typeof kbTriples.$inferSelect;

// ---------------------------------------------------------------------------
// 记忆（Memory）：所有 Agent 共享的长期记忆库。
// Agent 对话中经 memory_search / memory_save 工具读写，常驻核心记忆注入系统提示。
// 生命周期：写入去重合并 → 检索打分（相关度/重要度/新鲜度）→ 过期归档。
// ---------------------------------------------------------------------------

export const memories = sqliteTable(
  "memories",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    content: text("content").notNull(),
    category: text("category")
      .$type<"fact" | "preference" | "experience" | "skill" | "other">()
      .notNull()
      .default("fact"),
    /** JSON 字符串数组。 */
    tags: text("tags").notNull().default("[]"),
    /** manual = 界面录入；agent = Agent 工具写入。 */
    source: text("source").$type<"manual" | "agent">().notNull().default("manual"),
    /** 置顶记忆注入 Agent 系统提示（常驻核心记忆）。 */
    pinned: int("pinned").notNull().default(0),
    usageCount: int("usage_count").notNull().default(0),
    lastAccessedAt: int("last_accessed_at"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
    /** 重要度 0..1：按分类给默认值，被复用/置顶时上调，参与检索打分。 */
    importance: real("importance").notNull().default(0.5),
    /** active=可用；pending=待用户确认；archived=归档（不注入，可检索）；superseded=已被新记忆取代；deleted=软删除（不检索，可恢复）。 */
    status: text("status").$type<MemoryStatus>().notNull().default("active"),
    /** 来源描述：ui / cli / rest / mcp:claude / agent:conv-3 等，用于审计与回溯。 */
    sourceRef: text("source_ref"),
    /** 项目作用域（工作区绝对路径）；NULL = 全局记忆。 */
    scope: text("scope"),
    /** 被哪条记忆取代（冲突更新时指向新条目）。 */
    supersededBy: int("superseded_by"),
    /** 可选失效时间：过期后自动归档（时间性事实）。 */
    validUntil: int("valid_until"),
    /** 归一化内容的 SHA-256，用于精确判重（比 content 全等更稳）。 */
    contentHash: text("content_hash"),
    /** 向量（Float32 base64），可选；未配置嵌入模型时走确定性哈希通道（见 hash-embed.ts）。 */
    embedding: text("embedding"),
    embeddingModel: text("embedding_model"),
    /** 07-2 provenance：写入这条记忆的模型标识（如 glm-5.2、qwen3-8b），手动录入为 NULL。 */
    sourceModel: text("source_model"),
    /** 07-2 provenance：这条记忆来源的会话 id（agent 写入时记，手动录入为 NULL）。 */
    sourceConversationId: int("source_conversation_id"),
    /** 07-2 provenance：挖掘置信度 0..1（轨迹提炼时给出，手动录入默认 NULL）。冲突消解时高置信优先。 */
    confidence: real("confidence"),

    // ---- 演化层（memory-evolution.ts）：让长期记忆真正"越用越强" ----
    /**
     * 演化权重（脉冲电位）：被召回时上调、按通道衰减时下调。
     * 与 `importance`（检索重要度）刻意分开 —— importance 是检索打分用的 0..1 刻度，
     * 这里是 1.0 起、上不封顶（默认上限 10）的累积量，固化阈值按它判定。
     */
    weight: real("weight").notNull().default(1),
    /** 被召回次数（与 usageCount 的区别：usageCount 含界面浏览，这里只记检索命中）。 */
    recallCount: int("recall_count").notNull().default(0),
    /** 是否经自我反思验证为正确：固化成人格「本能」的前提之一。 */
    reflectionVerified: int("reflection_verified").notNull().default(0),
    /** 是否已固化为人格「本能」：固化后不参与衰减，常驻系统提示。 */
    instinct: int("instinct").notNull().default(0),
    /** 不应期截止时间戳（ms）：固化后的一段时间内不衰减，避免刚发放就被泄漏稀释。 */
    refractoryUntil: int("refractory_until").notNull().default(0),
    /** 上次参与时间衰减的时间戳（ms）：0 = 老数据，首轮按一个基准周期处理。 */
    lastDecayedAt: int("last_decayed_at").notNull().default(0),
    sharedToOrg: int("shared_to_org").notNull().default(0),
    orgScope: text("org_scope").$type<"public" | "department" | "project">(),
    orgId: text("org_id"),
    departmentId: text("department_id"),
    projectId: text("project_id"),
    sharedBy: text("shared_by"),
  },
  (t) => ({
    statusIdx: index("memories_status_idx").on(t.status),
    contentHashIdx: index("memories_content_hash_idx").on(t.contentHash),
    scopeIdx: index("memories_scope_idx").on(t.scope),
    instinctIdx: index("memories_instinct_idx").on(t.instinct),
    sharedToOrgIdx: index("memories_shared_to_org_idx").on(t.sharedToOrg),
    orgScopeIdx: index("memories_org_scope_idx").on(t.orgScope),
    orgIdIdx: index("memories_org_id_idx").on(t.orgId),
  }),
);

/**
 * 认知更新日志（记忆自我反思的可追溯账本）。
 *
 * 为什么单独一张表而不是塞进 memory_events：反思是"我改了认知"这种有因果的动作，
 * 需要完整的 before/after 与决策链（旧记忆权重多少 → 削到多少 → 为什么），
 * 事后要能一条条翻出来回答"它为什么现在这么认为"。
 */
export const memoryReflections = sqliteTable(
  "memory_reflections",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 触发这次反思的新信息。 */
    trigger: text("trigger").notNull(),
    /** 与之冲突的旧记忆 id（反思由矛盾触发时）。 */
    conflictWithId: int("conflict_with_id"),
    /** 冲突的旧记忆内容快照：记忆本身可能被删，留下文本才查得懂。 */
    conflictWithText: text("conflict_with_text"),
    /** 新写入的记忆 id（矛盾的相反陈述）。 */
    newMemoryId: int("new_memory_id"),
    /** 处置结论（人类可读）。 */
    resolvedAction: text("resolved_action"),
    weightBefore: real("weight_before"),
    weightAfter: real("weight_after"),
    /** JSON 数组：决策链（锁定状态 → 回溯记忆 → 评估 → 决策）。 */
    trace: text("trace"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    conflictIdx: index("memory_reflections_conflict_idx").on(t.conflictWithId),
    createdIdx: index("memory_reflections_created_idx").on(t.createdAt),
  }),
);

export type MemoryReflectionRow = typeof memoryReflections.$inferSelect;

export type MemoryRow = typeof memories.$inferSelect;

/** 记忆审计流水：写入/合并/取代/归档/删除都留痕，供「这条记忆为什么在」的追问。 */
export const memoryEvents = sqliteTable(
  "memory_events",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    memoryId: int("memory_id"),
    /** created | proposed | merged | updated | superseded | supersede_cooldown | supersede_rapid_chain | forgotten | restored | archived | approved | rejected | imported | blocked | reflected | crystallized | decrystallized | unsuperseded */
    action: text("action").notNull(),
    /** 事件细节（JSON）：旧文本、相似度、命中原因等。 */
    detail: text("detail"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    memoryIdx: index("memory_events_memory_id_idx").on(t.memoryId),
    actionIdx: index("memory_events_action_idx").on(t.action),
  }),
);

export type MemoryEventRow = typeof memoryEvents.$inferSelect;

/** 记忆指标计数器（key/value）：检索命中率、合并次数、拦截次数等，供记忆页展示。 */
export const memoryMetrics = sqliteTable("memory_metrics", {
  key: text("key").primaryKey(),
  value: int("value").notNull().default(0),
});

// ---------------------------------------------------------------------------
// 基准测试（Benchmark）：模型速度扫描与后续本地能力评测的统一记录表。
// kind='speed' 存 TTFT/TPOT/TPS/并发吞吐扫描；后续 MMLU/GSM8K 等本地评测
// 脚本以 kind='eval' 复用，rows/params/summary 均为 JSON 快照。
// ---------------------------------------------------------------------------

export const benchmarkRecords = sqliteTable("benchmark_records", {
  id: int("id").primaryKey({ autoIncrement: true }),
  kind: text("kind")
    .$type<"speed" | "eval" | "quality">()
    .notNull()
    .$defaultFn(() => "speed"),
  model: text("model").notNull(),
  /** 目标服务快照：local（引擎+端口）/ remote（激活的云服务商槽位）/ cloud（按 id 直连的云服务商，engine 存服务商名）。 */
  serverMode: text("server_mode"),
  engine: text("engine"),
  /** JSON：{ genLength, batchSize, contexts, temperature }。 */
  params: text("params"),
  /** JSON：每档上下文的指标行数组。 */
  rows: text("rows"),
  /** JSON：跨档汇总（平均 TPS / 峰值 / 最佳 TTFT 等）。 */
  summary: text("summary"),
  /**
   * 运行环境指纹（可复现性的关键）：引擎名、量化设置、GPU、Bun/OS/应用版本、
   * 模型引用。没有它，两次跑分只是两个无法对比的数字（见 benchmark.ts
   * collectBenchmarkEnv / buildModelRef）。
   */
  env: text("env"),
  /** JSON：本次跑分用到的模型引用（repo / 文件名 / 量化 / 云端厂商 id）。 */
  modelRef: text("model_ref"),
  status: text("status")
    .$type<"done" | "cancelled" | "error">()
    .notNull()
    .$defaultFn(() => "done"),
  durationMs: int("duration_ms"),
  error: text("error"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

export type BenchmarkRecord = typeof benchmarkRecords.$inferSelect;

// ---------------------------------------------------------------------------
// Agent 完成率（真实成功指标）
//
// 一轮 Agent 助手消息的机器可读收尾状态（ok / empty / aborted / error）。
// 这是"跑完没报错"与"真的办成了"之间的差距 —— 文章里强调的代理指标陷阱：
// 只看「生成速度 / token 数 / 没崩」会高估能力，落库每轮 outcome 才能算
// 出真实的完成率（ok / 总轮次）并按模型 / 引擎 / 日期对比。
// 落库点见 agent.ts 收尾处的 recordAgentOutcome 调用。
// ---------------------------------------------------------------------------

export const agentOutcomes = sqliteTable("agent_outcomes", {
  id: int("id").primaryKey({ autoIncrement: true }),
  conversationId: int("conversation_id").notNull(),
  /** 助手消息 id（本轮落库的消息行）。 */
  turnId: int("turn_id").notNull(),
  model: text("model").notNull(),
  /** 本地模式下的推理引擎（llama.cpp / vLLM / SGLang / MLX），云端为 null。 */
  engine: text("engine"),
  /** 服务形态：local / remote / cloud。 */
  mode: text("mode"),
  outcome: text("outcome").$type<"ok" | "empty" | "aborted" | "error">().notNull(),
  /** 失败 / 中止的具体原因（error / aborted 时填）。 */
  detail: text("detail"),
  durationMs: int("duration_ms"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

export type AgentOutcomeRow = typeof agentOutcomes.$inferSelect;

// ---------------------------------------------------------------------------
// Agent 会话增强（对齐 OpenWork / Claude Cowork 的能力面）
//
// conversations 增加 workspace / archived_at：
// - workspace：会话级工作目录，为空时回落到全局 AGENT_WORKSPACE，让同一份
//   会话列表能横跨多个项目（OpenWork 的 workspace 概念在这里落地）。
// - archivedAt：归档会话仍可读但默认不出现在侧栏，避免列表被历史任务淹没。
// ---------------------------------------------------------------------------

export const agentPermissions = sqliteTable(
  "agent_permissions",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 作用域：session = 本次会话有效；workspace = 该工作区长期有效。 */
    scope: text("scope").$type<"session" | "workspace">().notNull(),
    /** 会话 id（字符串）或工作区绝对路径。 */
    scopeRef: text("scope_ref").notNull(),
    /** 权限名：bash / edit / webfetch / external_directory / mcp / doom_loop … */
    permission: text("permission").notNull(),
    /** 通配模式（`*` 任意多字符，`?` 单字符，末尾「 *」可省）。 */
    pattern: text("pattern").notNull(),
    action: text("action").$type<"allow" | "ask" | "deny">().notNull(),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    scopeIdx: index("agent_permissions_scope_idx").on(t.scope, t.scopeRef),
  }),
);

export type AgentPermissionRow = typeof agentPermissions.$inferSelect;

/** Agent 待办清单：一个会话一份（todowrite 全量覆盖写入）。 */
export const agentTodos = sqliteTable(
  "agent_todos",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    conversationId: int("conversation_id").notNull(),
    /** 清单内序号，决定展示顺序。 */
    seq: int("seq").notNull().default(0),
    content: text("content").notNull(),
    status: text("status")
      .$type<"pending" | "in_progress" | "completed" | "cancelled">()
      .notNull()
      .default("pending"),
    priority: text("priority").$type<"high" | "medium" | "low">().notNull().default("medium"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (t) => ({
    convIdx: index("agent_todos_conversation_id_idx").on(t.conversationId),
  }),
);

export type AgentTodoRow = typeof agentTodos.$inferSelect;

/**
 * Agent 产出物：写文件 / 生成图片语音视频都登记一条，
 * 供会话右侧「产出物」面板预览（OpenWork 的 artifacts 面板）。
 */
export const agentArtifacts = sqliteTable(
  "agent_artifacts",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    conversationId: int("conversation_id").notNull(),
    messageId: int("message_id"),
    /** 工作区内的相对路径（媒体产物为绝对路径）。 */
    path: text("path").notNull(),
    /** 绝对路径，便于直接读取。 */
    absPath: text("abs_path").notNull(),
    title: text("title").notNull(),
    /** 由扩展名推导的展示类型。 */
    kind: text("kind")
      .$type<
        "markdown" | "code" | "image" | "video" | "audio" | "pdf" | "html" | "text" | "other"
      >()
      .notNull()
      .default("other"),
    size: int("size"),
    /** 写入该产出物的工具名（write_file / edit_file / generate_image …）。 */
    tool: text("tool"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    convIdx: index("agent_artifacts_conversation_id_idx").on(t.conversationId),
  }),
);

export type AgentArtifactRow = typeof agentArtifacts.$inferSelect;

/**
 * 自动化任务：按 once / daily / weekly 计划在指定工作区跑一次 Agent。
 * 计划按任务自己的时区计算，执行历史落在 automation_runs。
 */
export const automations = sqliteTable("automations", {
  id: int("id").primaryKey({ autoIncrement: true }),
  name: text("name").notNull(),
  instructions: text("instructions").notNull(),
  /** 执行目标工作区绝对路径。 */
  workspace: text("workspace").notNull(),
  enabled: int("enabled").notNull().default(1),
  /** once | daily | weekly */
  scheduleKind: text("schedule_kind").$type<"once" | "daily" | "weekly">().notNull(),
  /** JSON：{ at } | { hour, minute } | { hour, minute, daysOfWeek } */
  schedule: text("schedule").notNull(),
  /** IANA 时区，如 Asia/Shanghai。 */
  timezone: text("timezone").notNull().default("UTC"),
  /** 会话模式：chat / agent / plan / goal。 */
  mode: text("mode").$type<"chat" | "agent" | "plan" | "goal">().notNull().default("agent"),
  lastRunAt: int("last_run_at"),
  nextRunAt: int("next_run_at"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type AutomationRow = typeof automations.$inferSelect;

export const automationRuns = sqliteTable(
  "automation_runs",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    automationId: int("automation_id").notNull(),
    /** scheduled | manual */
    trigger: text("trigger").$type<"scheduled" | "manual">().notNull().default("scheduled"),
    status: text("status")
      .$type<"running" | "succeeded" | "failed" | "cancelled">()
      .notNull()
      .default("running"),
    /** 本次运行落到的会话（点开即可回看完整轨迹）。 */
    conversationId: int("conversation_id"),
    summary: text("summary"),
    error: text("error"),
    startedAt: int("started_at").$defaultFn(() => Date.now()),
    finishedAt: int("finished_at"),
  },
  (t) => ({
    automationIdx: index("automation_runs_automation_id_idx").on(t.automationId),
  }),
);

export type AutomationRunRow = typeof automationRuns.$inferSelect;

/**
 * 可视化工作流：用户在画布上拖拽节点、连线编排 AI 流程（触发→LLM→KB→输出）。
 * graph 存 JSON（WorkflowGraph { nodes, edges }），执行引擎见 workflow-engine.ts。
 */
export const workflows = sqliteTable("workflows", {
  id: int("id").primaryKey({ autoIncrement: true }),
  name: text("name").notNull(),
  description: text("description"),
  /** JSON: WorkflowGraph { nodes: WorkflowNode[], edges: WorkflowEdge[] } */
  graph: text("graph").notNull().default('{"nodes":[],"edges":[]}'),
  enabled: int("enabled").notNull().default(1),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type WorkflowRow = typeof workflows.$inferSelect;

export const workflowRuns = sqliteTable(
  "workflow_runs",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    workflowId: int("workflow_id").notNull(),
    /** manual | scheduled（预留） */
    trigger: text("trigger").$type<"manual" | "scheduled">().notNull().default("manual"),
    status: text("status").$type<"running" | "succeeded" | "failed">().notNull().default("running"),
    /** JSON: WorkflowRunResult（引擎输出） */
    result: text("result"),
    error: text("error"),
    startedAt: int("started_at").$defaultFn(() => Date.now()),
    finishedAt: int("finished_at"),
  },
  (t) => ({
    workflowIdx: index("workflow_runs_workflow_id_idx").on(t.workflowId),
  }),
);

export type WorkflowRunRow = typeof workflowRuns.$inferSelect;

/**
 * Agent 的目标（Goal 模式）。
 *
 * Goal 模式和 Agent 模式的区别不在工具集，而在**谁来推进**：Agent 模式跑完这一轮就停，
 * Goal 模式在回合结束后自己接着跑，直到验收标准满足、或撞上预算 / 被用户打断。
 * 所以这张表存的是"当前目标 + 跑到哪了 + 花了多少"——没有它，Goal 模式只是一段提示词。
 *
 * 一个会话同时只有一个目标（conversation_id 做主键），重新 create 会覆盖。
 */
export const agentGoals = sqliteTable("agent_goals", {
  conversationId: int("conversation_id").primaryKey(),
  /** 要达成什么（用户的原话或模型复述过的一句）。 */
  objective: text("objective").notNull(),
  /** 验收标准：怎么算达成 —— 由模型在开工前与用户对齐后写进来。 */
  acceptance: text("acceptance"),
  /**
   * active = 正在推进（回合结束后会自动续跑）
   * paused = 用户按了停止，不会再自动续跑（下次交互时恢复）
   * budget-limited = 撞上 token / 时间预算，已停手等用户发话
   * complete / dropped = 终态
   */
  status: text("status")
    .$type<"active" | "paused" | "budget-limited" | "complete" | "dropped">()
    .notNull()
    .default("active"),
  /** token 预算上限（null = 不限制；由用户设置或 goal 工具写入）。 */
  tokenBudget: int("token_budget"),
  /**
   * 墙钟预算上限秒数（null = 不限制）。与 tokenBudget 对称：撞上即 budget-limited 收工。
   * secondsUsed 已落库但此前**只显示不判闸门**（agent-goals.ts 的 exceededBudget 只查 token），
   * 0045 迁移补上这列，让墙钟成为与 token 同等地位的第二道预算刹车。
   */
  secondsBudget: int("seconds_budget"),
  /**
   * 已用 token。**刻意不把 cacheRead 算进来**（对齐 OMP）：
   * 前缀缓存命中的部分并没有真的重新送一遍上下文，把它算成"烧掉的预算"会让
   * 开了缓存之后预算瞬间爆掉 —— 那是记账口径错，不是目标跑太多。
   */
  tokensUsed: int("tokens_used").notNull().default(0),
  /** 已用墙钟秒数（只累计真正在跑的回合，不含等待用户的时间）。 */
  secondsUsed: int("seconds_used").notNull().default(0),
  /** 已经自动续跑了多少个回合 —— 防"永远跑下去"的兜底刹车之一。 */
  continuations: int("continuations").notNull().default(0),
  /** 终态时模型给的结论 / 放弃原因。 */
  outcome: text("outcome"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type AgentGoalRow = typeof agentGoals.$inferSelect;

/**
 * Plan 模式产出的方案。
 *
 * Plan 模式**只能写这一个东西**（工具集里没有写文件的能力，只有 `write_plan`），
 * 所以"方案落盘"这件事必须在这里留痕，否则切回 Agent 模式后模型手里就没有那份方案了
 * ——只能去历史正文里捞。
 *
 * 批准（approvedAt 有值）之后，方案正文会被注入执行轮与子智能体的开场上下文。
 */
export const agentPlans = sqliteTable("agent_plans", {
  conversationId: int("conversation_id").primaryKey(),
  /** 方案正文（Markdown，SDD 规格四节：需求 / 技术方案 / 任务清单 / 验收标准）。 */
  content: text("content").notNull(),
  /** 写这条方案的助手消息 id：界面据此把「批准并执行」画在那条消息下面。 */
  messageId: int("message_id"),
  /** 落盘路径（数据目录下 plans/ 里的 md 文件），供产出物面板预览。 */
  filePath: text("file_path"),
  /** 用户点了「批准并执行」的时间。 */
  approvedAt: int("approved_at"),
  /** 规格版本：每重写一次 +1（上一次批准随之作废）。 */
  version: int("version").notNull().default(1),
  /** 规格状态：draft（草稿）/ approved（已批准）/ derived（已派生并行任务）。 */
  status: text("status").notNull().default("draft"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

/**
 * SDD 派生任务：一份**已批准**的规格按「任务清单」节派生出的并行执行会话
 * （对齐码道「SDD 模式支持多任务」）。每个任务独享一个会话 —— 各自的待办、
 * 审批、快照、上下文互不干扰；状态由派生队列维护（queued → running → done/error）。
 */
export const agentPlanTasks = sqliteTable(
  "agent_plan_tasks",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    /** 来源规格的会话 id（agent_plans.conversationId）。 */
    planConversationId: int("plan_conversation_id").notNull(),
    /** 派生出的执行会话 id（conversations.id，app='agent'）。 */
    conversationId: int("conversation_id").notNull(),
    /** 任务标题（来自规格任务清单的一行）。 */
    title: text("title").notNull(),
    /** 任务补充描述（任务清单行下缩进的说明，可为空）。 */
    body: text("body").notNull().default(""),
    /** queued / running / done / error。 */
    status: text("status").notNull().default("queued"),
    /** 运行失败的错误摘要（status=error 时）。 */
    error: text("error"),
    sortOrder: int("sort_order").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (table) => [
    uniqueIndex("agent_plan_tasks_conversation_unique").on(table.conversationId),
    index("agent_plan_tasks_plan_idx").on(table.planConversationId),
  ],
);

export type AgentPlanRow = typeof agentPlans.$inferSelect;

/**
 * 用量流水：**每一次**上游 LLM 请求一行（对话回答、Agent 的每一步、网关转发、
 * 生图 / 生视频 / OCR / 翻译 / 向量化 / 重排）。
 *
 * 与 `messages.stats` 的分工：那个是「某条回答花了多少」的展示快照，只覆盖对话与
 * Agent 的最终回合，且随消息一起删；这里是跨入口的**账本** —— 网关转发这种根本
 * 不产生本地消息的调用只有它记得下来，设置页的分模型 / 分厂商统计也全从它出。
 *
 * `day` 冗余存一份本地日期而不是查询时用 SQL 换算：一是 group by 这一列能吃到索引，
 * 二是时区在写入时就固定下来 —— 用户跨时区旅行后不该让历史记录整体挪一天。
 */
export const usageRecords = sqliteTable(
  "usage_records",
  {
    id: int().primaryKey({ autoIncrement: true }),
    /** 记录时刻（毫秒）。 */
    createdAt: int("created_at").notNull(),
    /** 本地时区的 YYYY-MM-DD。 */
    day: text("day").notNull(),
    channel: text("channel").$type<UsageChannel>().notNull(),
    upstream: text("upstream").$type<UsageUpstream>().notNull(),
    /** 厂商展示名：本地是引擎名，云端是服务商名，认不出时是地址主机名。 */
    provider: text("provider").notNull(),
    model: text("model").notNull(),
    inputTokens: int("input_tokens").notNull().default(0),
    outputTokens: int("output_tokens").notNull().default(0),
    /** 命中缓存的输入 tokens（input 的子集）。 */
    cachedTokens: int("cached_tokens").notNull().default(0),
    /** 思考 tokens（output 的子集）。 */
    reasoningTokens: int("reasoning_tokens").notNull().default(0),
    /** 这一行代表的请求数（批量嵌入等一次记多轮时 > 1）。 */
    requests: int("requests").notNull().default(1),
    /** 1 = token 是本地估算（上游没回 usage），统计页据此说明"含估算"。 */
    estimated: int("estimated").notNull().default(0),
  },
  (t) => ({
    // 按天聚合（热力图 / 趋势 / 连击）是这张表最主要的读法。
    dayIdx: index("usage_records_day_idx").on(t.day),
    modelIdx: index("usage_records_model_idx").on(t.model),
  }),
);

export type UsageRecordRow = typeof usageRecords.$inferSelect;

// ─────────────────────────────────────────────────────────────────────────
// CommandCenter + Work2Skill 表（从 YANZHITI04 集成）
// ─────────────────────────────────────────────────────────────────────────

/** Work2Skill: 终端操作录制。 */
export const recordings = sqliteTable("recordings", {
  id: text("id").primaryKey(),
  title: text("title").notNull().default(""),
  steps: text("steps").notNull().default("[]"),
  startedAt: int("started_at").notNull(),
  endedAt: int("ended_at"),
  source: text("source").notNull().default("terminal"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
});

/** Work2Skill: 归纳草稿。 */
export const skillDrafts = sqliteTable("skill_drafts", {
  id: text("id").primaryKey(),
  recordingId: text("recording_id").notNull(),
  content: text("content").notNull(),
  model: text("model").notNull(),
  status: text("status").notNull().default("pending"),
  reviewNote: text("review_note"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  reviewedAt: int("reviewed_at"),
});

/** CommandCenter: 指挥会话。 */
export const commandSessions = sqliteTable("command_sessions", {
  id: text("id").primaryKey(),
  roomId: text("room_id").notNull(),
  role: text("role").notNull(),
  name: text("name"),
  permissionLevel: text("permission_level").notNull().default("view"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  endedAt: int("ended_at"),
});

/** CommandCenter: 被控端信息。 */
export const controlleeInfo = sqliteTable("controllee_info", {
  id: text("id").primaryKey(),
  sessionId: text("session_id").notNull(),
  name: text("name").notNull(),
  screenWidth: int("screen_width").notNull().default(1920),
  screenHeight: int("screen_height").notNull().default(1080),
  online: int("online").notNull().default(1),
  controlAuthorized: int("control_authorized").notNull().default(0),
});

/** CommandCenter: 控制审计日志。 */
export const controlAudit = sqliteTable("control_audit", {
  id: int("id").primaryKey({ autoIncrement: true }),
  sessionId: text("session_id").notNull(),
  commanderId: text("commander_id"),
  controlleeId: text("controllee_id"),
  action: text("action").notNull(),
  detail: text("detail"),
  ts: int("ts").$defaultFn(() => Date.now()),
});
// ---------------------------------------------------------------------------
// Agentic Mail：让 Agent 拥有自己的邮箱，能收（IMAP）发（SMTP）邮件。
// 一个 mail_accounts 行 = 一个完整邮箱身份（IMAP 收件 + SMTP 发件），
// 收到的邮件缓存到 mail_messages，后台按间隔轮询 IMAP 增量拉取。
// ---------------------------------------------------------------------------

export const mailAccounts = sqliteTable("mail_accounts", {
  id: int("id").primaryKey({ autoIncrement: true }),
  /** 显示名（如「Agent 工作邮箱」），仅用于 UI。 */
  name: text("name").notNull(),
  /** 邮箱地址，同时作为默认发件人 From。 */
  email: text("email").notNull(),
  /** IMAP 收件服务器地址（如 imap.gmail.com）。 */
  imapHost: text("imap_host").notNull(),
  imapPort: int("imap_port").notNull().default(993),
  /** IMAP 是否用 SSL（端口 993 时应为 1）。 */
  imapSecure: int("imap_secure").notNull().default(1),
  imapUser: text("imap_user").notNull(),
  /** IMAP 密码 / 应用专用密码（密钥类，备份时剔除）。 */
  imapPass: text("imap_pass").notNull().default(""),
  /** SMTP 发件服务器地址（如 smtp.gmail.com）。 */
  smtpHost: text("smtp_host").notNull().default(""),
  smtpPort: int("smtp_port").notNull().default(587),
  smtpSecure: int("smtp_secure").notNull().default(0),
  smtpUser: text("smtp_user").notNull().default(""),
  /** SMTP 密码（密钥类，备份时剔除）；空 = 复用 imapPass。 */
  smtpPass: text("smtp_pass").notNull().default(""),
  /** 1 = 启用轮询收件。 */
  enabled: int("enabled").notNull().default(1),
  /** 已同步到的最大 UID，下次从此之后增量拉取。 */
  lastUid: int("last_uid").notNull().default(0),
  lastFetchAt: int("last_fetch_at"),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type MailAccountRow = typeof mailAccounts.$inferSelect;

export const mailMessages = sqliteTable(
  "mail_messages",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    accountId: int("account_id").notNull(),
    /** IMAP UID（同账号内唯一，用于增量去重）。 */
    uid: int("uid").notNull(),
    /** RFC Message-ID（跨账号去重用）。 */
    messageId: text("message_id"),
    subject: text("subject").notNull().default(""),
    /** 发件人 JSON：{ address, name }。 */
    from: text("from").notNull().default(""),
    /** 收件人 JSON 数组：[{ address, name }]。 */
    to: text("to").notNull().default("[]"),
    cc: text("cc").notNull().default("[]"),
    /** 纯文本正文（Agent 读取首选）。 */
    bodyText: text("body_text").notNull().default(""),
    /** HTML 正文（UI 渲染用，可为空）。 */
    bodyHtml: text("body_html").notNull().default(""),
    /** 邮件时间戳（Date.parse 后的 ms）。 */
    date: int("date").notNull().default(0),
    read: int("read").notNull().default(0),
    flagged: int("flagged").notNull().default(0),
    /** 附件元数据 JSON：[{ filename, contentType, size }]。 */
    attachments: text("attachments").notNull().default("[]"),
    /** 邮件在 IMAP 上的文件夹（INBOX / Sent 等）。 */
    folder: text("folder").notNull().default("INBOX"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    accountUidIdx: uniqueIndex("mail_messages_account_uid_idx").on(t.accountId, t.uid),
  }),
);

export type MailMessageRow = typeof mailMessages.$inferSelect;
// ═════════════════════════════════════════════════════════════════
// Agent 追踪与因果图（对齐 Langfuse/Phoenix + 文档 P2 第 12 条）
// 自建轻量追踪：文档实测结论"五大可观测工具因果回溯全不及格，事件账本+因果图自建不可替代"
// ═════════════════════════════════════════════════════════════════

/**
 * Trace 级：一次 runAgentTurn 一个 trace，贯穿本轮所有 span 与决策。
 * 子智能体派生时 parent_trace_id 指向父 trace，形成 trace 树。
 */
export const agentTraces = sqliteTable(
  "agent_traces",
  {
    id: int().primaryKey({ autoIncrement: true }),
    traceId: text("trace_id").notNull(),
    conversationId: int("conversation_id"),
    messageId: int("message_id"),
    /** 父 trace（子智能体派生时指向主 Agent 的 trace）。 */
    parentTraceId: text("parent_trace_id"),
    /** 子智能体 id（与 agent_events.subagentId 对齐），主 Agent 为 NULL。 */
    subagentId: text("subagent_id"),
    model: text("model"),
    startedAt: int("started_at").notNull(),
    endedAt: int("ended_at"),
    status: text("status")
      .$type<"running" | "completed" | "error" | "cancelled">()
      .notNull()
      .default("running"),
    error: text("error"),
    tokenInput: int("token_input"),
    tokenOutput: int("token_output"),
    tokenCacheRead: int("token_cache_read"),
  },
  (t) => ({
    traceIdx: index("agent_traces_trace_id_idx").on(t.traceId),
    convIdx: index("agent_traces_conversation_id_idx").on(t.conversationId),
    parentIdx: index("agent_traces_parent_trace_id_idx").on(t.parentTraceId),
  }),
);

export type AgentTraceRow = typeof agentTraces.$inferSelect;

/**
 * Span 级：trace 内的步骤（LLM 调用 / 工具调用 / 决策 / 子智能体派生 / 压缩）。
 * parent_span_id 形成 span 树，是分布式追踪的标准结构。
 */
export const agentSpans = sqliteTable(
  "agent_spans",
  {
    id: int().primaryKey({ autoIncrement: true }),
    traceId: text("trace_id").notNull(),
    spanId: text("span_id").notNull(),
    parentSpanId: text("parent_span_id"),
    kind: text("kind")
      .$type<
        | "llm_call"
        | "tool_call"
        | "decision"
        | "subagent_spawn"
        | "compaction"
        | "context_transform"
      >()
      .notNull(),
    name: text("name").notNull(),
    startedAt: int("started_at").notNull(),
    endedAt: int("ended_at"),
    status: text("status").$type<"running" | "ok" | "error">().notNull().default("running"),
    /** 输入摘要（截断，避免把整段上下文抄进数据库）。 */
    inputDigest: text("input_digest"),
    /** 输出摘要。 */
    outputDigest: text("output_digest"),
    /** 结构化元数据 JSON（token 数、工具名、决策/原因等）。 */
    metadata: text("metadata"),
  },
  (t) => ({
    traceIdx: index("agent_spans_trace_id_idx").on(t.traceId),
    spanIdx: index("agent_spans_span_id_idx").on(t.spanId),
    parentIdx: index("agent_spans_parent_span_id_idx").on(t.parentSpanId),
  }),
);

export type AgentSpanRow = typeof agentSpans.$inferSelect;

/**
 * 因果边：回答"什么导致什么"而非"何时发生"。
 * relation 语义：
 * - caused: A 导致 B（tool_call A 的输出导致 decision B）
 * - decided: decision A 决定了 tool_call B 的执行/拒绝
 * - triggered: 事件 A 触发 span B（如 compaction 触发 context_transform）
 * - recovered: span A 失败后 span B 恢复
 * - prevented: decision A 阻止了潜在 span B
 */
export const agentCausalEdges = sqliteTable(
  "agent_causal_edges",
  {
    id: int().primaryKey({ autoIncrement: true }),
    traceId: text("trace_id").notNull(),
    fromSpanId: text("from_span_id").notNull(),
    toSpanId: text("to_span_id").notNull(),
    relation: text("relation")
      .$type<"caused" | "decided" | "triggered" | "recovered" | "prevented">()
      .notNull(),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    traceIdx: index("agent_causal_edges_trace_id_idx").on(t.traceId),
    fromIdx: index("agent_causal_edges_from_span_id_idx").on(t.fromSpanId),
    toIdx: index("agent_causal_edges_to_span_id_idx").on(t.toSpanId),
  }),
);

export type AgentCausalEdgeRow = typeof agentCausalEdges.$inferSelect;

// ═════════════════════════════════════════════════════════════════
// Judgment Kernel —— 判断内核账本（对齐 mu / FutureCraft 的 Shadow + Ledger）
// 逐条落账每次判定：判断点 / Judge 版本 / 概率 / 策略 / fallback / 延迟
// 新判断点先 Shadow（只记不拦），跑够样本再 ENFORCE
// ═════════════════════════════════════════════════════════════════
export const judgmentLedger = sqliteTable(
  "judgment_ledger",
  {
    id: int().primaryKey({ autoIncrement: true }),
    /** 判断点标识（如 "tool_risk_gate" / "compaction_relevance"）。 */
    point: text("point").notNull(),
    /** Judge 模型版本（固定修订标识，升级时显式变更）。 */
    judgeVersion: text("judge_version").notNull(),
    /** 问题版本（问题定义变更时递增）。 */
    questionVersion: text("question_version").notNull().default("1.0"),
    /** 问题 id（与 request.questions[].id 对应）。 */
    questionId: text("question_id").notNull(),
    /** 原语类型：noul / choice / score。 */
    primitiveType: text("primitive_type").$type<"noul" | "choice" | "score">().notNull(),
    /** 回答摘要（概率/分布/评分的序列化）。 */
    answer: text("answer").notNull(),
    /** 校准置信度（0~1）。 */
    confidence: real("confidence").notNull().default(0),
    /** 策略动作：allow / review / deny / pass。 */
    policy: text("policy").$type<"allow" | "review" | "deny" | "pass">().notNull().default("pass"),
    /** 后端标识：local_model / jev / llm_fallback / rule_fallback。 */
    backend: text("backend").notNull(),
    /** 是否来自兜底链路（1=true，0=false）。 */
    fallback: int("fallback").notNull().default(1),
    /** 延迟（ms）。 */
    latencyMs: int("latency_ms").notNull(),
    /** 上下文指纹（短哈希，用于去重/统计）。 */
    stateDigest: text("state_digest").notNull(),
    /** 关联会话 id（可选，审计用）。 */
    conversationId: int("conversation_id"),
    /** 关联消息 id（可选）。 */
    messageId: int("message_id"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    pointIdx: index("judgment_ledger_point_idx").on(t.point),
    createdAtIdx: index("judgment_ledger_created_at_idx").on(t.createdAt),
  }),
);

export type JudgmentLedgerRow = typeof judgmentLedger.$inferSelect;
export const wechatMessages = sqliteTable(
  "wechat_messages",
  {
    messageId: text("message_id").primaryKey(),
    sessionId: text("session_id").notNull(),
    signature: text("signature").notNull(),
    atMention: int("at_mention").notNull().default(0),
    persistStatus: text("persist_status")
      .$type<"pending" | "delivered" | "failed">()
      .notNull()
      .default("pending"),
    content: text("content").notNull().default(""),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    sessionIdIdx: index("wechat_messages_session_id_idx").on(t.sessionId),
    persistStatusIdx: index("wechat_messages_persist_status_idx").on(t.persistStatus),
  }),
);

export type WechatMessageRow = typeof wechatMessages.$inferSelect;

export const swarmTasks = sqliteTable(
  "swarm_tasks",
  {
    taskId: text("task_id").primaryKey(),
    description: text("description").notNull(),
    subtasks: text("subtasks").notNull().default("[]"),
    teamContext: text("team_context").notNull().default("{}"),
    status: text("status")
      .$type<"pending" | "in_progress" | "awaiting_review" | "completed" | "failed">()
      .notNull()
      .default("pending"),
    conversationId: int("conversation_id"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    conversationIdIdx: index("swarm_tasks_conversation_id_idx").on(t.conversationId),
    statusIdx: index("swarm_tasks_status_idx").on(t.status),
  }),
);

export type SwarmTaskRow = typeof swarmTasks.$inferSelect;

export const swarmTrajectories = sqliteTable(
  "swarm_trajectories",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    taskId: text("task_id").notNull(),
    content: text("content").notNull().default(""),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    taskIdIdx: index("swarm_trajectories_task_id_idx").on(t.taskId),
    createdAtIdx: index("swarm_trajectories_created_at_idx").on(t.createdAt),
  }),
);

export type SwarmTrajectoryRow = typeof swarmTrajectories.$inferSelect;

export const prDeliveries = sqliteTable(
  "pr_deliveries",
  {
    prUrl: text("pr_url").primaryKey(),
    issueSource: text("issue_source").notNull().default(""),
    ciStatus: text("ci_status")
      .$type<"pending" | "pass" | "fail" | "running">()
      .notNull()
      .default("pending"),
    reviewStatus: text("review_status")
      .$type<"pending" | "approved" | "rejected" | "changes_requested">()
      .notNull()
      .default("pending"),
    autoFixAttempts: int("auto_fix_attempts").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    issueSourceIdx: index("pr_deliveries_issue_source_idx").on(t.issueSource),
    ciStatusIdx: index("pr_deliveries_ci_status_idx").on(t.ciStatus),
  }),
);

export type PrDeliveryRow = typeof prDeliveries.$inferSelect;

export const hitlReviewItems = sqliteTable(
  "hitl_review_items",
  {
    itemId: text("item_id").primaryKey(),
    kind: text("kind")
      .$type<
        | "pr_merge"
        | "sensitive_command"
        | "agent_type_register"
        | "org_asset_submit"
        | "destructive_delete"
      >()
      .notNull(),
    conversationId: int("conversation_id"),
    risk: text("risk").$type<"high" | "medium" | "low">().notNull().default("medium"),
    reviewStatus: text("review_status")
      .$type<"pending" | "approved" | "rejected" | "corrected">()
      .notNull()
      .default("pending"),
    context: text("context").notNull().default("{}"),
    timeout: int("timeout"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    conversationIdIdx: index("hitl_review_items_conversation_id_idx").on(t.conversationId),
    reviewStatusIdx: index("hitl_review_items_review_status_idx").on(t.reviewStatus),
    createdAtIdx: index("hitl_review_items_created_at_idx").on(t.createdAt),
  }),
);

export type HitlReviewItemRow = typeof hitlReviewItems.$inferSelect;

export const deleteSafetyAudit = sqliteTable(
  "delete_safety_audit",
  {
    id: int().primaryKey({ autoIncrement: true }),
    conversationId: int("conversation_id"),
    confirmRequestId: text("confirm_request_id"),
    opType: text("op_type").notNull(),
    targetPath: text("target_path").notNull(),
    riskLevel: text("risk_level").$type<"high" | "medium" | "low">().notNull(),
    decision: text("decision")
      .$type<"once_allow" | "session_always" | "always" | "reject" | "timeout">()
      .notNull(),
    rollbackPointer: text("rollback_pointer"),
    anomalyFlag: text("anomaly_flag"),
    sourceInstruction: text("source_instruction"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    dsaConversationIdIdx: index("delete_safety_audit_conversation_id_idx").on(t.conversationId),
    dsaOpTypeIdx: index("delete_safety_audit_op_type_idx").on(t.opType),
    dsaDecisionIdx: index("delete_safety_audit_decision_idx").on(t.decision),
    dsaCreatedAtIdx: index("delete_safety_audit_created_at_idx").on(t.createdAt),
    dsaConfirmRequestIdIdx: index("delete_safety_audit_confirm_request_id_idx").on(
      t.confirmRequestId,
    ),
  }),
);

export type DeleteSafetyAuditRow = typeof deleteSafetyAudit.$inferSelect;
// ── 杀软误报治理（spec 5.4 / design.md D-VT）──

/** VirusTotal 扫描快照（版本-检出数时序，spec 5.4.1 规则4） */
export const vtSnapshots = sqliteTable(
  "vt_snapshots",
  {
    id: int().primaryKey({ autoIncrement: true }),
    version: text("version").notNull(),
    channel: text("channel").notNull(),
    detectionCount: int("detection_count").notNull(),
    totalEngines: int("total_engines").notNull(),
    reportUrl: text("report_url"),
    scanTime: int("scan_time"),
    /** 检出引擎名列表（JSON 数组） */
    engines: text("engines"),
    /** 是否基线测量（1=true） */
    isBaseline: int("is_baseline").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    versionIdx: index("vt_snapshots_version_idx").on(t.version),
    channelIdx: index("vt_snapshots_channel_idx").on(t.channel),
    createdAtIdx: index("vt_snapshots_created_at_idx").on(t.createdAt),
  }),
);

export type VtSnapshotRow = typeof vtSnapshots.$inferSelect;

/** 误报申诉台账（spec 5.4.1 规则2/3 + spec 6.3） */
export const avAppeals = sqliteTable("av_appeals", {
  id: int().primaryKey({ autoIncrement: true }),
  /** 申诉单号（厂商返回） */
  appealNo: text("appeal_no"),
  /** 申诉厂商：microsoft / q360 / other */
  vendor: text("vendor").notNull(),
  productVersion: text("product_version").notNull(),
  /** 产物 SHA-256 */
  productSha256: text("product_sha256").notNull(),
  /** 申诉状态：submitted / processing / approved / rejected */
  status: text("status")
    .$type<"submitted" | "processing" | "approved" | "rejected">()
    .notNull()
    .default("submitted"),
  submittedAt: int("submitted_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at").$defaultFn(() => Date.now()),
  /** 拒绝原因（厂商回复） */
  rejectReason: text("reject_reason"),
});

export type AvAppealRow = typeof avAppeals.$inferSelect;

// ---------------------------------------------------------------------------
// 自建 MCP 工具包（Creator Mode）：元数据独立表，不碰 mcp_servers 的列结构。
// 工具本体仍是普通 MCP server（按 serverId 关联），四个消费端零改动。
// ---------------------------------------------------------------------------
export const toolPackages = sqliteTable(
  "tool_packages",
  {
    packageId: text("package_id").primaryKey(),
    serverId: int("server_id").notNull(),
    source: text("source").$type<"generated" | "imported">().notNull().default("generated"),
    manifestHash: text("manifest_hash").notNull().default(""),
    /** 网关 /mcp 暴露审批：默认 false，逐个打开。 */
    exposedViaGateway: int("exposed_via_gateway").notNull().default(0),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (t) => ({
    serverIdx: index("tool_packages_server_idx").on(t.serverId),
  }),
);

export type ToolPackageRow = typeof toolPackages.$inferSelect;
