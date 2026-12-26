-- 技能采纳验证结果结构化落库（comparator 启示：验证器自身也要可审计/可统计）
-- 此前 verifySkill 的结果只在 logEvent + evolution_runs.detail，verifierStats() 返回占位 {0,0}。
CREATE TABLE IF NOT EXISTS `skill_verification_results` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `skill_id` text NOT NULL,
  `verified` integer NOT NULL,
  `pass_count` integer NOT NULL DEFAULT 0,
  `total_count` integer NOT NULL DEFAULT 0,
  `source` text NOT NULL,
  `reason` text,
  `execution_available` integer NOT NULL DEFAULT 0,
  `execution_passed` integer NOT NULL DEFAULT 0,
  `semantic_verdict` text,
  `gate_accepted` integer,
  `created_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `skill_verification_results_skill_id_idx` ON `skill_verification_results` (`skill_id`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `skill_verification_results_verified_idx` ON `skill_verification_results` (`verified`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `skill_verification_results_created_at_idx` ON `skill_verification_results` (`created_at`);
