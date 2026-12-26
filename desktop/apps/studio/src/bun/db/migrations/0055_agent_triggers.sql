-- 外部事件触发源（对齐文档 P2 第 6 条）。
-- agent_triggers: 触发源配置（webhook/file-watch/mail-idle），触发时运行关联自动化或直接指令。
CREATE TABLE `agent_triggers` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`name` text NOT NULL,
	`type` text NOT NULL,
	`config` text NOT NULL,
	`automation_id` integer,
	`instructions` text,
	`workspace` text,
	`enabled` integer NOT NULL DEFAULT 1,
	`last_fired_at` integer,
	`fire_count` integer NOT NULL DEFAULT 0,
	`created_at` integer DEFAULT (CURRENT_TIMESTAMP)
);
--> statement-breakpoint
CREATE INDEX `agent_triggers_type_idx` ON `agent_triggers` (`type`);
--> statement-breakpoint
CREATE INDEX `agent_triggers_enabled_idx` ON `agent_triggers` (`enabled`);
--> statement-breakpoint
CREATE INDEX `agent_triggers_automation_id_idx` ON `agent_triggers` (`automation_id`);