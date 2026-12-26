import {
  useState,
  useCallback,
  type Dispatch,
  type SetStateAction,
  type MutableRefObject,
} from "react";
import { Modal } from "@/components/ui";
import type {
  LocalDownloadProgress,
  LocalDownloadSource,
  LocalModelInfo,
  LocalServerUpdateStatus,
} from "@/api/types";
import { useAppMessage } from "@/hooks/useAppMessage";
import { useTranslation } from "react-i18next";
import api from "@/api";

export interface UseLocalModelDownloadParams {
  message: ReturnType<typeof useAppMessage>["message"];
  t: ReturnType<typeof useTranslation>["t"];
  llamacppDownload: LocalDownloadProgress | null;
  setLlamacppDownload: Dispatch<SetStateAction<LocalDownloadProgress | null>>;
  setModelDownloadState: (
    value:
      | LocalDownloadProgress
      | null
      | ((prev: LocalDownloadProgress | null) => LocalDownloadProgress | null),
  ) => void;
  setServerUpdateStatus: Dispatch<
    SetStateAction<LocalServerUpdateStatus | null>
  >;
  modelDownloadRef: MutableRefObject<LocalDownloadProgress | null>;
  previousLlamacppStatusRef: MutableRefObject<string | null>;
  previousModelStatusRef: MutableRefObject<string | null>;
  refreshStatus: (showLoading?: boolean) => Promise<unknown>;
  startPolling: () => void;
}

export interface UseLocalModelDownloadResult {
  customModelRepoId: string;
  customModelSource: LocalDownloadSource;
  setCustomModelRepoId: Dispatch<SetStateAction<string>>;
  setCustomModelSource: Dispatch<SetStateAction<LocalDownloadSource>>;
  handleStartLlamacppDownload: () => Promise<void>;
  handleCancelLlamacppDownload: () => void;
  handleStartModelDownload: (model: LocalModelInfo) => Promise<void>;
  handleStartCustomModelDownload: () => Promise<void>;
  handleCancelModelDownload: (modelName: string) => void;
}

export function useLocalModelDownload({
  message,
  t,
  llamacppDownload,
  setLlamacppDownload,
  setModelDownloadState,
  setServerUpdateStatus,
  modelDownloadRef,
  previousLlamacppStatusRef,
  previousModelStatusRef,
  refreshStatus,
  startPolling,
}: UseLocalModelDownloadParams): UseLocalModelDownloadResult {
  const [customModelRepoId, setCustomModelRepoId] = useState("");
  const [customModelSource, setCustomModelSource] =
    useState<LocalDownloadSource>("huggingface");

  const handleStartLlamacppDownload = useCallback(async () => {
    const previousLlamacppDownload = llamacppDownload;
    const previousLlamacppStatus = previousLlamacppStatusRef.current;

    setLlamacppDownload({
      status: "pending",
      model_name: t("models.localLlamacppName"),
      downloaded_bytes: 0,
      total_bytes: null,
      speed_bytes_per_sec: 0,
      source: null,
      error: null,
      local_path: null,
    });
    previousLlamacppStatusRef.current = "pending";

    try {
      await api.startLlamacppDownload();
      message.success(t("models.localLlamacppInstallStarted"));
      setServerUpdateStatus({ has_update: false });
      await refreshStatus();
      startPolling();
    } catch (error) {
      setLlamacppDownload(previousLlamacppDownload);
      previousLlamacppStatusRef.current = previousLlamacppStatus;
      await refreshStatus();
      startPolling();
      const errMsg =
        error instanceof Error
          ? error.message
          : t("models.localLlamacppInstallFailed");
      message.error(errMsg);
    }
  }, [llamacppDownload, refreshStatus, startPolling, t]);

  const handleCancelLlamacppDownload = useCallback(() => {
    Modal.confirm({
      title: t("models.localCancelDownloadTitle"),
      content: t("models.localCancelDownloadConfirm", {
        repo: t("models.localLlamacppName"),
      }),
      okText: t("models.localCancelDownloadAction"),
      okButtonProps: { danger: true },
      cancelText: t("common.close"),
      onOk: async () => {
        try {
          setLlamacppDownload((prev) =>
            prev
              ? {
                  ...prev,
                  status: "canceling",
                }
              : prev,
          );
          await api.cancelLlamacppDownload();
          message.success(t("models.localDownloadCancelled"));
          await refreshStatus();
          startPolling();
        } catch (error) {
          const errMsg =
            error instanceof Error
              ? error.message
              : t("models.localCancelDownloadFailed");
          message.error(errMsg);
        }
      },
    });
  }, [refreshStatus, startPolling, t]);

  const handleStartModelDownload = useCallback(
    async (model: LocalModelInfo) => {
      const previousModelDownload = modelDownloadRef.current;
      const previousModelStatus = previousModelStatusRef.current;

      setModelDownloadState({
        status: "pending",
        model_name: model.id,
        downloaded_bytes: 0,
        total_bytes: null,
        speed_bytes_per_sec: 0,
        source: model.source,
        error: null,
        local_path: null,
      });
      previousModelStatusRef.current = "pending";

      try {
        await api.startLocalModelDownload(model.id, model.source);
        await refreshStatus();
        startPolling();
      } catch (error) {
        setModelDownloadState(previousModelDownload);
        previousModelStatusRef.current = previousModelStatus;
        const errMsg =
          error instanceof Error
            ? error.message
            : t("models.localDownloadFailed");
        message.error(errMsg);
      }
    },
    [refreshStatus, setModelDownloadState, startPolling, t],
  );

  const handleStartCustomModelDownload = useCallback(async () => {
    const trimmedRepoId = customModelRepoId.trim();

    if (!trimmedRepoId) {
      message.warning(t("models.localRepoIdRequired"));
      return;
    }

    await handleStartModelDownload({
      id: trimmedRepoId,
      name: trimmedRepoId,
      size_bytes: 0,
      downloaded: false,
      source: customModelSource,
    });
  }, [customModelRepoId, customModelSource, handleStartModelDownload, t]);

  const handleCancelModelDownload = useCallback(
    (modelName: string) => {
      Modal.confirm({
        title: t("models.localCancelDownloadTitle"),
        content: t("models.localCancelDownloadConfirm", { repo: modelName }),
        okText: t("models.localCancelDownloadAction"),
        okButtonProps: { danger: true },
        cancelText: t("common.close"),
        onOk: async () => {
          try {
            setModelDownloadState((prev) =>
              prev
                ? {
                    ...prev,
                    status: "canceling",
                  }
                : prev,
            );
            await api.cancelLocalModelDownload();
            message.success(t("models.localDownloadCancelled"));
            await refreshStatus();
            startPolling();
          } catch (error) {
            const errMsg =
              error instanceof Error
                ? error.message
                : t("models.localCancelDownloadFailed");
            message.error(errMsg);
          }
        },
      });
    },
    [refreshStatus, setModelDownloadState, startPolling, t],
  );

  return {
    customModelRepoId,
    customModelSource,
    setCustomModelRepoId,
    setCustomModelSource,
    handleStartLlamacppDownload,
    handleCancelLlamacppDownload,
    handleStartModelDownload,
    handleStartCustomModelDownload,
    handleCancelModelDownload,
  };
}
