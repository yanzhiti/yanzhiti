-- B3-T4: 组织共享记忆表（跨账号共享的记忆副本，存在设备库）
CREATE TABLE `org_shared_memories` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`source_memory_id` integer NOT NULL,
	`content` text NOT NULL,
	`category` text DEFAULT 'fact' NOT NULL,
	`tags` text DEFAULT '[]' NOT NULL,
	`org_scope` text NOT NULL,
	`org_id` text DEFAULT '' NOT NULL,
	`department_id` text DEFAULT '' NOT NULL,
	`project_id` text DEFAULT '' NOT NULL,
	`shared_by` text NOT NULL,
	`content_hash` text,
	`embedding` text,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `org_shared_memories_org_id_idx` ON `org_shared_memories`(`org_id`);
--> statement-breakpoint
CREATE INDEX `org_shared_memories_org_scope_idx` ON `org_shared_memories`(`org_scope`);
--> statement-breakpoint
CREATE INDEX `org_shared_memories_shared_by_idx` ON `org_shared_memories`(`shared_by`);