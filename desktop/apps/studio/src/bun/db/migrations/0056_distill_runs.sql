-- 蒸馏级联训练记录（对齐文档 P3 第 9 条）。
-- distill_runs: 每次蒸馏训练的完整生命周期记录。
-- 级联思路：兜底对积累 → 导出 JSONL → 触发外部训练管线 → 新模型 → 本地能力提升 → 兜底减少。
CREATE TABLE `distill_runs` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`status` text NOT NULL DEFAULT 'pending',
	`pairs_count` integer NOT NULL DEFAULT 0,
	`data_path` text,
	`output_path` text,
	`command` text NOT NULL,
	`pid` integer,
	`stdout` text,
	`stderr` text,
	`exit_code` integer,
	`started_at` integer,
	`finished_at` integer,
	`created_at` integer DEFAULT (CURRENT_TIMESTAMP)
);
--> statement-breakpoint
CREATE INDEX `distill_runs_status_idx` ON `distill_runs` (`status`);
--> statement-breakpoint
CREATE INDEX `distill_runs_created_at_idx` ON `distill_runs` (`created_at`);