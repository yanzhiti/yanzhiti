-- B6: 端侧基座整合表

-- B6-T4: wechat_messages
CREATE TABLE `wechat_messages` (
	`message_id` text PRIMARY KEY NOT NULL,
	`session_id` text NOT NULL,
	`signature` text NOT NULL,
	`at_mention` integer DEFAULT 0 NOT NULL,
	`persist_status` text DEFAULT 'pending' NOT NULL,
	`content` text DEFAULT '' NOT NULL,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `wechat_messages_session_id_idx` ON `wechat_messages`(`session_id`);
--> statement-breakpoint
CREATE INDEX `wechat_messages_persist_status_idx` ON `wechat_messages`(`persist_status`);
--> statement-breakpoint

-- B6-T6: swarm_tasks
CREATE TABLE `swarm_tasks` (
	`task_id` text PRIMARY KEY NOT NULL,
	`description` text NOT NULL,
	`subtasks` text DEFAULT '[]' NOT NULL,
	`team_context` text DEFAULT '{}' NOT NULL,
	`status` text DEFAULT 'pending' NOT NULL,
	`conversation_id` integer,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `swarm_tasks_conversation_id_idx` ON `swarm_tasks`(`conversation_id`);
--> statement-breakpoint
CREATE INDEX `swarm_tasks_status_idx` ON `swarm_tasks`(`status`);
--> statement-breakpoint

-- B6-T6: swarm_trajectories
CREATE TABLE `swarm_trajectories` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`task_id` text NOT NULL,
	`content` text DEFAULT '' NOT NULL,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `swarm_trajectories_task_id_idx` ON `swarm_trajectories`(`task_id`);
--> statement-breakpoint
CREATE INDEX `swarm_trajectories_created_at_idx` ON `swarm_trajectories`(`created_at`);
--> statement-breakpoint

-- B6-T9: pr_deliveries
CREATE TABLE `pr_deliveries` (
	`pr_url` text PRIMARY KEY NOT NULL,
	`issue_source` text DEFAULT '' NOT NULL,
	`ci_status` text DEFAULT 'pending' NOT NULL,
	`review_status` text DEFAULT 'pending' NOT NULL,
	`auto_fix_attempts` integer DEFAULT 0 NOT NULL,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `pr_deliveries_issue_source_idx` ON `pr_deliveries`(`issue_source`);
--> statement-breakpoint
CREATE INDEX `pr_deliveries_ci_status_idx` ON `pr_deliveries`(`ci_status`);
--> statement-breakpoint

-- B6-T11: hitl_review_items
CREATE TABLE `hitl_review_items` (
	`item_id` text PRIMARY KEY NOT NULL,
	`kind` text NOT NULL,
	`conversation_id` integer,
	`risk` text DEFAULT 'medium' NOT NULL,
	`review_status` text DEFAULT 'pending' NOT NULL,
	`context` text DEFAULT '{}' NOT NULL,
	`timeout` integer,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `hitl_review_items_conversation_id_idx` ON `hitl_review_items`(`conversation_id`);
--> statement-breakpoint
CREATE INDEX `hitl_review_items_review_status_idx` ON `hitl_review_items`(`review_status`);
--> statement-breakpoint
CREATE INDEX `hitl_review_items_created_at_idx` ON `hitl_review_items`(`created_at`);