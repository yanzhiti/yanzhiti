import { useEffect, useRef } from "react";
import type { ProviderInfo } from "@/api/types";
import { useAppMessage } from "@/hooks/useAppMessage";
import { useTranslation } from "react-i18next";
import {
  getProgressPercent,
  isDownloadActive,
  isBusyDownloadStatus,
  DEFAULT_LOCAL_MAX_CONTEXT_LENGTH,
} from "./shared";
import { useLocalModelConfig } from "./useLocalModelConfig";
import { useLocalModelVerify } from "./useLocalModelVerify";
import { useLocalModelDownload } from "./useLocalModelDownload";
import { useLocalModelRuntime } from "./useLocalModelRuntime";

export interface LocalModelManageModalProps {
  provider: ProviderInfo;
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}

export function useLocalModelHandlers({
  provider,
  open,
  onClose,
  onSaved,
}: LocalModelManageModalProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const onSavedRef = useRef(onSaved);
  const initializedOpenRef = useRef(false);

  useEffect(() => {
    onSavedRef.current = onSaved;
  }, [onSaved]);

  const config = useLocalModelConfig({ provider, onSavedRef, message, t });
  const verify = useLocalModelVerify({ message, t, onSavedRef });

  const download = useLocalModelDownload({
    message,
    t,
    llamacppDownload: verify.llamacppDownload,
    setLlamacppDownload: verify.setLlamacppDownload,
    setModelDownloadState: verify.setModelDownloadState,
    setServerUpdateStatus: verify.setServerUpdateStatus,
    modelDownloadRef: verify.modelDownloadRef,
    previousLlamacppStatusRef: verify.previousLlamacppStatusRef,
    previousModelStatusRef: verify.previousModelStatusRef,
    refreshStatus: verify.refreshStatus,
    startPolling: verify.startPolling,
  });

  const getLocalModelDisplayName = (modelId: string | null) => {
    if (!modelId) {
      return null;
    }
    return (
      verify.localModels.find((model) => model.id === modelId)?.name ?? modelId
    );
  };

  const runtime = useLocalModelRuntime({
    message,
    t,
    serverStatus: verify.serverStatus,
    localModels: verify.localModels,
    onSaved,
    refreshStatus: verify.refreshStatus,
    fetchLocalModels: verify.fetchLocalModels,
    getLocalModelDisplayName,
  });

  useEffect(() => {
    if (!open) {
      initializedOpenRef.current = false;
      return;
    }

    if (initializedOpenRef.current) {
      return;
    }
    initializedOpenRef.current = true;

    config.setAdvancedOpen(false);
    config.setMaxContextLength(DEFAULT_LOCAL_MAX_CONTEXT_LENGTH);
    config.setSavedMaxContextLength(DEFAULT_LOCAL_MAX_CONTEXT_LENGTH);
    config.setServerPort(null);
    config.setSavedServerPort(null);
    config.setGenerateKwargsText(config.initialLocalConfig.generateKwargsText);
    config.setSavedGenerateKwargsText(
      config.initialLocalConfig.generateKwargsText,
    );

    void Promise.all([
      config.fetchLocalConfig(),
      verify.fetchLocalModels(),
      verify.refreshStatus(true),
    ]).then(([, , statuses]) => {
      void verify.refreshUpdateStatus(statuses?.server ?? null);
      if (
        statuses &&
        (isBusyDownloadStatus(statuses.llamacpp.status) ||
          isBusyDownloadStatus(statuses.model.status))
      ) {
        verify.startPolling();
      }
    });

    return () => verify.stopPolling();
  }, [
    config.fetchLocalConfig,
    verify.fetchLocalModels,
    open,
    verify.refreshStatus,
    verify.refreshUpdateStatus,
    verify.startPolling,
    verify.stopPolling,
    config.initialLocalConfig,
  ]);

  const handleClose = () => {
    onClose();
  };

  const isModelDownloading = isDownloadActive(verify.modelDownload);
  const isServerBusy =
    runtime.stoppingServer ||
    runtime.startingModelName !== null ||
    runtime.deletingModelName !== null;
  const isRuntimeInstallable = verify.serverStatus?.installable ?? true;
  const isRuntimeInstalled = Boolean(verify.serverStatus?.installed);
  const runtimeLockedMessage =
    !isRuntimeInstallable && verify.serverStatus?.message
      ? verify.serverStatus.message
      : t("models.localModelsLockedHint");
  const isCustomDownloadDisabled =
    download.customModelRepoId.trim().length === 0 ||
    isModelDownloading ||
    isServerBusy;
  const downloadedModelCount = verify.localModels.filter(
    (model) => model.downloaded,
  ).length;

  const currentRunningModelName = verify.serverStatus?.model_name ?? null;
  const currentRunningModelDisplayName = getLocalModelDisplayName(
    currentRunningModelName,
  );
  const currentModelDownloadName =
    getLocalModelDisplayName(verify.modelDownload?.model_name ?? null) ||
    t("models.localDownloadPending");
  const currentModelDownloadPercent = getProgressPercent(verify.modelDownload);

  return {
    t,
    localModels: verify.localModels,
    customModelRepoId: download.customModelRepoId,
    customModelSource: download.customModelSource,
    loadingLocal: verify.loadingLocal,
    loadingStatus: verify.loadingStatus,
    loadingLocalConfig: config.loadingLocalConfig,
    serverStatus: verify.serverStatus,
    serverUpdateStatus: verify.serverUpdateStatus,
    llamacppDownload: verify.llamacppDownload,
    modelDownload: verify.modelDownload,
    startingModelName: runtime.startingModelName,
    deletingModelName: runtime.deletingModelName,
    stoppingServer: runtime.stoppingServer,
    advancedOpen: config.advancedOpen,
    advancedSaving: config.advancedSaving,
    maxContextLength: config.maxContextLength,
    savedMaxContextLength: config.savedMaxContextLength,
    serverPort: config.serverPort,
    savedServerPort: config.savedServerPort,
    generateKwargsText: config.generateKwargsText,
    savedGenerateKwargsText: config.savedGenerateKwargsText,
    generateKwargsError: config.generateKwargsError,
    setCustomModelRepoId: download.setCustomModelRepoId,
    setCustomModelSource: download.setCustomModelSource,
    setAdvancedOpen: config.setAdvancedOpen,
    setMaxContextLength: config.setMaxContextLength,
    setServerPort: config.setServerPort,
    setGenerateKwargsText: config.setGenerateKwargsText,
    handleClose,
    handleStartLlamacppDownload: download.handleStartLlamacppDownload,
    handleCancelLlamacppDownload: download.handleCancelLlamacppDownload,
    handleStopServer: runtime.handleStopServer,
    handleStartModelDownload: download.handleStartModelDownload,
    handleStartServer: runtime.handleStartServer,
    handleDeleteModel: runtime.handleDeleteModel,
    handleStartCustomModelDownload: download.handleStartCustomModelDownload,
    handleCancelModelDownload: download.handleCancelModelDownload,
    handleSaveMaxContextLength: config.handleSaveMaxContextLength,
    handleSaveServerPort: config.handleSaveServerPort,
    handleSaveGenerateKwargs: config.handleSaveGenerateKwargs,
    isModelDownloading,
    isServerBusy,
    isRuntimeInstallable,
    isRuntimeInstalled,
    runtimeLockedMessage,
    isCustomDownloadDisabled,
    downloadedModelCount,
    currentRunningModelName,
    currentRunningModelDisplayName,
    currentModelDownloadName,
    currentModelDownloadPercent,
  };
}
