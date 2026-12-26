-- 技能版本快照表（对齐 YANZHITI-EVO 的 ModelVersionManager）
CREATE TABLE IF NOT EXISTS `agent_skill_versions` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `skill_id` text NOT NULL,
  `version_id` text NOT NULL,
  `snapshot_content` text,
  `adopted_content` text,
  `parent_version` text,
  `evolution_round` integer,
  `competence_snapshot` text,
  `active` integer NOT NULL DEFAULT 1,
  `created_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_skill_versions_skill_id_idx` ON `agent_skill_versions` (`skill_id`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_skill_versions_version_id_idx` ON `agent_skill_versions` (`version_id`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_skill_versions_active_idx` ON `agent_skill_versions` (`active`);