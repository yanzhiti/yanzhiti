-- ═══════════════════════════════════════════════════════════════
-- KB 答案归因校验：messages 表加 verification 列
-- 存 KbVerification JSON（逐句支持性判定结果），由 kb-verify.ts
-- 在回合收尾后异步写入 —— 校验是标注不是闸门，失败不落任何行。
-- ═══════════════════════════════════════════════════════════════
ALTER TABLE `messages` ADD `verification` text;