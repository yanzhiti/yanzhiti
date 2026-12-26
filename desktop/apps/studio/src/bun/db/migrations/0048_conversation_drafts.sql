-- 会话输入草稿：每个会话独立保存输入框文字，切换会话 / 重启软件都不丢（对齐 TRAE IDE）。
-- 一对一：conversation_id 即主键。content 为纯文本草稿；attachments 预留 JSON（暂不写入）。
-- 删除会话时由 Chat.deleteConversation 同步清理，不依赖外键约束。
CREATE TABLE `conversation_drafts` (
  `conversation_id` integer PRIMARY KEY,
  `content` text NOT NULL DEFAULT '',
  `attachments` text,
  `updated_at` integer NOT NULL
);