-- 记忆实体知识图谱三元组（对齐文档 P3 第 10 条）。
-- memory_triples: 从记忆内容中抽取的实体-关系-宾语三元组，用于多跳记忆检索。
-- 设计与 kb_triples 平行，但服务于记忆系统而非知识库文档。
CREATE TABLE `memory_triples` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`subject` text NOT NULL,
	`relation` text NOT NULL,
	`object` text NOT NULL,
	`memory_id` integer NOT NULL,
	`confidence` real DEFAULT 1.0,
	`created_at` integer DEFAULT (CURRENT_TIMESTAMP)
);
--> statement-breakpoint
CREATE INDEX `memory_triples_subject_idx` ON `memory_triples` (`subject`);
--> statement-breakpoint
CREATE INDEX `memory_triples_object_idx` ON `memory_triples` (`object`);
--> statement-breakpoint
CREATE INDEX `memory_triples_memory_id_idx` ON `memory_triples` (`memory_id`);
--> statement-breakpoint
CREATE INDEX `memory_triples_subject_relation_idx` ON `memory_triples` (`subject`, `relation`);