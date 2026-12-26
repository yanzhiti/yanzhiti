ALTER TABLE `cloud_providers` ADD `quota_api` text NOT NULL DEFAULT '';
--> statement-breakpoint
ALTER TABLE `cloud_providers` ADD `quota_token` text NOT NULL DEFAULT '';
