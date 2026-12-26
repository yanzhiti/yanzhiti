import { create } from "zustand";
import { rpcClient } from "@lib/rpc";
import type { QueryUsageRequest, UsageAggregate } from "@/shared/usage-dashboard-types";

interface UsageDashboardState {
  loading: boolean;
  error: string | null;
  results: UsageAggregate[];
  groupBy: QueryUsageRequest["groupBy"];
  taskType: string | undefined;
  view: "aggregate" | "trajectory";
  quotaWarning: { percent: number; remaining: string } | null;
  setGroupBy: (g: QueryUsageRequest["groupBy"]) => void;
  setTaskType: (t: string | undefined) => void;
  setView: (v: "aggregate" | "trajectory") => void;
  setQuotaWarning: (w: { percent: number; remaining: string } | null) => void;
  fetch: () => Promise<void>;
}

export const useUsageDashboard = create<UsageDashboardState>((set, get) => ({
  loading: false,
  error: null,
  results: [],
  groupBy: ["taskType"],
  taskType: undefined,
  view: "aggregate",
  quotaWarning: null,
  setGroupBy: (g) => set({ groupBy: g }),
  setTaskType: (t) => set({ taskType: t }),
  setView: (v) => set({ view: v }),
  setQuotaWarning: (w) => set({ quotaWarning: w }),
  fetch: async () => {
    const { groupBy, taskType } = get();
    set({ loading: true, error: null });
    try {
      const res = await rpcClient.queryUsage({ groupBy, taskType });
      if (res.ok) {
        set({ results: res.results, loading: false });
      } else {
        set({ error: res.error ?? "查询失败", loading: false });
      }
    } catch (e) {
      set({ error: String(e), loading: false });
    }
  },
}));
