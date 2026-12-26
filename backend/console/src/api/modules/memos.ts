import { request, upload } from "../request";

// ---- Types ----

export interface MemosHealthStatus {
  status: string;
  backends?: Record<string, { status: string; latency_ms?: number }>;
}

export interface MemosStats {
  corpus_count?: number;
  memory_count?: number;
  task_count?: number;
  token_used?: number;
  [key: string]: unknown;
}

export interface MemosLogEntry {
  timestamp: string;
  level: string;
  message: string;
  [key: string]: unknown;
}

export interface MemosModel {
  id: string;
  object?: string;
  owned_by?: string;
}

export interface MemosCorpus {
  id: string;
  name: string;
  status?: string;
  file_count?: number;
  size_bytes?: number;
  created_at?: string;
  [key: string]: unknown;
}

export interface MemosCorpusStats {
  corpus_id: string;
  file_count?: number;
  size_bytes?: number;
  status?: string;
  [key: string]: unknown;
}

export interface MemosTrainTask {
  task_id: string;
  status: string;
  progress?: number;
  message?: string;
  created_at?: string;
  [key: string]: unknown;
}

export interface MemosMemory {
  memory_id: string;
  name?: string;
  status?: string;
  active?: boolean;
  created_at?: string;
  [key: string]: unknown;
}

export interface MemosMemoryStatus {
  active_memory_id: string | null;
  memories: MemosMemory[];
}

// ---- API ----

export const memosApi = {
  // System monitoring
  health: () => request<MemosHealthStatus>("/memos/health"),

  stats: () => request<MemosStats>("/memos/stats"),

  logs: (limit = 100, level?: string) => {
    const params = new URLSearchParams();
    params.set("limit", String(limit));
    if (level) params.set("level", level);
    return request<{ logs: MemosLogEntry[] }>(
      `/memos/logs?${params.toString()}`,
    );
  },

  models: () => request<{ models: MemosModel[] }>("/memos/models"),

  // Corpus management
  uploadCorpus: (file: File, name?: string) => {
    const formData = new FormData();
    formData.append("file", file);
    if (name) formData.append("name", name);
    return upload<{ corpus_id: string }>("/memos/corpus/upload", formData);
  },

  listCorpus: () =>
    request<{ corpora: MemosCorpus[] }>("/memos/corpus/list"),

  corpusStats: (corpusId: string) =>
    request<MemosCorpusStats>(`/memos/corpus/${corpusId}/stats`),

  processCorpus: (corpusId: string, options?: Record<string, unknown>) =>
    request<{ task_id?: string; status: string }>(
      `/memos/corpus/${corpusId}/process`,
      {
        method: "POST",
        body: JSON.stringify(options ?? {}),
      },
    ),

  deleteCorpus: (corpusId: string) =>
    request<{ deleted: boolean }>(`/memos/corpus/${corpusId}`, {
      method: "DELETE",
    }),

  // Training engine
  trainMemory: (options: {
    corpus_ids?: string[];
    name?: string;
    model?: string;
    [key: string]: unknown;
  }) =>
    request<{ task_id: string; status: string }>("/memos/memory/train", {
      method: "POST",
      body: JSON.stringify(options),
    }),

  listTrainTasks: () =>
    request<{ tasks: MemosTrainTask[] }>("/memos/memory/tasks"),

  getTrainTask: (taskId: string) =>
    request<MemosTrainTask>(`/memos/memory/tasks/${taskId}`),

  // Memory version management
  listMemories: () =>
    request<{ memories: MemosMemory[] }>("/memos/memory/list"),

  memoryStatus: () =>
    request<MemosMemoryStatus>("/memos/memory/status"),

  switchMemory: (memoryId: string) =>
    request<{ switched: boolean }>("/memos/memory/switch", {
      method: "POST",
      body: JSON.stringify({ memory_id: memoryId }),
    }),

  mergeMemories: (memoryIds: string[], name?: string) =>
    request<{ merged_id: string }>("/memos/memory/merge", {
      method: "POST",
      body: JSON.stringify({ memory_ids: memoryIds, name }),
    }),

  deleteMemory: (memoryId: string) =>
    request<{ deleted: boolean }>(`/memos/memory/${memoryId}`, {
      method: "DELETE",
    }),
};
