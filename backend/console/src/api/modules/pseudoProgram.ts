// PAW Pseudo-Program API — 对应后端 /config/experience/pseudo-programs/*
import { request } from '../request';
import type {
  PseudoProgramListResponse,
  PseudoProgramStats,
  CompileRequest,
  CompileResponse,
  RecordUseRequest,
  RecordUseResponse,
} from '../types/pseudoProgram';

export const pseudoProgramApi = {
  /** List all compiled pseudo-programs */
  list: () =>
    request<PseudoProgramListResponse>(
      '/config/experience/pseudo-programs',
    ),

  /** Get compilation and usage statistics */
  getStats: () =>
    request<PseudoProgramStats>(
      '/config/experience/pseudo-programs/stats',
    ),

  /** Manually trigger compilation from experience records */
  compile: (body?: CompileRequest) =>
    request<CompileResponse>(
      '/config/experience/pseudo-programs/compile',
      { method: 'POST', body: JSON.stringify(body ?? {}) },
    ),

  /** Record a usage event (success/failure) */
  recordUse: (body: RecordUseRequest) =>
    request<RecordUseResponse>(
      '/config/experience/pseudo-programs/record-use',
      { method: 'POST', body: JSON.stringify(body) },
    ),

  /** Clear all compiled pseudo-programs */
  clear: () =>
    request<{ removed: number; ok: boolean }>(
      '/config/experience/pseudo-programs',
      { method: 'DELETE' },
    ),
};
