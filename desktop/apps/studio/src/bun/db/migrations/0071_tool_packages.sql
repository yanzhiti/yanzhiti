-- 自建 MCP 工具包元数据：独立表，不碰 mcp_servers 的列结构。
-- 工具本身仍以普通 MCP server 存在于 mcp_servers，通过 server_id 关联。
CREATE TABLE `tool_packages` (
	`package_id` text PRIMARY KEY NOT NULL,
	`server_id` integer NOT NULL,
	`source` text DEFAULT 'generated' NOT NULL,
	`manifest_hash` text DEFAULT '' NOT NULL,
	`exposed_via_gateway` integer DEFAULT 0 NOT NULL,
	`created_at` integer DEFAULT (unixepoch() * 1000),
	`updated_at` integer DEFAULT (unixepoch() * 1000)
);
--> statement-breakpoint
CREATE INDEX `tool_packages_server_idx` ON `tool_packages`(`server_id`);
