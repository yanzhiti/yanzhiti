import { request } from '../request';

export interface WatcherStatus {
  running: boolean;
  config: {
    interval: number;
    sensitivity: number;
    cooldown: number;
    describe: boolean;
    notify: boolean;
    camera_index: number;
  };
  started_at: number;
  ticks: number;
  events: number;
  last_event: Record<string, unknown> | null;
  last_error: string;
}

export interface MemoryStats {
  total: number;
  scenes: number;
  events: number;
  dir: string;
}

export interface EmbodimentStatusResponse {
  watcher: WatcherStatus;
  memory: MemoryStats;
  vlm_available: boolean;
}

export interface CognitionStats {
  buckets: number;
  observations: number;
  expectation_ready: boolean;
  insights: number;
}

export interface CognitionResponse {
  ok: boolean;
  stats: CognitionStats;
  expectation: {
    hour: number;
    description: string;
    samples: number;
    frequency: number;
  } | null;
}

export interface EmbodimentRecord {
  ts: number;
  kind: string;
  image?: string;
  description?: string;
  diff?: number;
  title?: string;
  confidence?: number;
  camera_index?: number;
}

export interface MemoriesResponse {
  ok: boolean;
  count: number;
  records: EmbodimentRecord[];
}

export interface WatchStartPayload {
  interval?: number;
  sensitivity?: number;
  cooldown?: number;
  describe?: boolean;
  notify?: boolean;
}

export interface SnapResponse {
  ok: boolean;
  record: EmbodimentRecord;
  describe_error: string;
  frame_url: string;
}

export interface ReflectResponse {
  ok: boolean;
  count?: number;
  insights?: EmbodimentRecord[];
  note?: string;
}

export interface SurpriseResult {
  available: boolean;
  score?: number;
  reason?: string;
  expected?: string;
}

export interface SurpriseResponse {
  ok: boolean;
  surprise: SurpriseResult;
  observed: string;
  cognition: CognitionStats;
}

const BASE = '/embodiment';

export const embodimentApi = {
  getStatus: () => request<EmbodimentStatusResponse>(`${BASE}/status`),

  getCognition: () => request<CognitionResponse>(`${BASE}/cognition`),

  startWatch: (payload: WatchStartPayload = {}) =>
    request<WatcherStatus>(`${BASE}/watch/start`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  stopWatch: () =>
    request<WatcherStatus>(`${BASE}/watch/stop`, { method: 'POST' }),

  getMemories: (
    params: {
      kind?: 'scene' | 'event' | 'insight';
      query?: string;
      limit?: number;
    } = {},
  ) => request<MemoriesResponse>(`${BASE}/memories`, { params }),

  snap: (describe = true) =>
    request<SnapResponse>(`${BASE}/snap`, {
      method: 'POST',
      body: JSON.stringify({ describe }),
    }),

  reflect: (hours = 24) =>
    request<ReflectResponse>(`${BASE}/reflect`, {
      method: 'POST',
      body: JSON.stringify({ hours }),
    }),

  surprise: () => request<SurpriseResponse>(`${BASE}/surprise`),
};
