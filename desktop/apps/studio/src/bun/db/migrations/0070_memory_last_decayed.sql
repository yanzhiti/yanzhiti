-- 记忆按真实时间衰减：新增上次衰减时间戳列。
-- 老数据 last_decayed_at=0，首轮按基准周期处理，避免一次性衰减到 0。
ALTER TABLE `memories` ADD COLUMN `last_decayed_at` integer NOT NULL DEFAULT 0;