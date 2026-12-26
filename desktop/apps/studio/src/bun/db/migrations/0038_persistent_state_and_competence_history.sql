-- Agent 持久化状态表（跨重启保留的键值对）
CREATE TABLE IF NOT EXISTS `agent_persistent_state` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `key` text NOT NULL UNIQUE,
  `value` text NOT NULL,
  `updated_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_persistent_state_key_idx` ON `agent_persistent_state` (`key`);
--> statement-breakpoint

-- 能力评分历史表（时间序列，替代内存中的 scoreHistory）
CREATE TABLE IF NOT EXISTS `agent_competence_history` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `overall` real NOT NULL,
  `tool_success` real NOT NULL,
  `user_satisfaction` real NOT NULL,
  `self_heal_rate` real NOT NULL,
  `compaction_robustness` real NOT NULL,
  `independence` real NOT NULL,
  `sample_size` integer NOT NULL DEFAULT 0,
  `created_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_competence_history_created_at_idx` ON `agent_competence_history` (`created_at`);