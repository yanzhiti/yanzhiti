-- 对齐宪章检查记录表（对齐 YANZHITI-EVO 的 AlignmentGuard）
CREATE TABLE IF NOT EXISTS `agent_alignment_checks` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `skill_id` text NOT NULL,
  `intent` text NOT NULL,
  `compliant` integer NOT NULL DEFAULT 0,
  `violations` text NOT NULL DEFAULT '[]',
  `steps_checked` integer NOT NULL DEFAULT 0,
  `support` integer NOT NULL DEFAULT 0,
  `confidence` real NOT NULL DEFAULT 0,
  `created_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_alignment_checks_skill_id_idx` ON `agent_alignment_checks` (`skill_id`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `agent_alignment_checks_compliant_idx` ON `agent_alignment_checks` (`compliant`);