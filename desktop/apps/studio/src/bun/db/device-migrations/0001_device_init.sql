CREATE TABLE `cloud_providers` (
	`id` text PRIMARY KEY NOT NULL,
	`name` text NOT NULL,
	`vendor` text NOT NULL DEFAULT '',
	`base_url` text NOT NULL DEFAULT '',
	`api_key` text NOT NULL DEFAULT '',
	`models` text NOT NULL DEFAULT '[]',
	`enabled` integer NOT NULL DEFAULT 0,
	`video_api` text NOT NULL DEFAULT '',
	`last_used_at` integer NOT NULL DEFAULT 0,
	`key_fingerprint` text NOT NULL DEFAULT '',
	`expires_at` integer NOT NULL DEFAULT 0,
	`created_at` integer,
	`updated_at` integer
);
--> statement-breakpoint
CREATE TABLE `mcp_servers` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`name` text NOT NULL,
	`type` text NOT NULL DEFAULT 'stdio',
	`command` text NOT NULL DEFAULT '',
	`args` text NOT NULL DEFAULT '[]',
	`url` text NOT NULL DEFAULT '',
	`headers` text NOT NULL DEFAULT '{}',
	`env` text NOT NULL DEFAULT '{}',
	`enabled` integer NOT NULL DEFAULT 1,
	`created_at` integer,
	`updated_at` integer
);
--> statement-breakpoint
CREATE TABLE `accounts` (
	`account_id` text PRIMARY KEY NOT NULL,
	`external_id` text NOT NULL DEFAULT '',
	`display_name` text NOT NULL DEFAULT '',
	`status` text NOT NULL DEFAULT 'active',
	`created_at` integer,
	`last_used_at` integer
);
--> statement-breakpoint
CREATE INDEX `accounts_external_id_idx` ON `accounts`(`external_id`);
--> statement-breakpoint
CREATE INDEX `accounts_status_idx` ON `accounts`(`status`);
--> statement-breakpoint
CREATE INDEX `accounts_display_name_idx` ON `accounts`(`display_name`);
--> statement-breakpoint
CREATE INDEX `accounts_created_at_idx` ON `accounts`(`created_at`);
--> statement-breakpoint
CREATE INDEX `accounts_last_used_at_idx` ON `accounts`(`last_used_at`);
--> statement-breakpoint
CREATE TABLE `app_state` (
	`key` text PRIMARY KEY NOT NULL,
	`value` text NOT NULL,
	`updated_at` integer
);
--> statement-breakpoint
CREATE TABLE `settings` (
	`key` text PRIMARY KEY NOT NULL,
	`value` text NOT NULL
);
--> statement-breakpoint
CREATE TABLE `model_pricing` (
	`model_id` text PRIMARY KEY NOT NULL,
	`input_price_per_m` real NOT NULL DEFAULT 0,
	`output_price_per_m` real NOT NULL DEFAULT 0,
	`is_local` integer NOT NULL DEFAULT 0,
	`updated_at` integer
);
--> statement-breakpoint
CREATE TABLE `org_skills` (
	`org_skill_id` text PRIMARY KEY NOT NULL,
	`source_skill_id` text NOT NULL,
	`submitted_by` text NOT NULL,
	`visibility` text NOT NULL DEFAULT 'private',
	`version` integer NOT NULL DEFAULT 1,
	`applicable_conditions` text NOT NULL DEFAULT '',
	`org_id` text NOT NULL DEFAULT '',
	`department_id` text NOT NULL DEFAULT '',
	`created_at` integer
);
--> statement-breakpoint
CREATE INDEX `org_skills_submitted_by_idx` ON `org_skills`(`submitted_by`);
--> statement-breakpoint
CREATE INDEX `org_skills_visibility_idx` ON `org_skills`(`visibility`);
--> statement-breakpoint
CREATE INDEX `org_skills_org_id_idx` ON `org_skills`(`org_id`);
--> statement-breakpoint
CREATE TABLE `org_skill_versions` (
	`org_skill_id` text NOT NULL,
	`version` integer NOT NULL,
	`content` text NOT NULL,
	`created_at` integer
);
--> statement-breakpoint
CREATE UNIQUE INDEX `org_skill_versions_pk` ON `org_skill_versions`(`org_skill_id`,`version`);
--> statement-breakpoint
CREATE TABLE `org_rules` (
	`rule_id` text PRIMARY KEY NOT NULL,
	`org_id` text NOT NULL DEFAULT '',
	`department_id` text NOT NULL DEFAULT '',
	`dimension` text NOT NULL,
	`pattern` text NOT NULL,
	`action` text NOT NULL,
	`created_at` integer
);
--> statement-breakpoint
CREATE INDEX `org_rules_org_id_idx` ON `org_rules`(`org_id`);
--> statement-breakpoint
CREATE INDEX `org_rules_dimension_idx` ON `org_rules`(`dimension`);