import { useState, useCallback } from "react";
import { Modal } from "@/components/ui";
import type {
  LocalModelInfo,
  LocalServerStatus,
} from "@/api/types";
import { useAppMessage } from "@/hooks/useAppMessage";
import { useTranslation } from "react-i18next";
import api from "@/api";

export interface UseLocalModelRuntimeParams {
  message: ReturnType<typeof useAppMessage>["message"];
  t: ReturnType<typeof useTranslation>["t"];
  serverStatus: LocalServerStatus | null;
  localModels: LocalModelInfo[];
  onSaved: () => void;
  refreshStatus: (showLoading?: boolean) => Promise<unknown>;
  fetchLocalModels: () => Promise<void>;
  getLocalModelDisplayName: (modelId: string | null) => string | null;
}

export interface UseLocalModelRuntimeResult {
  startingModelName: string | null;
  deletingModelName: string | null;
  stoppingServer: boolean;
  handleStartServer: (model: LocalModelInfo) => Promise<void>;
  handleStopServer: () => Promise<void>;
  handleDeleteModel: (model: LocalModelInfo) => void;
}

export function useLocalModelRuntime({
  message,
  t,
  serverStatus,
  localModels,
  onSaved,
  refreshStatus,
  fetchLocalModels,
  getLocalModelDisplayName,
}: UseLocalModelRuntimeParams): UseLocalModelRuntimeResult {
  const [startingModelName, setStartingModelName] = useState<string | null>(
    null,
  );
  const [deletingModelName, setDeletingModelName] = useState<string | null>(
    null,
  );
  const [stoppingServer, setStoppingServer] = useState(false);

  const handleStartServer = useCallback(
    async (model: LocalModelInfo) => {
      const run = async () => {
        setStartingModelName(model.id);
        try {
          await api.startLocalServer({
            model_id: model.id,
          });
          await refreshStatus();
          onSaved();
        } catch (error) {
          const errMsg =
            error instanceof Error
              ? error.message
              : t("models.localServerStartFailed");
          message.error(errMsg);
        } finally {
          setStartingModelName(null);
        }
      };

      if (
        serverStatus?.available &&
        serverStatus.model_name &&
        serverStatus.model_name !== model.id
      ) {
        Modal.confirm({
          title: t("models.localServerSwitchTitle"),
          content: t("models.localServerSwitchConfirm", {
            current: getLocalModelDisplayName(serverStatus.model_name),
            next: model.name,
          }),
          okText: t("models.localSwitchModel"),
          cancelText: t("models.cancel"),
          onOk: run,
        });
        return;
      }

      await run();
    },
    [localModels, onSaved, refreshStatus, serverStatus, t],
  );

  const handleStopServer = useCallback(async () => {
    setStoppingServer(true);
    try {
      await api.stopLocalServer();
      await refreshStatus();
      onSaved();
    } catch (error) {
      const errMsg =
        error instanceof Error
          ? error.message
          : t("models.localServerStopFailed");
      message.error(errMsg);
    } finally {
      setStoppingServer(false);
    }
  }, [onSaved, refreshStatus, t]);

  const handleDeleteModel = useCallback(
    (model: LocalModelInfo) => {
      Modal.confirm({
        title: t("models.localDeleteModel"),
        content: t("models.localDeleteConfirm", { name: model.name }),
        okText: t("common.delete"),
        okButtonProps: { danger: true },
        cancelText: t("common.cancel"),
        onOk: async () => {
          setDeletingModelName(model.id);
          try {
            await api.deleteLocalModel(model.id);
            message.success(
              t("models.localModelDeleted", { name: model.name }),
            );
            await fetchLocalModels();
            onSaved();
          } catch (error) {
            const errMsg =
              error instanceof Error
                ? error.message
                : t("models.localDeleteFailed");
            message.error(errMsg);
          } finally {
            setDeletingModelName(null);
          }
        },
      });
    },
    [fetchLocalModels, message, onSaved, t],
  );

  return {
    startingModelName,
    deletingModelName,
    stoppingServer,
    handleStartServer,
    handleStopServer,
    handleDeleteModel,
  };
}
