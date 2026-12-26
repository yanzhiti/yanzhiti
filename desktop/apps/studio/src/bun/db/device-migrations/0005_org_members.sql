-- 组织成员与归属：给 orgId 补真实实体与角色校验的数据基础。
CREATE TABLE `orgs` (
	`org_id` text PRIMARY KEY NOT NULL,
	`name` text DEFAULT '' NOT NULL,
	`source` text DEFAULT 'local' NOT NULL,
	`created_by` text DEFAULT '' NOT NULL,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `orgs_source_idx` ON `orgs`(`source`);
--> statement-breakpoint
CREATE TABLE `org_members` (
	`member_id` text PRIMARY KEY NOT NULL,
	`org_id` text NOT NULL,
	`account_id` text NOT NULL,
	`external_member_id` text DEFAULT '' NOT NULL,
	`role` text DEFAULT 'member' NOT NULL,
	`department_id` text DEFAULT '' NOT NULL,
	`project_ids` text DEFAULT '[]' NOT NULL,
	`status` text DEFAULT 'active' NOT NULL,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE UNIQUE INDEX `org_members_org_account_unique` ON `org_members`(`org_id`, `account_id`);
--> statement-breakpoint
CREATE INDEX `org_members_org_idx` ON `org_members`(`org_id`);
--> statement-breakpoint
CREATE INDEX `org_members_account_idx` ON `org_members`(`account_id`);
--> statement-breakpoint
CREATE INDEX `org_members_role_idx` ON `org_members`(`role`);
--> statement-breakpoint
CREATE TABLE `org_units` (
	`unit_id` text PRIMARY KEY NOT NULL,
	`org_id` text NOT NULL,
	`type` text NOT NULL,
	`parent_id` text DEFAULT '' NOT NULL,
	`name` text NOT NULL,
	`created_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `org_units_org_type_idx` ON `org_units`(`org_id`, `type`);
--> statement-breakpoint
CREATE INDEX `org_units_parent_idx` ON `org_units`(`parent_id`);
