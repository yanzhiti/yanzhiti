import React, { useState, useEffect, useMemo } from "react";
import { SaveOutlined } from "@/components/ui/icons";
import { Select, Button, Card } from "@/components/ui";
import type { ModelSlotConfig } from "../../../../../api/types";
import api from "../../../../../api";
import { useTranslation } from "react-i18next";
import { useAppMessage } from "../../../../../hooks/useAppMessage";
import { confirmFreeModelSwitch } from "@/utils/freeModelSwitchWarning";
import styles from "../../index.module.less";

interface EvolutionModelSectionProps {
  providers: Array<{
    id: string;
    name: string;
    models?: Array<{ id: string; name: string; is_free?: boolean }>;
    extra_models?: Array<{ id: string; name: string; is_free?: boolean }>;
    base_url?: string;
    api_key?: string;
    is_custom: boolean;
    is_local?: boolean;
    require_api_key?: boolean;
  }>;
  onSaved: () => void;
}

/**
 * 进化用模型配置卡片。
 *
 * 与「默认模型（全局）」相互独立：此处选择的模型专供自演进 / RSI 循环引擎使用，
 * 写入独立的 ``evolution`` scope（后端落盘到 providers/evolution_model.json），
 * 不会改动聊天默认模型，也不回写默认 agent。组件自行按需拉取当前进化模型槽，
 * 因此无需父组件透传 global 的 activeModels。
 */
export const EvolutionModelSection = React.memo(function EvolutionModelSection({
  providers,
  onSaved,
}: EvolutionModelSectionProps) {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [selectedProviderId, setSelectedProviderId] = useState<
    string | undefined
  >(undefined);
  const [selectedModel, setSelectedModel] = useState<string | undefined>(
    undefined,
  );
  const [dirty, setDirty] = useState(false);
  const { message } = useAppMessage();

  // 仅展示已配置、且拥有可用模型的提供商（与全局默认模型卡片口径一致）
  const eligible = useMemo(
    () =>
      providers.filter((p) => {
        const hasModels =
          (p.models?.length ?? 0) + (p.extra_models?.length ?? 0) > 0;
        if (!hasModels) return false;
        if (p.require_api_key === false) return !!p.base_url;
        if (p.is_custom) return !!p.base_url;
        if (p.require_api_key ?? true) return !!p.api_key;
        return true;
      }),
    [providers],
  );

  // 加载当前进化用模型（独立 scope，与全局默认模型解耦）
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .getActiveModels({ scope: "evolution" })
      .then((res) => {
        if (cancelled) return;
        const slot = res?.active_llm as ModelSlotConfig | undefined;
        if (slot) {
          setSelectedProviderId(slot.provider_id || undefined);
          setSelectedModel(slot.model || undefined);
        }
        setDirty(false);
      })
      .catch(() => {
        // 没有进化模型配置时保持空，不阻断页面渲染
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const chosenProvider = providers.find((p) => p.id === selectedProviderId);
  const modelOptions = [
    ...(chosenProvider?.models ?? []),
    ...(chosenProvider?.extra_models ?? []),
  ];
  const hasModels = modelOptions.length > 0;

  const handleProviderChange = (pid: string) => {
    setSelectedProviderId(pid);
    setSelectedModel(undefined);
    setDirty(true);
  };

  const handleModelChange = (model: string) => {
    setSelectedModel(model);
    setDirty(true);
  };

  const handleSave = async () => {
    if (!selectedProviderId || !selectedModel) return;

    const selectedProvider = providers.find((p) => p.id === selectedProviderId);
    const selectedModelInfo = [
      ...(selectedProvider?.models ?? []),
      ...(selectedProvider?.extra_models ?? []),
    ].find((model) => model.id === selectedModel);

    if (selectedProvider && selectedModelInfo) {
      const confirmed = await confirmFreeModelSwitch({
        provider: selectedProvider,
        model: selectedModelInfo,
        t,
      });
      if (!confirmed) return;
    }

    setSaving(true);
    try {
      await api.setActiveLlm({
        provider_id: selectedProviderId,
        model: selectedModel,
        scope: "evolution",
      });
      message.success(t("models.evolutionModelUpdated"));
      // 重新拉取已保存的进化模型槽，确认落盘并把“已选值”置为权威来源，
      // 同时刷新“已保存”状态；不依赖父级 loading 重挂载，避免选择项被清空。
      try {
        const res = await api.getActiveModels({ scope: "evolution" });
        const slot = res?.active_llm as ModelSlotConfig | undefined;
        if (slot) {
          setSelectedProviderId(slot.provider_id || undefined);
          setSelectedModel(slot.model || undefined);
        }
      } catch {
        /* 拉取失败则以本地已选值为准，不阻断保存成功的反馈 */
      }
      setDirty(false);
      onSaved();
    } catch (error) {
      const errMsg =
        error instanceof Error ? error.message : t("models.failedToSave");
      message.error(errMsg);
    } finally {
      setSaving(false);
    }
  };

  const isActive = !dirty && !!selectedProviderId && !!selectedModel && !loading;
  const canSave = dirty && !!selectedProviderId && !!selectedModel;

  return (
    <Card className={styles.slotSection} title={t("models.evolutionModel")}>
      <div className={styles.slotForm}>
        <div className={styles.slotField}>
          <label className={styles.slotLabel}>{t("models.provider")}</label>
          <Select
            style={{ width: "100%" }}
            placeholder={t("models.selectProvider")}
            value={selectedProviderId}
            onChange={handleProviderChange}
            options={eligible.map((p) => ({
              value: p.id,
              label: p.name,
            }))}
          />
        </div>

        <div className={styles.slotField}>
          <label className={styles.slotLabel}>{t("models.model")}</label>
          <Select
            style={{ width: "100%" }}
            placeholder={
              hasModels ? t("models.selectModel") : t("models.addModelFirst")
            }
            disabled={!hasModels}
            showSearch
            optionFilterProp="label"
            value={selectedModel}
            onChange={handleModelChange}
            options={modelOptions.map((m) => ({
              value: m.id,
              label: `${m.name} (${m.id})`,
            }))}
          />
        </div>

        <div className={[styles.slotField, styles.slotActionField].join(" ")}>
          <label
            className={[styles.slotLabel, styles.visuallyHiddenLabel].join(" ")}
          >
            {t("models.actions")}
          </label>
          <Button
            type="primary"
            loading={saving}
            disabled={!canSave}
            onClick={handleSave}
            block
            icon={<SaveOutlined />}
          >
            {isActive ? t("models.saved") : t("models.save")}
          </Button>
        </div>
      </div>
      <p className={styles.slotDescription}>{t("models.evolutionDescription")}</p>
      <p className={[styles.slotDescription, styles.slotScopeHint].join(" ")}>
        {t("models.evolutionScopeHint")}
      </p>
    </Card>
  );
});
