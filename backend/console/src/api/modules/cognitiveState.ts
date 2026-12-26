import { request } from '../request';
import type { CognitiveStateResponse } from '../types/cognitiveState';

export const cognitiveStateApi = {
  /** 获取认知架构运行时状态（G 稀疏路由 / H 主动推断 / P1-D 世界模型 / 原则耦合 / 演化反思） */
  getState: (userId?: string) =>
    request<CognitiveStateResponse>('/agent-cognitive-state', {
      params: userId ? { user_id: userId } : undefined,
    }),
};
