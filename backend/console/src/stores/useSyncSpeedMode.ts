import { useEffect } from "react";
import { useAgentStore } from "./agentStore";
import { useSpeedModeStore } from "./speedModeStore";
import { speedModeApi } from "../api/modules/speedMode";

/**
 * Pull Speed Mode state from the backend on every selectedAgent change.
 * Backend (agent.json) is the source of truth — the store is in-memory
 * only, so without this hook the UI would show stale or empty state
 * across reloads and tabs.
 *
 * Mount once at a top-level component (e.g. MainLayout) so every route
 * sees a populated store.
 */
export function useSyncSpeedMode(): void {
  const { selectedAgent } = useAgentStore();
  const setSpeedMode = useSpeedModeStore((s) => s.setSpeedMode);

  useEffect(() => {
    if (!selectedAgent) return;
    let cancelled = false;
    void speedModeApi
      .get()
      .then((state) => {
        if (cancelled) return;
        setSpeedMode(selectedAgent, state.enabled);
      })
      .catch((err: any) => {
        if (cancelled) return;
        // Log so a misconfigured backend is visible — then mark the
        // agent initialized with safe defaults.
        console.warn("Failed to sync speed mode state:", err);
        setSpeedMode(selectedAgent, false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedAgent, setSpeedMode]);
}