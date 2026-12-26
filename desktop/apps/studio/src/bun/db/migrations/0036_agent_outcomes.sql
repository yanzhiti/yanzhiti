CREATE TABLE `agent_outcomes` (
  `id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
  `conversation_id` integer NOT NULL,
  `turn_id` integer NOT NULL,
  `model` text NOT NULL,
  `engine` text,
  `mode` text,
  `outcome` text NOT NULL,
  `detail` text,
  `duration_ms` integer,
  `created_at` integer
);
