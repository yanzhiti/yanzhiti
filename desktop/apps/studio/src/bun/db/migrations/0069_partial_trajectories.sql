-- F+ 半成功轨迹表（对齐 Evo² EvoTIDE：残缺 rollout 数据增强）
-- 用户中途纠错但最终成功的任务，纠错前的尝试是"差点成功"的宝贵信号。
CREATE TABLE IF NOT EXISTS `agent_partial_trajectories` (
  `id` INTEGER PRIMARY KEY AUTOINCREMENT,
  `intent` TEXT NOT NULL,
  `pre_correction_steps` TEXT NOT NULL,
  `post_correction_steps` TEXT,
  `correction_note` TEXT,
  `conversation_id` INTEGER,
  `consumed` INTEGER NOT NULL DEFAULT 0,
  `created_at` INTEGER
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_partial_trajectories_intent_idx` ON `agent_partial_trajectories` (`intent`);--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_partial_trajectories_consumed_idx` ON `agent_partial_trajectories` (`consumed`);
