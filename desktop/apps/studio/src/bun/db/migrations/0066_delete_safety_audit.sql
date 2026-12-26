-- 删除安全守卫审计表（spec 5.5 / design.md 2.3.2）
CREATE TABLE IF NOT EXISTS `delete_safety_audit` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `conversation_id` integer,
  `confirm_request_id` text,
  `op_type` text NOT NULL,
  `target_path` text NOT NULL,
  `risk_level` text NOT NULL,
  `decision` text NOT NULL,
  `rollback_pointer` text,
  `anomaly_flag` text,
  `source_instruction` text,
  `created_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `delete_safety_audit_conversation_id_idx` ON `delete_safety_audit` (`conversation_id`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `delete_safety_audit_op_type_idx` ON `delete_safety_audit` (`op_type`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `delete_safety_audit_decision_idx` ON `delete_safety_audit` (`decision`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `delete_safety_audit_created_at_idx` ON `delete_safety_audit` (`created_at`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `delete_safety_audit_confirm_request_id_idx` ON `delete_safety_audit` (`confirm_request_id`);