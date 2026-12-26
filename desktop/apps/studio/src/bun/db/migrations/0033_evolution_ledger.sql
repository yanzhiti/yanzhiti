CREATE TABLE `agent_feedback` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`kind` text NOT NULL,
	`conversation_id` integer,
	`message_id` integer,
	`tool_name` text,
	`rating` integer,
	`is_negative` integer DEFAULT 0 NOT NULL,
	`comment` text,
	`created_at` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX `agent_feedback_kind_idx` ON `agent_feedback` (`kind`);--> statement-breakpoint
CREATE INDEX `agent_feedback_negative_idx` ON `agent_feedback` (`is_negative`);--> statement-breakpoint
CREATE TABLE `agent_trajectories` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`intent` text NOT NULL,
	`intent_text` text,
	`steps` text,
	`ok` integer DEFAULT 1 NOT NULL,
	`rating` integer,
	`error` text,
	`conversation_id` integer,
	`created_at` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX `agent_trajectories_intent_idx` ON `agent_trajectories` (`intent`);--> statement-breakpoint
CREATE TABLE `agent_mined_skills` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`skill_id` text NOT NULL,
	`intent` text NOT NULL,
	`steps` text NOT NULL,
	`anti_patterns` text,
	`support` integer DEFAULT 0 NOT NULL,
	`confidence` real DEFAULT 0 NOT NULL,
	`adopted` integer DEFAULT 0 NOT NULL,
	`created_at` integer NOT NULL,
	`adopted_at` integer
);
--> statement-breakpoint
CREATE UNIQUE INDEX `agent_mined_skills_skill_id_unique` ON `agent_mined_skills` (`skill_id`);--> statement-breakpoint
CREATE TABLE `agent_evolution_runs` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`round` integer NOT NULL,
	`phase` text NOT NULL,
	`used_model` integer DEFAULT 0 NOT NULL,
	`conclusion` text,
	`detail` text,
	`created_at` integer NOT NULL
);
