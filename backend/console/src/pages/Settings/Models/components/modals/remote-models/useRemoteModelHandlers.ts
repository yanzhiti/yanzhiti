import { useState, useEffect, useMemo } from "react";
import { Form, Modal } from "@/components/ui";
import { useTranslation } from "react-i18next";
import type {
  ProviderInfo,
  SeriesResponse,
  ModelInfo,
  ExtendedModelInfo,
} from "@/api/types";
import api from "@/api";
import { useTheme } from "@/contexts/ThemeContext";
import { useAppMessage } from "@/hooks/useAppMessage";
import {
  getLocalizedTestConnectionMessage,
  getTestConnectionFailureDetail,
} from "../testConnectionMessage";
import { tagColors, type TagColorSet } from "./shared";

export interface RemoteModelManageModalProps {
  provider: ProviderInfo;
  open: boolean;
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}

/** 单条测试连接结果 */
export interface TestResultEntry {
  success: boolean;
  message?: string;
  timestamp: number;
}

export interface UseRemoteModelHandlersResult {
  t: ReturnType<typeof useTranslation>["t"];
  isDark: boolean;
  colors: TagColorSet;
  isOpenRouter: boolean;
  supportsAutoDiscover: boolean | undefined;
  form: ReturnType<typeof Form.useForm>[0];
  // state values
  adding: boolean;
  saving: boolean;
  discoveringModels: boolean;
  testingModelId: string | null;
  probingModelId: string | null;
  configOpenModelId: string | null;
  modelSearchQuery: string;
  showFilters: boolean;
  availableSeries: string[];
  discoveredModels: ExtendedModelInfo[];
  selectedSeries: string[];
  selectedInputModalities: string[];
  showFreeOnly: boolean;
  loadingFilters: boolean;
  loadingDiscoveredModels: boolean;
  extraModelIds: Set<string>;
  filteredModels: ModelInfo[];
  testResults: Record<string, TestResultEntry>;
  // setters used by JSX
  setAdding: (value: boolean) => void;
  setModelSearchQuery: (value: string) => void;
  setShowFilters: (value: boolean) => void;
  setSelectedSeries: (value: string[]) => void;
  setSelectedInputModalities: (value: string[]) => void;
  setShowFreeOnly: (value: boolean) => void;
  setConfigOpenModelId: (value: string | null) => void;
  // handlers
  handleAddModel: () => Promise<void>;
  handleTestModel: (modelId: string) => Promise<void>;
  handleProbeMultimodal: (modelId: string) => Promise<void>;
  handleRemoveModel: (modelId: string, modelName: string) => void;
  handleClose: () => void;
  handleFetchModels: () => Promise<void>;
  handleAddFilteredModel: (model: ExtendedModelInfo) => Promise<void>;
  handleAutoDiscoverModels: () => Promise<void>;
}

export function useRemoteModelHandlers({
  provider,
  onClose,
  onSaved,
}: RemoteModelManageModalProps): UseRemoteModelHandlersResult {
  const { t } = useTranslation();
  const { isDark } = useTheme();
  const { message } = useAppMessage();
  const supportsAutoDiscover = provider.support_model_discovery;
  const [adding, setAdding] = useState(false);
  const [saving, setSaving] = useState(false);
  const [discoveringModels, setDiscoveringModels] = useState(false);
  const [testingModelId, setTestingModelId] = useState<string | null>(null);
  const [probingModelId, setProbingModelId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, TestResultEntry>>({});
  const [configOpenModelId, setConfigOpenModelId] = useState<string | null>(
    null,
  );
  const [modelSearchQuery, setModelSearchQuery] = useState("");
  const [form] = Form.useForm();
  const isOpenRouter = provider.id === "openrouter";
  const [showFilters, setShowFilters] = useState(false);
  const [availableSeries, setAvailableSeries] = useState<string[]>([]);
  const [discoveredModels, setDiscoveredModels] = useState<ExtendedModelInfo[]>(
    [],
  );
  const [selectedSeries, setSelectedSeries] = useState<string[]>([]);
  const [selectedInputModalities, setSelectedInputModalities] = useState<
    string[]
  >([]);
  const [showFreeOnly, setShowFreeOnly] = useState(false);
  const [loadingFilters, setLoadingFilters] = useState(false);

  const [loadingDiscoveredModels, setLoadingDiscoveredModels] = useState(false);

  const extraModelIds = new Set((provider.extra_models || []).map((m) => m.id));

  const doAddModel = async (id: string, name: string) => {
    await api.addModel(provider.id, { id, name });
    message.success(t("models.modelAdded", { name }));
    form.resetFields();
    setAdding(false);
    onSaved();
  };

  const handleAddModel = async () => {
    try {
      const values = await form.validateFields();
      const id = values.id.trim();
      const name = values.name?.trim() || id;
      const modelAlreadyExists = [
        ...(provider.models ?? []),
        ...(provider.extra_models ?? []),
      ].some((model) => (model.id || '').trim() === id);

      if (modelAlreadyExists) {
        message.warning(t("models.modelAlreadyExists", { id }));
        return;
      }

      // 本地 provider（如 LM Studio）不做单模型连接测试，直接添加
      if (provider.is_local) {
        setSaving(true);
        try {
          await doAddModel(id, name);
        } catch (error) {
          const errMsg =
            error instanceof Error ? error.message : t("models.modelAddFailed");
          message.error(errMsg);
        } finally {
          setSaving(false);
        }
        return;
      }

      setSaving(true);
      const testResult = await api.testModelConnection(provider.id, {
        model_id: id,
      });

      if (!testResult.success) {
        setSaving(false);
        const failureDetail =
          getTestConnectionFailureDetail(testResult.message) ||
          t("models.modelTestFailed");
        Modal.confirm({
          title: t("models.testConnectionFailed"),
          content: t("models.modelTestFailedConfirm", {
            message: failureDetail,
          }),
          okText: t("models.addModel"),
          cancelText: t("models.cancel"),
          onOk: async () => {
            setSaving(true);
            try {
              await doAddModel(id, name);
            } catch (error) {
              const errMsg =
                error instanceof Error
                  ? error.message
                  : t("models.modelAddFailed");
              message.error(errMsg);
            } finally {
              setSaving(false);
            }
          },
        });
        return;
      }

      await doAddModel(id, name);
    } catch (error) {
      if (error && typeof error === "object" && "errorFields" in error) return;
      const errMsg =
        error instanceof Error ? error.message : t("models.modelAddFailed");
      message.error(errMsg);
    } finally {
      setSaving(false);
    }
  };

  const handleTestModel = async (modelId: string) => {
    setTestingModelId(modelId);
    try {
      const result = await api.testModelConnection(provider.id, {
        model_id: modelId,
      });
      setTestResults((prev) => ({
        ...prev,
        [modelId]: {
          success: result.success,
          message: result.message,
          timestamp: Date.now(),
        },
      }));
      if (result.success) {
        message.success(getLocalizedTestConnectionMessage(result, t));
      } else {
        message.warning(getLocalizedTestConnectionMessage(result, t));
      }
    } catch (error) {
      const errMsg =
        error instanceof Error
          ? error.message
          : t("models.testConnectionError");
      setTestResults((prev) => ({
        ...prev,
        [modelId]: {
          success: false,
          message: errMsg,
          timestamp: Date.now(),
        },
      }));
      message.error(errMsg);
    } finally {
      setTestingModelId(null);
    }
  };

  const handleProbeMultimodal = async (modelId: string) => {
    setProbingModelId(modelId);
    try {
      const result = await api.probeMultimodal(provider.id, modelId);
      const parts: string[] = [];
      if (result.supports_image) parts.push(t("models.probeImage"));

      if (result.supports_video) parts.push(t("models.probeVideo"));

      if (parts.length > 0) {
        message.success(
          t("models.probeSupported", {
            types: parts.join(", "),
          }),
        );
      } else {
        message.info(t("models.probeNotSupported"));
      }
      await onSaved();
    } catch (error) {
      const errMsg =
        error instanceof Error ? error.message : t("models.probeFailed");

      message.error(errMsg);
    } finally {
      setProbingModelId(null);
    }
  };

  const handleRemoveModel = (modelId: string, modelName: string) => {
    Modal.confirm({
      title: t("models.removeModel"),
      content: t("models.removeModelConfirm", {
        name: modelName,
        provider: provider.name,
      }),
      okText: t("common.delete"),
      okButtonProps: { danger: true },
      cancelText: t("models.cancel"),
      onOk: async () => {
        try {
          await api.removeModel(provider.id, modelId);
          message.success(t("models.modelRemoved", { name: modelName }));
          await onSaved();
        } catch (error) {
          const errMsg =
            error instanceof Error
              ? error.message
              : t("models.modelRemoveFailed");
          message.error(errMsg);
        }
      },
    });
  };

  const handleClose = () => {
    setAdding(false);
    setConfigOpenModelId(null);
    setModelSearchQuery("");
    form.resetFields();
    onClose();
  };

  useEffect(() => {
    if (isOpenRouter) {
      api
        .getOpenRouterSeries()
        .then((res: SeriesResponse) => {
          const series = res.series || [];
          setAvailableSeries(series);
          setSelectedSeries((prev) =>
            prev.length === 0
              ? series
              : prev.filter((item: any) => series.includes(item)),
          );
        })
        .catch(() => {
          setAvailableSeries([]);
          setSelectedSeries([]);
        });
    }
  }, [isOpenRouter]);

  const handleFetchModels = async () => {
    if (!isOpenRouter) return;

    setLoadingFilters(true);
    try {
      const filterBody: Record<string, unknown> = {};
      const hasPartialProviderSelection =
        selectedSeries.length > 0 &&
        selectedSeries.length < availableSeries.length;
      if (hasPartialProviderSelection) {
        filterBody.providers = selectedSeries;
      }
      if (selectedInputModalities.length > 0) {
        filterBody.input_modalities = selectedInputModalities;
      }
      if (showFreeOnly) {
        filterBody.is_free = true;
      }

      const result = await api.filterOpenRouterModels(filterBody);
      if (result.success) {
        setDiscoveredModels(result.models || []);
        message.success(
          t("models.filteredModelsLoaded", { count: result.total_count }),
        );
      } else {
        message.error(t("models.filterFailed"));
      }
    } catch {
      message.error(t("models.filterFailed"));
    } finally {
      setLoadingFilters(false);
    }
  };

  const handleAddFilteredModel = async (model: ExtendedModelInfo) => {
    setSaving(true);
    try {
      await api.addModel(provider.id, {
        id: model.id,
        name: model.name,
        is_free: model.is_free,
        supports_multimodal: model.supports_multimodal,
        supports_image: model.supports_image,
        supports_video: model.supports_video,
        probe_source: model.probe_source,
      });
      message.success(t("models.modelAdded", { name: model.name }));
      await onSaved();
      setDiscoveredModels((prev) => prev.filter((m) => m.id !== model.id));
    } catch {
      message.error(t("models.modelAddFailed"));
    } finally {
      setSaving(false);
    }
  };

  const handleAutoDiscoverModels = async () => {
    setDiscoveringModels(true);
    try {
      const result = await api.discoverModels(provider.id, undefined, true, true);

      if (!result.success) {
        message.error(result.message || t("models.autoDiscoverModelsFailed"));
        return;
      }

      await onSaved();

      if (result.added_count > 0) {
        message.success(
          t("models.autoDiscoverModelsSuccess", {
            count: result.added_count,
          }),
        );
        return;
      }

      message.info(
        result.message ||
          t("models.autoDiscoverModelsNoNew", {
            count: result.models.length,
          }),
      );
    } catch (error) {
      const errMsg =
        error instanceof Error
          ? error.message
          : t("models.autoDiscoverModelsFailed");
      message.error(errMsg);
    } finally {
      setDiscoveringModels(false);
    }
  };

  useEffect(() => {
    if (!adding) {
      setDiscoveredModels([]);
      return;
    }
    setLoadingDiscoveredModels(true);
    api
      .discoverModels(provider.id, undefined, false)
      .then((result) => {
        const sorted = result.models
          .slice()
          .sort((a: any, b: any) => a.id.localeCompare(b.id));
        setDiscoveredModels(sorted as unknown as ExtendedModelInfo[]);
      })
      .catch(() => setDiscoveredModels([]))
      .finally(() => setLoadingDiscoveredModels(false));
  }, [adding, provider.id]);

  useEffect(() => {
    if (!isOpenRouter || !adding) return;
    setAdding(false);
    form.resetFields();
  }, [adding, form, isOpenRouter]);

  const filteredModels = useMemo(() => {
    const all_models = [
      ...(provider.extra_models ?? []),
      ...(provider.models ?? []),
    ];
    const q = modelSearchQuery.trim().toLowerCase();
    if (!q) return all_models;
    return all_models.filter(
      (m) => m.name.toLowerCase().includes(q) || m.id.toLowerCase().includes(q),
    );
  }, [provider.models, provider.extra_models, modelSearchQuery]);

  const colors = tagColors(isDark);

  return {
    t,
    isDark,
    colors,
    isOpenRouter,
    supportsAutoDiscover,
    form,
    adding,
    saving,
    discoveringModels,
    testingModelId,
    probingModelId,
    configOpenModelId,
    testResults,
    modelSearchQuery,
    showFilters,
    availableSeries,
    discoveredModels,
    selectedSeries,
    selectedInputModalities,
    showFreeOnly,
    loadingFilters,
    loadingDiscoveredModels,
    extraModelIds,
    filteredModels,
    setAdding,
    setModelSearchQuery,
    setShowFilters,
    setSelectedSeries,
    setSelectedInputModalities,
    setShowFreeOnly,
    setConfigOpenModelId,
    handleAddModel,
    handleTestModel,
    handleProbeMultimodal,
    handleRemoveModel,
    handleClose,
    handleFetchModels,
    handleAddFilteredModel,
    handleAutoDiscoverModels,
  };
}
