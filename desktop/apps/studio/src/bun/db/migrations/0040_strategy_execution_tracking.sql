-- 策略执行结果追踪（对齐 EVO 数据飞轮：策略→执行→效果评估→反馈）
-- 在 agentEvolutionStrategies 表上添加执行结果字段

ALTER TABLE `agent_evolution_strategies` ADD COLUMN `executed` integer NOT NULL DEFAULT 0;
--> statement-breakpoint
ALTER TABLE `agent_evolution_strategies` ADD COLUMN `execution_result` text;
--> statement-breakpoint
ALTER TABLE `agent_evolution_strategies` ADD COLUMN `executed_at` integer;