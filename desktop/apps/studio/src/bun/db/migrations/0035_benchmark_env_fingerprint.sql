-- 跑分可复现性：记录运行环境指纹与模型引用。
-- 没有这两列，两次跑分只是两个无法对比的数字（量化/GPU/引擎版本/模型不同都会让
-- TPS 数字失去意义）。与 schema.ts 的 benchmarkRecords.env / model_ref 对应。
ALTER TABLE benchmark_records ADD COLUMN env TEXT;
ALTER TABLE benchmark_records ADD COLUMN model_ref TEXT;
