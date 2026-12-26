-- 知识库新增 codebase 文档类型：source_path 存 OpenWiki 产出目录，
-- repo_path 记录原始代码库路径（重新生成 wiki 时按此定位）。
ALTER TABLE `knowledge_docs` ADD COLUMN `repo_path` text;
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `knowledge_docs_repo_path_idx` ON `knowledge_docs` (`kb_id`, `repo_path`);
