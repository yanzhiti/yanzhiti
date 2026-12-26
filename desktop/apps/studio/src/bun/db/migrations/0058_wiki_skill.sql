-- WikiSkill 维基层：结构化经验文档（永不回滚，只增不改不删）
-- 对齐 Google Research《WikiSkill》(Tang 等, 2026) 的中间层：
-- 把原始轨迹里成功做法/翻车原因整理成一篇篇小文档，每条记一个具体毛病或好用的招数 + 绕过去的办法。
-- 与 experience_pool 的区别：experience_pool 是平铺策略条目（pattern+strategy+successCount），
-- experience_wiki 是结构化文档（title+body+kind+verifiedCount），且明确"只增不改不删"。
CREATE TABLE IF NOT EXISTS `experience_wiki` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`pattern` text NOT NULL,
	`title` text NOT NULL,
	`body` text NOT NULL,
	`kind` text NOT NULL DEFAULT 'trick',
	`domain` text,
	`source_trajectory_id` integer,
	`source_conversation` integer,
	`verified_count` integer DEFAULT 0 NOT NULL,
	`created_at` integer NOT NULL,
	`updated_at` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `experience_wiki_pattern_idx` ON `experience_wiki` (`pattern`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `experience_wiki_kind_idx` ON `experience_wiki` (`kind`);
--> statement-breakpoint
-- 维基进化日志（记录每次改动，永不回滚的审计链）
-- 对齐 WikiSkill 的 evolution log：整理员每次写维基都留一条审计，
-- 后续迭代可回溯"这条经验是哪一轮从哪条轨迹提炼的"。
CREATE TABLE IF NOT EXISTS `experience_evolution_log` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`wiki_id` integer,
	`pattern` text NOT NULL,
	`action` text NOT NULL,
	`note` text,
	`created_at` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `experience_evolution_log_wiki_idx` ON `experience_evolution_log` (`wiki_id`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `experience_evolution_log_pattern_idx` ON `experience_evolution_log` (`pattern`);