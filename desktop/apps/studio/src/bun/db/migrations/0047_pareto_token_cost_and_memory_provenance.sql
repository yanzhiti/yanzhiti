-- 06-3 帕累托成本维度：agent_evolution_runs 记录每轮 token 消耗，采纳决策从"只看通过率"改为"帕累托不劣"。
-- 07-2 记忆来源链 provenance：memories 记录哪条记忆由哪个模型在哪个会话基于什么置信度写入。
ALTER TABLE `agent_evolution_runs` ADD `token_cost` integer;
--> statement-breakpoint
ALTER TABLE `memories` ADD `source_model` text;
--> statement-breakpoint
ALTER TABLE `memories` ADD `source_conversation_id` integer;
--> statement-breakpoint
ALTER TABLE `memories` ADD `confidence` real;