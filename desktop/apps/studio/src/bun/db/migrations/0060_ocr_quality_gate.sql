-- OCR 质检门禁：识别记录回看需要引擎 / 模型 / 质检结论。
-- documents 记整篇结论与来源，pages 记每页结论；历史行为 OCR 之外的数据全为 NULL。
ALTER TABLE `documents` ADD `ocr_engine` TEXT;
ALTER TABLE `documents` ADD `ocr_model_label` TEXT;
ALTER TABLE `documents` ADD `ocr_quality` TEXT;
ALTER TABLE `pages` ADD `ocr_quality` TEXT;
