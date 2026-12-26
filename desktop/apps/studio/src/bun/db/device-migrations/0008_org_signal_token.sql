-- 跨机信令：成员级令牌（只存 SHA-256，明文签发时一次性返回）。
ALTER TABLE org_members ADD COLUMN signal_token_hash text NOT NULL DEFAULT '';
ALTER TABLE org_members ADD COLUMN signal_token_issued_at integer;
CREATE INDEX IF NOT EXISTS org_members_signal_token_hash_idx ON org_members(signal_token_hash);
