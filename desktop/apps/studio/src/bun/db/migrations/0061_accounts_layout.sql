-- 账号库迁移：配合设备库拆分，删除设备级表结构 + 补充账号级索引。
-- 设备级表（cloud_providers / mcp_servers）的行已在 data-layout.ts 的
-- deleteDeviceRowsFromGuest 中清空，这里删除表结构本身。
DROP TABLE IF EXISTS cloud_providers;
--> statement-breakpoint
DROP TABLE IF EXISTS mcp_servers;
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS documents_status_idx ON documents (status);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS image_records_created_idx ON image_records (created_at);
--> statement-breakpoint
CREATE INDEX IF NOT EXISTS conversations_created_idx ON conversations (created_at);