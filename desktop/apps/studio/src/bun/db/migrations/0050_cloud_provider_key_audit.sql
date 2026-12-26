-- cloud_providers: API Key 审计与轮换支持
-- last_used_at: Key 最后一次被 resolveCloudProvider 成功解析的时间戳（0=从未使用）
-- key_fingerprint: SHA256 前 8 hex，审计日志用（不可逆推原 Key）
-- expires_at: Key 过期时间戳（0=永不过期）；过期后 resolveCloudProvider 返回 null
ALTER TABLE cloud_providers ADD COLUMN last_used_at INTEGER NOT NULL DEFAULT 0;--> statement-breakpoint
ALTER TABLE cloud_providers ADD COLUMN key_fingerprint TEXT NOT NULL DEFAULT '';--> statement-breakpoint
ALTER TABLE cloud_providers ADD COLUMN expires_at INTEGER NOT NULL DEFAULT 0;