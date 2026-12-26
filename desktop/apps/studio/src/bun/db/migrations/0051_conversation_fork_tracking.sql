-- conversations: 会话分叉追踪
-- forked_from_id: 分叉来源会话 id（NULL = 原创会话，非 NULL = 从某会话分叉而来）
-- forked_at_message_id: 分叉点对应的源会话消息 id（NULL = 非分叉会话）
-- 用途：分叉会话可查父会话到分叉点为止的快照（listTurnSnapshots），实现回退连续性
ALTER TABLE conversations ADD COLUMN forked_from_id INTEGER;--> statement-breakpoint
ALTER TABLE conversations ADD COLUMN forked_at_message_id INTEGER;