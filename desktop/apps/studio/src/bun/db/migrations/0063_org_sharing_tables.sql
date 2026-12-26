-- B3-T1+T3: 跨用户技能/记忆共享 —— 扩展 skills + memories 表

-- skills 扩展：组织共享字段
ALTER TABLE `skills` ADD COLUMN `org_visibility` text NOT NULL DEFAULT 'private'; --> statement-breakpoint
ALTER TABLE `skills` ADD COLUMN `submitted_by` text; --> statement-breakpoint
ALTER TABLE `skills` ADD COLUMN `org_id` text; --> statement-breakpoint
ALTER TABLE `skills` ADD COLUMN `org_skill_id` text; --> statement-breakpoint

-- memories 扩展：组织共享字段
ALTER TABLE `memories` ADD COLUMN `shared_to_org` integer NOT NULL DEFAULT 0; --> statement-breakpoint
ALTER TABLE `memories` ADD COLUMN `org_scope` text; --> statement-breakpoint
ALTER TABLE `memories` ADD COLUMN `org_id` text; --> statement-breakpoint
ALTER TABLE `memories` ADD COLUMN `department_id` text; --> statement-breakpoint
ALTER TABLE `memories` ADD COLUMN `project_id` text; --> statement-breakpoint
ALTER TABLE `memories` ADD COLUMN `shared_by` text; --> statement-breakpoint

CREATE INDEX `memories_shared_to_org_idx` ON `memories`(`shared_to_org`); --> statement-breakpoint
CREATE INDEX `memories_org_scope_idx` ON `memories`(`org_scope`); --> statement-breakpoint
CREATE INDEX `memories_org_id_idx` ON `memories`(`org_id`);