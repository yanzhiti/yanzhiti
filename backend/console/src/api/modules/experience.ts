import { request } from '../request';
import type {
  ExperienceConfig,
  ExperienceConfigResponse,
  ExperienceUpdateBody,
  ExperienceRecordsResponse,
  ExperienceStats,
} from '../types/experience';

export const experienceApi = {
  /** Get current experience config and stats */
  getConfig: () =>
    request<ExperienceConfigResponse>('/config/experience'),

  /** Update one or more experience config fields */
  updateConfig: (body: ExperienceUpdateBody) =>
    request<{ updated: boolean; config: ExperienceConfig }>(
      '/config/experience',
      { method: 'PUT', body: JSON.stringify(body) },
    ),

  /** List recent experience records with pagination */
  getRecords: (params?: {
    page?: number;
    page_size?: number;
    task_type?: string;
    outcome?: string;
  }) =>
    request<ExperienceRecordsResponse>('/config/experience/records', {
      params,
    }),

  /** Get experience store statistics */
  getStats: () =>
    request<ExperienceStats>('/config/experience/stats'),

  /** Wipe all learned experience records (keeps config) */
  clearRecords: () =>
    request<{ removed: number; ok: boolean }>('/config/experience/records', {
      method: 'DELETE',
    }),
};
