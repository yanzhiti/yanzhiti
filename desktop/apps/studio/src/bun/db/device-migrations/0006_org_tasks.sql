-- 组织共享任务池：团队可见 / 认领 / 状态流转。
CREATE TABLE `org_tasks` (
	`task_id` text PRIMARY KEY NOT NULL,
	`org_id` text NOT NULL,
	`description` text NOT NULL,
	`subtasks` text DEFAULT '[]' NOT NULL,
	`team_context` text DEFAULT '{}' NOT NULL,
	`status` text DEFAULT 'pending' NOT NULL,
	`created_by` text NOT NULL,
	`assignee_account_id` text DEFAULT '' NOT NULL,
	`department_id` text DEFAULT '' NOT NULL,
	`project_id` text DEFAULT '' NOT NULL,
	`conversation_id` integer,
	`created_at` integer DEFAULT (unixepoch() * 1000),
	`updated_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `org_tasks_org_idx` ON `org_tasks`(`org_id`);
--> statement-breakpoint
CREATE INDEX `org_tasks_status_idx` ON `org_tasks`(`status`);
--> statement-breakpoint
CREATE INDEX `org_tasks_assignee_idx` ON `org_tasks`(`assignee_account_id`);
--> statement-breakpoint
CREATE INDEX `org_tasks_conversation_idx` ON `org_tasks`(`conversation_id`);
