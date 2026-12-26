-- ═══════════════════════════════════════════════════════════════
-- 自进化升级：六大新模块的 5 张数据表
-- 对应 docs/self-evolution-upgrade-plan.md 的模块 A/C/D/F
-- ═══════════════════════════════════════════════════════════════

-- 模块 A：实时反思条目（Reflexion+，跨任务教训注入）
CREATE TABLE IF NOT EXISTS `reflection_entries` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`task_signature` text NOT NULL,
	`failure_kind` text NOT NULL,
	`reflection_text` text NOT NULL,
	`source_detail` text,
	`resolved` integer DEFAULT 0 NOT NULL,
	`used_count` integer DEFAULT 0 NOT NULL,
	`created_at` integer NOT NULL,
	`expires_at` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `reflection_entries_task_signature_idx` ON `reflection_entries` (`task_signature`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `reflection_entries_resolved_idx` ON `reflection_entries` (`resolved`);
--> statement-breakpoint

-- 模块 C：harness 配置版本（元代理变更的版本化快照，可回滚）
CREATE TABLE IF NOT EXISTS `harness_versions` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`version_id` text NOT NULL,
	`parent_version` text,
	`config_snapshot` text NOT NULL,
	`change_summary` text,
	`change_diff` text,
	`active` integer DEFAULT 0 NOT NULL,
	`created_at` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `harness_versions_version_id_idx` ON `harness_versions` (`version_id`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `harness_versions_active_idx` ON `harness_versions` (`active`);
--> statement-breakpoint

-- 模块 C：元代理提案（只提案不执行，走 governance 审批）
CREATE TABLE IF NOT EXISTS `meta_proposals` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`proposal_id` text NOT NULL,
	`proposal_type` text NOT NULL,
	`content` text NOT NULL,
	`expected_effect` text,
	`verification_method` text,
	`status` text DEFAULT 'pending' NOT NULL,
	`reviewer_note` text,
	`harness_version` text,
	`round` integer,
	`created_at` integer NOT NULL,
	`reviewed_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `meta_proposals_status_idx` ON `meta_proposals` (`status`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `meta_proposals_type_idx` ON `meta_proposals` (`proposal_type`);
--> statement-breakpoint

-- 模块 D：提示段版本（只进化指导段，不动核心安全约束）
CREATE TABLE IF NOT EXISTS `prompt_versions` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`segment_id` text NOT NULL,
	`version_id` text NOT NULL,
	`parent_version` text,
	`content` text NOT NULL,
	`change_reason` text,
	`ab_test_result` text,
	`locked` integer DEFAULT 0 NOT NULL,
	`active` integer DEFAULT 0 NOT NULL,
	`created_at` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `prompt_versions_segment_idx` ON `prompt_versions` (`segment_id`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `prompt_versions_active_idx` ON `prompt_versions` (`active`);
--> statement-breakpoint

-- 模块 F：跨会话经验池（策略层洞察，与技能挖掘的动作层互补）
CREATE TABLE IF NOT EXISTS `experience_pool` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`pattern` text NOT NULL,
	`strategy` text NOT NULL,
	`domain` text,
	`source_conversation` integer,
	`success_count` integer DEFAULT 1 NOT NULL,
	`last_used` integer,
	`created_at` integer NOT NULL,
	`expires_at` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `experience_pool_pattern_idx` ON `experience_pool` (`pattern`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `experience_pool_success_idx` ON `experience_pool` (`success_count`);