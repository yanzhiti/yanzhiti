export interface ExperienceConfig {
  enabled: boolean;
  upgrade_on_failure: boolean;
  upgrade_max_failures: number;
  playbook_min_success: number;
  search_top_k: number;
  similarity_threshold: number;
  max_records_per_type: number;
  small_model_patterns: string[];
  large_model: string;
  small_model: string;
}

export interface ExperienceStats {
  total: number;
  by_type: Record<string, number>;
  by_outcome: Record<string, number>;
  success_rate: number;
}

export interface ExperienceConfigResponse {
  config: ExperienceConfig;
  stats: ExperienceStats;
}

export interface ExperienceUpdateBody {
  enabled?: boolean;
  upgrade_on_failure?: boolean;
  upgrade_max_failures?: number;
  playbook_min_success?: number;
  search_top_k?: number;
  similarity_threshold?: number;
  max_records_per_type?: number;
  small_model_patterns?: string[];
  large_model?: string;
  small_model?: string;
}

export interface ExperienceRecord {
  id: string;
  task_signature: string;
  task_type: string;
  intent_summary: string;
  outcome: 'success' | 'failure' | 'partial';
  model_tier: string;
  successful_tools: string[];
  failed_tools: string[];
  failure_reason: string;
  workaround: string;
  uses: number;
  success: number;
  priority: number;
  created_at: string;
  last_used: string;
}

export interface ExperienceRecordsResponse {
  records: ExperienceRecord[];
  total: number;
  page: number;
  page_size: number;
}
