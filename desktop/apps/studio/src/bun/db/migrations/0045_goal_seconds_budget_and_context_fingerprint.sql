-- A4: goal 级墙钟预算（与 token_budget 对称，null = 不限制）。
-- B3: agentEvents 决策点上下文指纹（复盘区分"上下文不足"vs"能力不足"，老数据 NULL）。
ALTER TABLE `agent_goals` ADD `seconds_budget` integer;
--> statement-breakpoint
ALTER TABLE `agent_events` ADD `context_fingerprint` text;