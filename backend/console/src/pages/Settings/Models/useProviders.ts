import { useState, useEffect, useCallback } from "react";
import api from "../../../api";
import type { ProviderInfo, ActiveModelsInfo } from "../../../api/types";
import { useAgentStore } from "../../../stores/agentStore";

export function useProviders() {
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [activeModels, setActiveModels] = useState<ActiveModelsInfo | null>(
    null,
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const { selectedAgent } = useAgentStore();

  const fetchAll = useCallback(async (showLoading = true) => {
    if (showLoading) {
      setLoading(true);
    }
    setError(null);
    try {
      const [provData, activeData] = await Promise.all([
        api.listProviders(),
        api.getActiveModels({ scope: "global" }),
      ]);
      if (!Array.isArray(provData)) {
        throw new Error(
          "Unexpected API response. Is VITE_API_BASE_URL configured correctly?",
        );
      }
      setProviders(provData);
      if (activeData) setActiveModels(activeData);
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Failed to load provider data";
      console.error("Failed to load providers:", err);
      setError(msg);
    } finally {
      if (showLoading) {
        setLoading(false);
      }
    }
  }, []);

  /** Refresh provider list AND force-discover models for discovery-capable providers. */
  const refreshWithDiscovery = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      // 1. Fetch current provider list first (to know who supports discovery)
      const [provData, activeData] = await Promise.all([
        api.listProviders(),
        api.getActiveModels({ scope: "global" }),
      ]);
      if (!Array.isArray(provData)) {
        throw new Error(
          "Unexpected API response. Is VITE_API_BASE_URL configured correctly?",
        );
      }
      setProviders(provData);
      if (activeData) setActiveModels(activeData);

      // 2. Trigger force-refresh discover for all discovery-capable providers
      const discoverable = (provData as ProviderInfo[]).filter(
        (p) => p.support_model_discovery,
      );
      if (discoverable.length > 0) {
        await Promise.allSettled(
          discoverable.map((p) =>
            api.discoverModels(p.id, undefined, true, true),
          ),
        );
        // 3. Re-fetch to pick up newly discovered models
        const [updatedProv, updatedActive] = await Promise.all([
          api.listProviders(),
          api.getActiveModels({ scope: "global" }),
        ]);
        if (Array.isArray(updatedProv)) setProviders(updatedProv);
        if (updatedActive) setActiveModels(updatedActive);
      }
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Failed to load provider data";
      console.error("Failed to refresh providers:", err);
      setError(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  // Re-fetch when agent changes to ensure UI stays in sync even though
  // this page uses scope:"global". If future requirements add agent-scoped
  // models, this dependency will be needed.
  useEffect(() => {
    fetchAll();
  }, [fetchAll, selectedAgent]);

  return {
    providers,
    activeModels,
    loading,
    error,
    fetchAll,
    refreshWithDiscovery,
  };
}
