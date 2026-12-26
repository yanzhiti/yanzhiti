-- 质量回归用例表（Palantir 启示 13：Bench-making over Bench-maxxing）
-- 从 skill_usage 的 failure 记录转化（P1b）或手动创建，
-- 供 benchmark quality 模式（P0）跑质量回归。
CREATE TABLE IF NOT EXISTS `quality_cases` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `source` text NOT NULL DEFAULT 'manual',
  `skill_id` text,
  `skill_usage_id` integer,
  `input` text NOT NULL,
  `expected` text,
  `note` text,
  `annotated` integer NOT NULL DEFAULT 0,
  `last_result` text,
  `last_run_id` integer,
  `created_at` integer,
  `updated_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `quality_cases_skill_id_idx` ON `quality_cases` (`skill_id`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `quality_cases_annotated_idx` ON `quality_cases` (`annotated`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `quality_cases_source_idx` ON `quality_cases` (`source`);