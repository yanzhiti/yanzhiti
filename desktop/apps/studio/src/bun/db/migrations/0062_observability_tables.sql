ALTER TABLE agent_events ADD COLUMN token_breakdown TEXT;
--> statement-breakpoint
ALTER TABLE agent_events ADD COLUMN task_type TEXT;
--> statement-breakpoint
ALTER TABLE agent_events ADD COLUMN cost_usd REAL;
--> statement-breakpoint
ALTER TABLE agent_events ADD COLUMN turn_id TEXT;
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS agent_events_turn_id_idx ON agent_events (turn_id);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS agent_events_task_type_idx ON agent_events (task_type);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS agent_events_created_at_idx ON agent_events (created_at);--> statement-breakpoint
CREATE TABLE usage_turns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  turn_id TEXT NOT NULL,
  conversation_id INTEGER NOT NULL,
  account_id TEXT NOT NULL,
  token_breakdown TEXT NOT NULL,
  model_ids TEXT,
  task_type TEXT NOT NULL,
  duration_ms INTEGER NOT NULL,
  success INTEGER NOT NULL,
  cost_usd REAL NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
--> statement-breakpoint
CREATE UNIQUE INDEX IF NOT EXISTS usage_turns_turn_id_idx ON usage_turns (turn_id);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS usage_turns_account_id_idx ON usage_turns (account_id);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS usage_turns_conversation_id_idx ON usage_turns (conversation_id);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS usage_turns_task_type_idx ON usage_turns (task_type);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS usage_turns_created_at_idx ON usage_turns (created_at);
--> statement-breakpoint
CREATE TABLE usage_quotas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scope TEXT NOT NULL,
  scope_id TEXT NOT NULL,
  limit_tokens INTEGER NOT NULL,
  period TEXT NOT NULL,
  exceed_policy TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
--> statement-breakpoint
CREATE UNIQUE INDEX IF NOT EXISTS usage_quotas_scope_scope_id_idx ON usage_quotas (scope, scope_id);