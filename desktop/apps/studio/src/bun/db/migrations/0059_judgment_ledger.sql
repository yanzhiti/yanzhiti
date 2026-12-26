-- Judgment Kernel 账本（对齐 mu / FutureCraft 的 Shadow + Ledger 模式）
-- 逐条落账每次判定：判断点 / Judge 版本 / 概率 / 策略 / fallback / 延迟
-- 新判断点先 Shadow（只记不拦），跑够样本再 ENFORCE
-- 与 agent_events 的区别：agent_events 记录"Agent 做了什么"，judgment_ledger 记录"Judge 怎么判的"
CREATE TABLE IF NOT EXISTS `judgment_ledger` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`point` text NOT NULL,
	`judge_version` text NOT NULL,
	`question_version` text NOT NULL DEFAULT '1.0',
	`question_id` text NOT NULL,
	`primitive_type` text NOT NULL,
	`answer` text NOT NULL,
	`confidence` real DEFAULT 0 NOT NULL,
	`policy` text DEFAULT 'pass' NOT NULL,
	`backend` text NOT NULL,
	`fallback` integer DEFAULT 1 NOT NULL,
	`latency_ms` integer NOT NULL,
	`state_digest` text NOT NULL,
	`conversation_id` integer,
	`message_id` integer,
	`created_at` integer NOT NULL
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `judgment_ledger_point_idx` ON `judgment_ledger` (`point`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `judgment_ledger_created_at_idx` ON `judgment_ledger` (`created_at`);
