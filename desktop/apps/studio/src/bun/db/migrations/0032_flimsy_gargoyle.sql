ALTER TABLE `agent_events` ADD `tool_call_id` text;--> statement-breakpoint
CREATE INDEX `agent_events_tool_call_id_idx` ON `agent_events` (`tool_call_id`);
