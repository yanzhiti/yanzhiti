import { sqliteTable, text, int, real, uniqueIndex, index } from "drizzle-orm/sqlite-core";

export const deviceCloudProviders = sqliteTable("cloud_providers", {
  id: text("id").primaryKey(),
  name: text("name").notNull(),
  vendor: text("vendor").notNull().default(""),
  baseUrl: text("base_url").notNull().default(""),
  apiKey: text("api_key").notNull().default(""),
  models: text("models").notNull().default("[]"),
  enabled: int("enabled").notNull().default(0),
  videoApi: text("video_api").notNull().default(""),
  /** 积分统计通道："newapi" = 用站点管理员令牌按登录账号拉真实扣费；空 = 不统计。 */
  quotaApi: text("quota_api").notNull().default(""),
  /**
   * 该站点管理员的系统访问令牌（密文落盘，与 apiKey 同待遇；读取侧解密）。
   * 需勾选 user:read / log:read / billing:read 权限；应用按登录账号登录名
   * （accounts.external_id）与站点 username 精确匹配，逐账号拉各自的余额、
   * 明细与订阅套餐（0004 由 quota_token 改名而来）。
   */
  adminToken: text("admin_token").notNull().default(""),
  lastUsedAt: int("last_used_at").notNull().default(0),
  keyFingerprint: text("key_fingerprint").notNull().default(""),
  expiresAt: int("expires_at").notNull().default(0),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type DeviceCloudProviderRow = typeof deviceCloudProviders.$inferSelect;

export const deviceMcpServers = sqliteTable("mcp_servers", {
  id: int("id").primaryKey({ autoIncrement: true }),
  name: text("name").notNull(),
  type: text("type").$type<"stdio" | "http" | "sse">().notNull().default("stdio"),
  command: text("command").notNull().default(""),
  args: text("args").notNull().default("[]"),
  url: text("url").notNull().default(""),
  headers: text("headers").notNull().default("{}"),
  env: text("env").notNull().default("{}"),
  enabled: int("enabled").notNull().default(1),
  createdAt: int("created_at").$defaultFn(() => Date.now()),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type DeviceMcpServerRow = typeof deviceMcpServers.$inferSelect;

export const accounts = sqliteTable(
  "accounts",
  {
    accountId: text("account_id").primaryKey(),
    externalId: text("external_id").notNull().default(""),
    displayName: text("display_name").notNull().default(""),
    status: text("status").$type<"active" | "disabled" | "pending">().notNull().default("active"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    lastUsedAt: int("last_used_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    externalIdIdx: index("accounts_external_id_idx").on(t.externalId),
    statusIdx: index("accounts_status_idx").on(t.status),
    displayNameIdx: index("accounts_display_name_idx").on(t.displayName),
    createdAtIdx: index("accounts_created_at_idx").on(t.createdAt),
    lastUsedAtIdx: index("accounts_last_used_at_idx").on(t.lastUsedAt),
  }),
);

export type AccountRow = typeof accounts.$inferSelect;

export const appState = sqliteTable("app_state", {
  key: text("key").primaryKey(),
  value: text("value").notNull(),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type AppStateRow = typeof appState.$inferSelect;

export const deviceSettings = sqliteTable("settings", {
  key: text("key").primaryKey(),
  value: text("value").notNull(),
});

export type DeviceSettingRow = typeof deviceSettings.$inferSelect;

export const modelPricing = sqliteTable("model_pricing", {
  modelId: text("model_id").primaryKey(),
  inputPricePerM: real("input_price_per_m").notNull().default(0),
  outputPricePerM: real("output_price_per_m").notNull().default(0),
  isLocal: int("is_local").notNull().default(0),
  updatedAt: int("updated_at")
    .$defaultFn(() => Date.now())
    .$onUpdateFn(() => Date.now()),
});

export type ModelPricingRow = typeof modelPricing.$inferSelect;

export const orgSkills = sqliteTable(
  "org_skills",
  {
    orgSkillId: text("org_skill_id").primaryKey(),
    sourceSkillId: text("source_skill_id").notNull(),
    submittedBy: text("submitted_by").notNull(),
    visibility: text("visibility")
      .$type<"public" | "department" | "private">()
      .notNull()
      .default("private"),
    version: int("version").notNull().default(1),
    applicableConditions: text("applicable_conditions").notNull().default(""),
    orgId: text("org_id").notNull().default(""),
    departmentId: text("department_id").notNull().default(""),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    submittedByIdx: index("org_skills_submitted_by_idx").on(t.submittedBy),
    visibilityIdx: index("org_skills_visibility_idx").on(t.visibility),
    orgIdIdx: index("org_skills_org_id_idx").on(t.orgId),
  }),
);

export type OrgSkillRow = typeof orgSkills.$inferSelect;

export const orgSkillVersions = sqliteTable(
  "org_skill_versions",
  {
    orgSkillId: text("org_skill_id").notNull(),
    version: int("version").notNull(),
    content: text("content").notNull(),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    pk: uniqueIndex("org_skill_versions_pk").on(t.orgSkillId, t.version),
  }),
);

export type OrgSkillVersionRow = typeof orgSkillVersions.$inferSelect;

export const orgRules = sqliteTable(
  "org_rules",
  {
    ruleId: text("rule_id").primaryKey(),
    orgId: text("org_id").notNull().default(""),
    departmentId: text("department_id").notNull().default(""),
    dimension: text("dimension").notNull(),
    pattern: text("pattern").notNull(),
    action: text("action").notNull(),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    orgIdIdx: index("org_rules_org_id_idx").on(t.orgId),
    dimensionIdx: index("org_rules_dimension_idx").on(t.dimension),
  }),
);

export type OrgRuleRow = typeof orgRules.$inferSelect;

export const orgSharedMemories = sqliteTable(
  "org_shared_memories",
  {
    id: int("id").primaryKey({ autoIncrement: true }),
    sourceMemoryId: int("source_memory_id").notNull(),
    content: text("content").notNull(),
    category: text("category").notNull().default("fact"),
    tags: text("tags").notNull().default("[]"),
    orgScope: text("org_scope").$type<"public" | "department" | "project">().notNull(),
    orgId: text("org_id").notNull().default(""),
    departmentId: text("department_id").notNull().default(""),
    projectId: text("project_id").notNull().default(""),
    sharedBy: text("shared_by").notNull(),
    contentHash: text("content_hash"),
    embedding: text("embedding"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    orgIdIdx: index("org_shared_memories_org_id_idx").on(t.orgId),
    orgScopeIdx: index("org_shared_memories_org_scope_idx").on(t.orgScope),
    sharedByIdx: index("org_shared_memories_shared_by_idx").on(t.sharedBy),
  }),
);

export type OrgSharedMemoryRow = typeof orgSharedMemories.$inferSelect;

/**
 * 组织实体。单机闭环下 orgId 仍由 UI / 外部传入，但必须在这里登记才能通过角色校验。
 * `source` 标记来源：`local` = 用户显式创建；`legacy` = 迁移时按存量共享数据自动补建。
 */
export const orgs = sqliteTable(
  "orgs",
  {
    orgId: text("org_id").primaryKey(),
    name: text("name").notNull().default(""),
    source: text("source").$type<"local" | "legacy">().notNull().default("local"),
    createdBy: text("created_by").notNull().default(""),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    sourceIdx: index("orgs_source_idx").on(t.source),
  }),
);

export type OrgRow = typeof orgs.$inferSelect;

/**
 * 组织成员。身份绑定本机 `accounts.account_id`，可空 `externalMemberId` 为将来云端接入预留
 * （单人设备上的 guest 也算一个账号）。三层归属：org → department → project。
 * `role` 是组织级角色；部门/项目权限由 `departmentId` / `projectIds` 的归属范围决定。
 */
export const orgMembers = sqliteTable(
  "org_members",
  {
    memberId: text("member_id").primaryKey(),
    orgId: text("org_id").notNull(),
    accountId: text("account_id").notNull(),
    externalMemberId: text("external_member_id").notNull().default(""),
    role: text("role").$type<"owner" | "admin" | "member">().notNull().default("member"),
    departmentId: text("department_id").notNull().default(""),
    /** JSON 数组：该成员可参与的项目 ID；空数组 = 不限项目。 */
    projectIds: text("project_ids").notNull().default("[]"),
    status: text("status").$type<"active" | "disabled">().notNull().default("active"),
    /** 跨机信令令牌的 SHA-256（明文只在签发时返回一次，库里不存明文）。 */
    signalTokenHash: text("signal_token_hash").notNull().default(""),
    signalTokenIssuedAt: int("signal_token_issued_at"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    orgAccountUnique: uniqueIndex("org_members_org_account_unique").on(t.orgId, t.accountId),
    signalTokenHashIdx: index("org_members_signal_token_hash_idx").on(t.signalTokenHash),
    orgIdx: index("org_members_org_idx").on(t.orgId),
    accountIdx: index("org_members_account_idx").on(t.accountId),
    roleIdx: index("org_members_role_idx").on(t.role),
  }),
);

export type OrgMemberRow = typeof orgMembers.$inferSelect;

/** 部门 / 项目归属表：让 departmentId / projectId 从自由字符串变成可校验的实体。 */
export const orgUnits = sqliteTable(
  "org_units",
  {
    unitId: text("unit_id").primaryKey(),
    orgId: text("org_id").notNull(),
    type: text("type").$type<"department" | "project">().notNull(),
    parentId: text("parent_id").notNull().default(""),
    name: text("name").notNull(),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    orgTypeIdx: index("org_units_org_type_idx").on(t.orgId, t.type),
    parentIdx: index("org_units_parent_idx").on(t.parentId),
  }),
);

export type OrgUnitRow = typeof orgUnits.$inferSelect;

/**
 * 组织共享任务：团队可见的任务池。和账号库里的 swarm_tasks 分开——
 * swarm_tasks 是端侧群体协商的本地编排产物，这里才是跨账号（本机多账号）共享的任务。
 * 所有读写必须经 org-access 的角色门禁。
 */
export const orgTasks = sqliteTable(
  "org_tasks",
  {
    taskId: text("task_id").primaryKey(),
    orgId: text("org_id").notNull(),
    description: text("description").notNull(),
    subtasks: text("subtasks").notNull().default("[]"),
    teamContext: text("team_context").notNull().default("{}"),
    status: text("status")
      .$type<"pending" | "in_progress" | "awaiting_review" | "completed" | "failed">()
      .notNull()
      .default("pending"),
    createdBy: text("created_by").notNull(),
    assigneeAccountId: text("assignee_account_id").notNull().default(""),
    departmentId: text("department_id").notNull().default(""),
    projectId: text("project_id").notNull().default(""),
    conversationId: int("conversation_id"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
    updatedAt: int("updated_at")
      .$defaultFn(() => Date.now())
      .$onUpdateFn(() => Date.now()),
  },
  (t) => ({
    orgIdx: index("org_tasks_org_idx").on(t.orgId),
    statusIdx: index("org_tasks_status_idx").on(t.status),
    assigneeIdx: index("org_tasks_assignee_idx").on(t.assigneeAccountId),
    conversationIdx: index("org_tasks_conversation_idx").on(t.conversationId),
  }),
);

export type OrgTaskRow = typeof orgTasks.$inferSelect;

/**
 * 任务变更审计：append-only，任务池的每次写操作留一条。
 * 和 org_tasks 分开存的原因：任务行会被反复覆盖，历史不能跟着被覆盖掉。
 */
export const orgTaskEvents = sqliteTable(
  "org_task_events",
  {
    eventId: text("event_id").primaryKey(),
    orgId: text("org_id").notNull(),
    taskId: text("task_id").notNull(),
    action: text("action").$type<"created" | "claimed" | "status_changed" | "assigned">().notNull(),
    actorAccountId: text("actor_account_id").notNull().default(""),
    fromStatus: text("from_status").notNull().default(""),
    toStatus: text("to_status").notNull().default(""),
    detail: text("detail").notNull().default("{}"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    taskIdx: index("org_task_events_task_idx").on(t.taskId),
    orgIdx: index("org_task_events_org_idx").on(t.orgId, t.createdAt),
  }),
);

export type OrgTaskEventRow = typeof orgTaskEvents.$inferSelect;


/**
 * Agent 动态注册的类型：持久化到设备库，重启后恢复。
 * 预置类型（explore/general/review）不落库，代码里定义，避免版本升级产生冲突。
 */
export const agentTypes = sqliteTable(
  "agent_types",
  {
    name: text("name").primaryKey(),
    description: text("description").notNull(),
    systemPromptTemplate: text("system_prompt_template").notNull(),
    allowedTools: text("allowed_tools").notNull().default("[]"),
    forbiddenTools: text("forbidden_tools").notNull().default("[]"),
    readOnly: int("read_only").notNull().default(0),
    createdBy: text("created_by").notNull().default("agent"),
    createdAt: int("created_at").$defaultFn(() => Date.now()),
  },
  (t) => ({
    createdByIdx: index("agent_types_created_by_idx").on(t.createdBy),
  }),
);

export type AgentTypeRow = typeof agentTypes.$inferSelect;

export type DeviceDB = {
  cloud_providers: typeof deviceCloudProviders;
  mcp_servers: typeof deviceMcpServers;
  accounts: typeof accounts;
  app_state: typeof appState;
  settings: typeof deviceSettings;
  model_pricing: typeof modelPricing;
  org_skills: typeof orgSkills;
  org_skill_versions: typeof orgSkillVersions;
  org_rules: typeof orgRules;
  org_shared_memories: typeof orgSharedMemories;
  orgs: typeof orgs;
  org_members: typeof orgMembers;
  org_units: typeof orgUnits;
  org_tasks: typeof orgTasks;
  org_task_events: typeof orgTaskEvents;
  agent_types: typeof agentTypes;
};
