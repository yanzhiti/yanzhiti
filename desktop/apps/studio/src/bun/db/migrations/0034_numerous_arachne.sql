-- 记忆演化层 + Skill 效果回流 + 决策编排账本
--
-- 注意：drizzle-kit 生成时因 meta 缺 0033_snapshot，把 0033 已有的
-- agent_feedback / agent_trajectories / agent_mined_skills / agent_evolution_runs
-- 与 0032 已有的 agent_events.tool_call_id 又生成了一遍。已手工剔除重复项，
-- 只保留本次新增（重跑这四张 CREATE TABLE 会让 migrate 因"表已存在"失败）。
CREATE TABLE `agent_decisions` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`trace_id` text NOT NULL,
	`conversation_id` integer,
	`decision` text NOT NULL,
	`safety_preserved` integer DEFAULT 1 NOT NULL,
	`branches` text,
	`guidance` text,
	`input_digest` text,
	`error` text,
	`created_at` integer
);
--> statement-breakpoint
CREATE INDEX `agent_decisions_trace_id_idx` ON `agent_decisions` (`trace_id`);--> statement-breakpoint
CREATE INDEX `agent_decisions_created_at_idx` ON `agent_decisions` (`created_at`);--> statement-breakpoint
CREATE INDEX `agent_decisions_decision_idx` ON `agent_decisions` (`decision`);--> statement-breakpoint
CREATE TABLE `memory_reflections` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`trigger` text NOT NULL,
	`conflict_with_id` integer,
	`conflict_with_text` text,
	`new_memory_id` integer,
	`resolved_action` text,
	`weight_before` real,
	`weight_after` real,
	`trace` text,
	`created_at` integer
);
--> statement-breakpoint
CREATE INDEX `memory_reflections_conflict_idx` ON `memory_reflections` (`conflict_with_id`);--> statement-breakpoint
CREATE INDEX `memory_reflections_created_idx` ON `memory_reflections` (`created_at`);--> statement-breakpoint
CREATE TABLE `skill_usage` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`skill_id` text NOT NULL,
	`conversation_id` integer,
	`outcome` text DEFAULT 'used' NOT NULL,
	`note` text,
	`created_at` integer
);
--> statement-breakpoint
CREATE INDEX `skill_usage_skill_id_idx` ON `skill_usage` (`skill_id`);--> statement-breakpoint
CREATE INDEX `skill_usage_created_at_idx` ON `skill_usage` (`created_at`);--> statement-breakpoint
ALTER TABLE `memories` ADD `weight` real DEFAULT 1 NOT NULL;--> statement-breakpoint
ALTER TABLE `memories` ADD `recall_count` integer DEFAULT 0 NOT NULL;--> statement-breakpoint
ALTER TABLE `memories` ADD `reflection_verified` integer DEFAULT 0 NOT NULL;--> statement-breakpoint
ALTER TABLE `memories` ADD `instinct` integer DEFAULT 0 NOT NULL;--> statement-breakpoint
ALTER TABLE `memories` ADD `refractory_until` integer DEFAULT 0 NOT NULL;--> statement-breakpoint
CREATE INDEX `memories_instinct_idx` ON `memories` (`instinct`);
