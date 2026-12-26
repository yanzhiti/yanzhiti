-- 兜底对字段（对齐 YANZHITI-EVO 的 TrajectoryPool fallback_pairs）。
-- 同一 fallback_pair_id 的两条轨迹（local_fail + cloud_success）构成一组微调素材。
ALTER TABLE `agent_trajectories` ADD COLUMN `fallback_pair_id` text;
--> statement-breakpoint
ALTER TABLE `agent_trajectories` ADD COLUMN `fallback_role` text;
--> statement-breakpoint
CREATE INDEX `agent_trajectories_fallback_pair_id_idx` ON `agent_trajectories` (`fallback_pair_id`);