-- 知识库文件夹挂载：把一个本地文件夹绑定给知识库，
-- 之后文件夹内的文件变化（新增/修改/删除）自动增量摄取。
-- 参考 ChatGLM 桌面版 mount/index.js 的数据模型（简化为 kb × folder 二维）。
CREATE TABLE `kb_mounts` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`kb_id` integer NOT NULL,
	`folder_path` text NOT NULL,
	`enabled` integer NOT NULL DEFAULT 1,
	`last_sync_at` integer,
	`file_count` integer NOT NULL DEFAULT 0,
	`created_at` integer DEFAULT (CURRENT_TIMESTAMP),
	`updated_at` integer DEFAULT (CURRENT_TIMESTAMP)
);
--> statement-breakpoint
CREATE INDEX `kb_mounts_kb_id_idx` ON `kb_mounts` (`kb_id`);
--> statement-breakpoint
CREATE UNIQUE INDEX `kb_mounts_kb_folder_idx` ON `kb_mounts` (`kb_id`, `folder_path`);