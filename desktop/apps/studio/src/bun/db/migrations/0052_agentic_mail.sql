-- Agentic Mail：Agent 自有邮箱的收件箱缓存与账号配置。
-- mail_accounts: 一个邮箱身份（IMAP 收件 + SMTP 发件），后台按间隔轮询 IMAP 增量拉取。
-- mail_messages: 收到的邮件缓存，(account_id, uid) 唯一用于增量去重。
CREATE TABLE `mail_accounts` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`name` text NOT NULL,
	`email` text NOT NULL,
	`imap_host` text NOT NULL,
	`imap_port` integer DEFAULT 993 NOT NULL,
	`imap_secure` integer DEFAULT 1 NOT NULL,
	`imap_user` text NOT NULL,
	`imap_pass` text DEFAULT '' NOT NULL,
	`smtp_host` text DEFAULT '' NOT NULL,
	`smtp_port` integer DEFAULT 587 NOT NULL,
	`smtp_secure` integer DEFAULT 0 NOT NULL,
	`smtp_user` text DEFAULT '' NOT NULL,
	`smtp_pass` text DEFAULT '' NOT NULL,
	`enabled` integer DEFAULT 1 NOT NULL,
	`last_uid` integer DEFAULT 0 NOT NULL,
	`last_fetch_at` integer,
	`created_at` integer,
	`updated_at` integer
);--> statement-breakpoint
CREATE TABLE `mail_messages` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`account_id` integer NOT NULL,
	`uid` integer NOT NULL,
	`message_id` text,
	`subject` text DEFAULT '' NOT NULL,
	`from` text DEFAULT '' NOT NULL,
	`to` text DEFAULT '[]' NOT NULL,
	`cc` text DEFAULT '[]' NOT NULL,
	`body_text` text DEFAULT '' NOT NULL,
	`body_html` text DEFAULT '' NOT NULL,
	`date` integer DEFAULT 0 NOT NULL,
	`read` integer DEFAULT 0 NOT NULL,
	`flagged` integer DEFAULT 0 NOT NULL,
	`attachments` text DEFAULT '[]' NOT NULL,
	`folder` text DEFAULT 'INBOX' NOT NULL,
	`created_at` integer
);--> statement-breakpoint
CREATE UNIQUE INDEX `mail_messages_account_uid_idx` ON `mail_messages` (`account_id`,`uid`);