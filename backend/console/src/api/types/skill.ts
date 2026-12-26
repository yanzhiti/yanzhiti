export type SkillSyncStatus =
  | "-"
  | "synced"
  | "outdated"
  | "not_synced"
  | "conflict";

export interface SkillSpec {
  name: string;
  description?: string;
  version_text?: string;
  content: string;
  source: string;
  enabled?: boolean;
  channels?: string[];
  tags?: string[];
  config?: SkillConfig;
  last_updated?: string;
  emoji?: string;
  installed_from?: string;
}

export interface PoolSkillSpec {
  name: string;
  description?: string;
  version_text?: string;
  content: string;
  source: string;
  protected: boolean;
  commit_text?: string;
  sync_status?: SkillSyncStatus | "";
  latest_version_text?: string;
  builtin_language?: string;
  available_builtin_languages?: string[];
  tags?: string[];
  config?: SkillConfig;
  last_updated?: string;
  emoji?: string;
  installed_from?: string;
}

export interface BuiltinLanguageSpec {
  language: string;
  description?: string;
  version_text?: string;
  source_name?: string;
  status?: "missing" | "current" | "outdated" | "conflict" | string;
}

export interface WorkspaceSkillSummary {
  agent_id: string;
  agent_name?: string;
  workspace_dir: string;
  skills: SkillSpec[];
}

export interface BuiltinImportSpec {
  name: string;
  description?: string;
  version_text?: string;
  current_version_text?: string;
  current_source?: string;
  current_language?: string;
  available_languages?: string[];
  languages?: Record<string, BuiltinLanguageSpec>;
  status?: "missing" | "current" | "outdated" | "conflict" | string;
}

export interface BuiltinRemovedSpec {
  name: string;
  description?: string;
  current_version_text?: string;
  current_source?: string;
}

export interface BuiltinUpdateNotice {
  fingerprint: string;
  has_updates: boolean;
  total_changes: number;
  actionable_skill_names: string[];
  added: BuiltinImportSpec[];
  missing: BuiltinImportSpec[];
  updated: BuiltinImportSpec[];
  removed: BuiltinRemovedSpec[];
}

export interface HubSkillSpec {
  slug: string;
  name: string;
  description?: string;
  version?: string;
  source_url?: string;
}

export interface HubInstallTaskResponse {
  task_id: string;
  bundle_url: string;
  version: string;
  enable: boolean;
  status: "pending" | "importing" | "completed" | "failed" | "cancelled";
  error: string | null;
  result: {
    installed?: boolean;
    name?: string;
    enabled?: boolean;
    source_url?: string;
    installed_from?: string;
    conflicts?: Array<{
      reason?: string;
      skill_name?: string;
      suggested_name?: string;
    }>;
    [key: string]: unknown;
  } | null;
  created_at: number;
  updated_at: number;
}

// ── Named response types for skillApi (extracted from inline shapes) ──

/** Skill configuration is an arbitrary key-value map (user-defined). */
export type SkillConfig = Record<string, unknown>;

/** Response from createSkill / createSkillPoolSkill. */
export interface SkillCreateResult {
  created: boolean;
  name: string;
}

/** Response from saveSkill / saveSkillPoolSkill. */
export interface SkillSaveResult {
  success: boolean;
  mode: "edit" | "rename" | "noop";
  name: string;
}

/** Response from deleteSkill / deleteSkillPoolSkill. */
export interface SkillDeleteResult {
  deleted: boolean;
}

/** Per-skill result entry in batch operations. */
export interface SkillBatchEntry {
  success: boolean;
  reason?: string;
}

/** Response from batchEnableSkills / batchDisableSkills / batchDeleteSkills. */
export interface SkillBatchResult {
  results: Record<string, SkillBatchEntry>;
}
