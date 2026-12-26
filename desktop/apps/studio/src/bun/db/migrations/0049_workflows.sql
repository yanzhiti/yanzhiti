-- 可视化工作流：用户在画布上拖拽节点、连线编排 AI 流程（触发→LLM→KB→输出）。
-- graph 存 JSON（WorkflowGraph { nodes, edges }），执行引擎见 workflow-engine.ts。
CREATE TABLE `workflows` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`name` text NOT NULL,
	`description` text,
	`graph` text DEFAULT '{"nodes":[],"edges":[]}' NOT NULL,
	`enabled` integer DEFAULT 1 NOT NULL,
	`created_at` integer,
	`updated_at` integer
);--> statement-breakpoint
CREATE TABLE `workflow_runs` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`workflow_id` integer NOT NULL,
	`trigger` text DEFAULT 'manual' NOT NULL,
	`status` text DEFAULT 'running' NOT NULL,
	`result` text,
	`error` text,
	`started_at` integer,
	`finished_at` integer
);--> statement-breakpoint
CREATE INDEX `workflow_runs_workflow_id_idx` ON `workflow_runs` (`workflow_id`);