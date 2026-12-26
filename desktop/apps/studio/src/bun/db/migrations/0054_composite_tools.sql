-- 元工具编译器：从轨迹挖掘高频工具调用序列，编译成复合工具。
-- composite_tools: 编译出的复合工具定义（工具名序列 + 参数模板 + 支持度/置信度）。
CREATE TABLE `composite_tools` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`name` text NOT NULL,
	`description` text,
	`steps` text NOT NULL,
	`intent` text,
	`support` integer NOT NULL DEFAULT 0,
	`confidence` real NOT NULL DEFAULT 0,
	`adopted` integer NOT NULL DEFAULT 0,
	`created_at` integer DEFAULT (CURRENT_TIMESTAMP),
	`adopted_at` integer
);
--> statement-breakpoint
CREATE UNIQUE INDEX `composite_tools_name_idx` ON `composite_tools` (`name`);
--> statement-breakpoint
CREATE INDEX `composite_tools_intent_idx` ON `composite_tools` (`intent`);
--> statement-breakpoint
CREATE INDEX `composite_tools_adopted_idx` ON `composite_tools` (`adopted`);