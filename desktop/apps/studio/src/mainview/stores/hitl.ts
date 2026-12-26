import { create } from "zustand";

export type HitlFilter = "all" | "pending" | "approved" | "rejected" | "corrected";

type HitlState = {
  filter: HitlFilter;
  setFilter: (filter: HitlFilter) => void;
};

export const useHitlStore = create<HitlState>((set) => ({
  filter: "pending",
  setFilter: (filter) => set({ filter }),
}));
