import { request } from "../request";

// ---- Types ----

export interface MemoryResult {
  memory?: string;
  pattern?: string;
  path?: string;
  snippet?: string;
  score?: number;
  metadata?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface MemorySearchResponse {
  status: string;
  query: string;
  results: MemoryResult[];
}

export interface MemoryCorrectResponse {
  status: string;
  result: Record<string, unknown>;
}

export interface MemoryFeedbackResponse {
  status: string;
  result: Record<string, unknown>;
}

// ---- API ----

/**
 * MindMemOS-style memory endpoints.  All paths are relative to the
 * `/api` base configured in `request.ts` (e.g. `/memory/search` →
 * `/api/memory/search`).
 */
export const memoryApi = {
  // Fused retrieval across private + shared + schema + filesystem.
  search: (
    query: string,
    opts?: {
      top_k?: number;
      include_shared?: boolean;
      include_schema?: boolean;
      include_filesystem?: boolean;
      agent_id?: string;
    },
  ) => {
    const params = new URLSearchParams({ query });
    if (opts?.top_k != null) params.set("top_k", String(opts.top_k));
    if (opts?.include_shared != null)
      params.set("include_shared", String(opts.include_shared));
    if (opts?.include_schema != null)
      params.set("include_schema", String(opts.include_schema));
    if (opts?.include_filesystem != null)
      params.set("include_filesystem", String(opts.include_filesystem));
    if (opts?.agent_id) params.set("agent_id", opts.agent_id);
    return request<MemorySearchResponse>(`/memory/search?${params.toString()}`);
  },

  schemaSearch: (query: string, top_k = 3, agent_id?: string) => {
    const params = new URLSearchParams({ query });
    params.set("top_k", String(top_k));
    if (agent_id) params.set("agent_id", agent_id);
    return request<MemorySearchResponse>(`/memory/schema?${params.toString()}`);
  },

  filesystemSearch: (query: string, top_k = 5, agent_id?: string) => {
    const params = new URLSearchParams({ query });
    params.set("top_k", String(top_k));
    if (agent_id) params.set("agent_id", agent_id);
    return request<MemorySearchResponse>(
      `/memory/filesystem?${params.toString()}`,
    );
  },

  correct: (memory_id: string, payload: { corrected_content?: string; feedback?: string }, agent_id?: string) => {
    const params = new URLSearchParams();
    if (agent_id) params.set("agent_id", agent_id);
    return request<MemoryCorrectResponse>(`/memory/correct?${params.toString()}`, {
      method: "POST",
      body: JSON.stringify({ memory_id, ...payload }),
    });
  },

  feedback: (
    query: string,
    payload: { memory_id?: string; rating?: number; comment?: string },
    agent_id?: string,
  ) => {
    const params = new URLSearchParams();
    if (agent_id) params.set("agent_id", agent_id);
    return request<MemoryFeedbackResponse>(`/memory/feedback?${params.toString()}`, {
      method: "POST",
      body: JSON.stringify({ query, ...payload }),
    });
  },

  sharedSearch: (query: string, user_id?: string, top_k = 5, agent_id?: string) => {
    const params = new URLSearchParams({ query });
    params.set("top_k", String(top_k));
    if (user_id) params.set("user_id", user_id);
    if (agent_id) params.set("agent_id", agent_id);
    return request<MemorySearchResponse>(`/memory/shared/search?${params.toString()}`);
  },

  sharedAdd: (memory: string, opts?: { memory_type?: string; user_id?: string; agent_id?: string }) => {
    const params = new URLSearchParams();
    if (opts?.user_id) params.set("user_id", opts.user_id);
    if (opts?.agent_id) params.set("agent_id", opts.agent_id);
    return request<{ status: string; result: Record<string, unknown> }>(
      `/memory/shared/add?${params.toString()}`,
      {
        method: "POST",
        body: JSON.stringify({ memory, memory_type: opts?.memory_type ?? "working" }),
      },
    );
  },
};

export default memoryApi;
