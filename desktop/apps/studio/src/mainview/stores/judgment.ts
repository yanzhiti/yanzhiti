import { create } from "zustand";
import { rpcClient } from "@lib/rpc";

export type JudgmentMode = "shadow" | "enforce";
export type RiskLevel = "high" | "medium" | "low";

export interface JudgmentModelStatus {
  available: boolean;
  model: string;
  port: string;
  degraded: boolean;
  avgLatencyMs: number;
  judgeVersion: string;
}

export interface JudgmentPoint {
  pointId: string;
  label: string;
  mode: JudgmentMode;
  consequence: string;
  enabled: boolean;
  hitCount: number;
  blockCount: number;
  passRate: number;
  questionVersion: string;
}

export interface LedgerFilter {
  pointId?: string;
  limit?: number;
}

export interface RiskPolicy {
  high: string;
  medium: string;
  low: string;
}

interface JudgmentState {
  modelStatus: JudgmentModelStatus | null;
  points: JudgmentPoint[];
  ledgerFilter: LedgerFilter;
  policy: RiskPolicy | null;
  loading: boolean;
  refreshModelStatus: () => Promise<void>;
  refreshPoints: () => Promise<void>;
  refreshPolicy: () => Promise<void>;
  setPointPolicy: (pointId: string, mode: JudgmentMode) => Promise<boolean>;
  setRiskPolicy: (policy: RiskPolicy) => Promise<boolean>;
  setLedgerFilter: (filter: LedgerFilter) => void;
}

export const useJudgmentStore = create<JudgmentState>((set, get) => ({
  modelStatus: null,
  points: [],
  ledgerFilter: { limit: 100 },
  policy: null,
  loading: false,
  refreshModelStatus: async () => {
    try {
      const res = await rpcClient.getJudgmentModelStatus();
      if (res.ok) {
        set({
          modelStatus: {
            available: res.available,
            model: res.model,
            port: res.port,
            degraded: res.degraded,
            avgLatencyMs: res.avgLatencyMs,
            judgeVersion: res.judgeVersion,
          },
        });
      }
    } catch {}
  },
  refreshPoints: async () => {
    try {
      const res = await rpcClient.listJudgmentPoints();
      if (res.ok) {
        set({
          points: res.points.map((p) => ({
            ...p,
            mode: p.mode as JudgmentMode,
          })),
        });
      }
    } catch {}
  },
  refreshPolicy: async () => {
    try {
      const res = await rpcClient.getRiskAuthorizationPolicy();
      if (res.ok) {
        set({ policy: res.policy });
      }
    } catch {}
  },
  setPointPolicy: async (pointId, mode) => {
    try {
      const res = await rpcClient.setJudgmentPointPolicy({ pointId, mode });
      if (res.ok) {
        set({
          points: get().points.map((p) => (p.pointId === pointId ? { ...p, mode } : p)),
        });
        return true;
      }
      return false;
    } catch {
      return false;
    }
  },
  setRiskPolicy: async (policy) => {
    try {
      const res = await rpcClient.setRiskAuthorizationPolicy({ policy });
      if (res.ok) {
        set({ policy });
        return true;
      }
      return false;
    } catch {
      return false;
    }
  },
  setLedgerFilter: (filter) => set({ ledgerFilter: filter }),
}));
