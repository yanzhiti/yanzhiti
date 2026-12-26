import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "@/api";
import { message as antdMessage } from "@/components/ui";

export interface SummaryModelValue {
  provider_id: string;
  model: string;
}

export function useTeamCollaboration() {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [providerId, setProviderId] = useState("");
  const [model, setModel] = useState("");
  // Snapshot of the last saved value, used to detect dirty state.
  const [saved, setSaved] = useState<SummaryModelValue>({
    provider_id: "",
    model: "",
  });

  const fetchSettings = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getSummaryModel();
      const slot = res.summary_model;
      const value: SummaryModelValue = slot
        ? { provider_id: slot.provider_id, model: slot.model }
        : { provider_id: "", model: "" };
      setProviderId(value.provider_id);
      setModel(value.model);
      setSaved(value);
    } catch (err) {
      antdMessage.error(
        t("teamCollaboration.fetchError") || String(err),
      );
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    void fetchSettings();
  }, [fetchSettings]);

  const dirty =
    providerId.trim() !== saved.provider_id ||
    model.trim() !== saved.model;

  const handleSave = useCallback(async () => {
    setSaving(true);
    try {
      const res = await api.updateSummaryModel(
        providerId.trim(),
        model.trim(),
      );
      const slot = res.summary_model;
      const value: SummaryModelValue = slot
        ? { provider_id: slot.provider_id, model: slot.model }
        : { provider_id: "", model: "" };
      setProviderId(value.provider_id);
      setModel(value.model);
      setSaved(value);
      antdMessage.success(t("teamCollaboration.saveSuccess"));
    } catch (err) {
      antdMessage.error(t("teamCollaboration.saveError") || String(err));
    } finally {
      setSaving(false);
    }
  }, [providerId, model, t]);

  return {
    loading,
    saving,
    providerId,
    setProviderId,
    model,
    setModel,
    dirty,
    fetchSettings,
    handleSave,
  };
}
