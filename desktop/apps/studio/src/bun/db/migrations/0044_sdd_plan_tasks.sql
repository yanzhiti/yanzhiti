-- SDD 规格化（对齐码道 SDD 模式）：agent_plans 升级为结构化规格 +
-- 新表 agent_plan_tasks（一份批准的规格可派生 N 个并行执行会话）。
ALTER TABLE `agent_plans` ADD `version` integer NOT NULL DEFAULT 1;
--> statement-breakpoint
ALTER TABLE `agent_plans` ADD `status` text NOT NULL DEFAULT 'draft';
--> statement-breakpoint
CREATE TABLE `agent_plan_tasks` (
  `id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
  `plan_conversation_id` integer NOT NULL,
  `conversation_id` integer NOT NULL,
  `title` text NOT NULL,
  `body` text NOT NULL DEFAULT '',
  `status` text NOT NULL DEFAULT 'queued',
  `error` text,
  `sort_order` integer NOT NULL DEFAULT 0,
  `created_at` integer,
  `updated_at` integer
);
--> statement-breakpoint
CREATE UNIQUE INDEX `agent_plan_tasks_conversation_unique` ON `agent_plan_tasks` (`conversation_id`);
--> statement-breakpoint
CREATE INDEX `agent_plan_tasks_plan_idx` ON `agent_plan_tasks` (`plan_conversation_id`);