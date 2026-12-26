CREATE TABLE `kb_triples` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`kb_id` integer NOT NULL,
	`doc_id` integer NOT NULL,
	`chunk_id` integer NOT NULL,
	`subject` text NOT NULL,
	`relation` text NOT NULL,
	`object` text NOT NULL,
	`created_at` integer
);
--> statement-breakpoint
CREATE INDEX `kb_triples_kb_id_idx` ON `kb_triples` (`kb_id`);--> statement-breakpoint
CREATE INDEX `kb_triples_doc_id_idx` ON `kb_triples` (`doc_id`);--> statement-breakpoint
CREATE INDEX `kb_triples_subject_idx` ON `kb_triples` (`kb_id`,`subject`);--> statement-breakpoint
CREATE INDEX `kb_triples_object_idx` ON `kb_triples` (`kb_id`,`object`);--> statement-breakpoint
ALTER TABLE `knowledge_bases` ADD `eval_set` text;