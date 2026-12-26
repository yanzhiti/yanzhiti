-- Agent 动态注册类型持久化（重启后恢复，预置类型仍由代码定义）。
CREATE TABLE `agent_types` (
	`name` text PRIMARY KEY NOT NULL,
	`description` text NOT NULL,
	`system_prompt_template` text NOT NULL,
	`allowed_tools` text DEFAULT '[]' NOT NULL,
	`forbidden_tools` text DEFAULT '[]' NOT NULL,
	`read_only` integer DEFAULT 0 NOT NULL,
	`created_by` text DEFAULT 'agent' NOT NULL,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `agent_types_created_by_idx` ON `agent_types`(`created_by`);
