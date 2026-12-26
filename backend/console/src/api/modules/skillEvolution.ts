import { request } from "../request";

// ---- Types ----

export interface SkillEvolutionEntry {
  version: number;
  label: string;
  timestamp: string;
  snapshot: string;
  note: string;
  source: string;
  metadata?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface SkillEvolutionHistoryResponse {
  status: string;
  skill: string;
  history: SkillEvolutionEntry[];
}

export interface SkillEvolutionActionResponse {
  status: string;
  skill: string;
  entry: SkillEvolutionEntry;
}

// ---- API ----

/**
 * MindMemOS-style skill evolution endpoints.  Paths are relative to the
 * `/api` base (e.g. `/skills/evolution/{name}/history` →
 * `/api/skills/evolution/{name}/history`).
 */
export const skillEvolutionApi = {
  history: (skillName: string, agent_id?: string) => {
    const params = new URLSearchParams();
    if (agent_id) params.set("agent_id", agent_id);
    return request<SkillEvolutionHistoryResponse>(
      `/skills/evolution/${encodeURIComponent(skillName)}/history?${params.toString()}`,
    );
  },

  evolve: (
    skillName: string,
    content: string,
    opts?: { note?: string; source?: string; agent_id?: string },
  ) => {
    const params = new URLSearchParams();
    if (opts?.agent_id) params.set("agent_id", opts.agent_id);
    return request<SkillEvolutionActionResponse>(
      `/skills/evolution/${encodeURIComponent(skillName)}/evolve?${params.toString()}`,
      {
        method: "POST",
        body: JSON.stringify({
          content,
          note: opts?.note ?? "",
          source: opts?.source ?? "experience",
        }),
      },
    );
  },

  diff: (skillName: string, v1: number, v2: number, agent_id?: string) => {
    const params = new URLSearchParams({ v1: String(v1), v2: String(v2) });
    if (agent_id) params.set("agent_id", agent_id);
    return request<{ status: string; skill: string; diff: string }>(
      `/skills/evolution/${encodeURIComponent(skillName)}/diff?${params.toString()}`,
    );
  },

  rollback: (skillName: string, version: number, agent_id?: string) => {
    const params = new URLSearchParams();
    if (agent_id) params.set("agent_id", agent_id);
    return request<SkillEvolutionActionResponse>(
      `/skills/evolution/${encodeURIComponent(skillName)}/rollback/${version}?${params.toString()}`,
      { method: "POST" },
    );
  },
};

export default skillEvolutionApi;
