import { create } from "zustand";
import { useAgentStore } from "./agentStore";

interface SpeedModeState {
  /**
   * Whether Speed Mode is active per agentId. Key absent → not yet
   * fetched from backend (UI should treat as loading).
   */
  speedModeByAgent: Record<string, boolean>;

  setSpeedMode: (agentId: string, enabled: boolean) => void;
}

// Backend (agent.json) is the source of truth. State is held in-memory
// only and refilled on every app boot via useSyncSpeedMode — see
// MainLayout. Persisting here would let stale browser cache mask the
// real backend state across tabs / sessions.
export const useSpeedModeStore = create<SpeedModeState>((set) => ({
  speedModeByAgent: {},

  setSpeedMode: (agentId: string, enabled: boolean) =>
    set((state: SpeedModeState) => ({
      speedModeByAgent: { ...state.speedModeByAgent, [agentId]: enabled },
    })),
}));

/** Convenience hook: speed mode status for the currently selected agent.
 *
 * `initialized` is true once useSyncSpeedMode has populated the store
 * for the selected agent.
 */
export function useSpeedMode(): {
  speedMode: boolean;
  initialized: boolean;
  setSpeedMode: (enabled: boolean) => void;
} {
  const { selectedAgent } = useAgentStore();
  const { speedModeByAgent, setSpeedMode } = useSpeedModeStore();
  return {
    speedMode: speedModeByAgent[selectedAgent] ?? false,
    initialized: selectedAgent in speedModeByAgent,
    setSpeedMode: (enabled: boolean) => setSpeedMode(selectedAgent, enabled),
  };
}