// 认知架构运行时状态（蓝图 G/H/P1-D/原则耦合/演化反思）前端类型

export interface CognitiveEnabledFlags {
  sparse_routing: boolean;
  active_inference: boolean;
  world_model: boolean;
  principle_coupling: boolean;
  evolution_reflection: boolean;
}

export interface SimResult {
  tool_name: string;
  risk_level: number;
  prediction: string;
  alternative: string;
  created_at: number;
}

export interface ActiveInferenceState {
  user_model_prior: Record<string, number>;
  personalization_hint: string;
}

export interface WorldModelState {
  last_simulation: SimResult | null;
  log: SimResult[];
}

export interface CouplingCluster {
  members: string[];
  total: number;
}

export interface PrincipleCouplingState {
  clusters: CouplingCluster[];
  joint_promote: [string, string][];
  joint_prune: [string, string][];
}

export interface CognitiveStateResponse {
  enabled: CognitiveEnabledFlags;
  sparse_routing: { top_k: number; min_score: number };
  active_inference: ActiveInferenceState;
  world_model: WorldModelState;
  principle_coupling: PrincipleCouplingState | null;
  reflection_enabled: boolean;
}
