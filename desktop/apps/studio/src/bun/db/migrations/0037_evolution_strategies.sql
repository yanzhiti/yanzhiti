-- 进化策略记录表（对齐 YANZHITI-EVO 的 EvolutionStrategyGenerator）
CREATE TABLE IF NOT EXISTS `agent_evolution_strategies` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `strategy_id` text NOT NULL,
  `type` text NOT NULL,
  `trigger` text NOT NULL,
  `trigger_reason` text NOT NULL,
  `target_dimension` text NOT NULL,
  `action` text NOT NULL,
  `expected_output` text NOT NULL,
  `priority` real NOT NULL DEFAULT 0,
  `created_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_evolution_strategies_type_idx` ON `agent_evolution_strategies` (`type`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_evolution_strategies_trigger_idx` ON `agent_evolution_strategies` (`trigger`);