-- Agent 追踪与因果图（对齐 Langfuse/Phoenix + 文档 P2 第 12 条）。
-- 自建轻量追踪：文档实测"五大可观测工具因果回溯全不及格，事件账本+因果图自建不可替代"。
-- agent_traces: trace 级（一次 runAgentTurn），子智能体通过 parent_trace_id 形成 trace 树。
-- agent_spans: span 级（LLM/工具/决策/子智能体/压缩），parent_span_id 形成 span 树。
-- agent_causal_edges: 因果边（caused/decided/triggered/recovered/prevented），回答"什么导致什么"。
CREATE TABLE `agent_traces` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`trace_id` text NOT NULL,
	`conversation_id` integer,
	`message_id` integer,
	`parent_trace_id` text,
	`subagent_id` text,
	`model` text,
	`started_at` integer NOT NULL,
	`ended_at` integer,
	`status` text DEFAULT 'running' NOT NULL,
	`error` text,
	`token_input` integer,
	`token_output` integer,
	`token_cache_read` integer
);
--> statement-breakpoint
CREATE INDEX `agent_traces_trace_id_idx` ON `agent_traces` (`trace_id`);
--> statement-breakpoint
CREATE INDEX `agent_traces_conversation_id_idx` ON `agent_traces` (`conversation_id`);
--> statement-breakpoint
CREATE INDEX `agent_traces_parent_trace_id_idx` ON `agent_traces` (`parent_trace_id`);
--> statement-breakpoint
CREATE TABLE `agent_spans` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`trace_id` text NOT NULL,
	`span_id` text NOT NULL,
	`parent_span_id` text,
	`kind` text NOT NULL,
	`name` text NOT NULL,
	`started_at` integer NOT NULL,
	`ended_at` integer,
	`status` text DEFAULT 'running' NOT NULL,
	`input_digest` text,
	`output_digest` text,
	`metadata` text
);
--> statement-breakpoint
CREATE INDEX `agent_spans_trace_id_idx` ON `agent_spans` (`trace_id`);
--> statement-breakpoint
CREATE INDEX `agent_spans_span_id_idx` ON `agent_spans` (`span_id`);
--> statement-breakpoint
CREATE INDEX `agent_spans_parent_span_id_idx` ON `agent_spans` (`parent_span_id`);
--> statement-breakpoint
CREATE TABLE `agent_causal_edges` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`trace_id` text NOT NULL,
	`from_span_id` text NOT NULL,
	`to_span_id` text NOT NULL,
	`relation` text NOT NULL,
	`created_at` integer
);
--> statement-breakpoint
CREATE INDEX `agent_causal_edges_trace_id_idx` ON `agent_causal_edges` (`trace_id`);
--> statement-breakpoint
CREATE INDEX `agent_causal_edges_from_span_id_idx` ON `agent_causal_edges` (`from_span_id`);
--> statement-breakpoint
CREATE INDEX `agent_causal_edges_to_span_id_idx` ON `agent_causal_edges` (`to_span_id`);