-- 组织任务变更审计：谁、什么时候、把任务从什么状态改成了什么状态。
-- 只追加不修改（append-only），任务本身被删也不删这里的历史。
CREATE TABLE `org_task_events` (
	`event_id` text PRIMARY KEY NOT NULL,
	`org_id` text NOT NULL,
	`task_id` text NOT NULL,
	`action` text NOT NULL,
	`actor_account_id` text DEFAULT '' NOT NULL,
	`from_status` text DEFAULT '' NOT NULL,
	`to_status` text DEFAULT '' NOT NULL,
	`detail` text DEFAULT '{}' NOT NULL,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `org_task_events_task_idx` ON `org_task_events`(`task_id`);
--> statement-breakpoint
CREATE INDEX `org_task_events_org_idx` ON `org_task_events`(`org_id`, `created_at`);
