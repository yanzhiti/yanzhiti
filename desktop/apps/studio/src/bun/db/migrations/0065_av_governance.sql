-- 杀软误报治理表（spec 5.4 / design.md D-VT）
-- VirusTotal 扫描快照：版本-检出数时序
CREATE TABLE IF NOT EXISTS `vt_snapshots` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `version` text NOT NULL,
  `channel` text NOT NULL,
  `detection_count` integer NOT NULL,
  `total_engines` integer NOT NULL,
  `report_url` text,
  `scan_time` integer,
  `engines` text,
  `is_baseline` integer NOT NULL DEFAULT 0,
  `created_at` integer
);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `vt_snapshots_version_idx` ON `vt_snapshots` (`version`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `vt_snapshots_channel_idx` ON `vt_snapshots` (`channel`);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS `vt_snapshots_created_at_idx` ON `vt_snapshots` (`created_at`);
--> statement-breakpoint
-- 误报申诉台账
CREATE TABLE IF NOT EXISTS `av_appeals` (
  `id` integer PRIMARY KEY AUTOINCREMENT,
  `appeal_no` text,
  `vendor` text NOT NULL,
  `product_version` text NOT NULL,
  `product_sha256` text NOT NULL,
  `status` text NOT NULL DEFAULT 'submitted',
  `submitted_at` integer,
  `updated_at` integer,
  `reject_reason` text
);