import {
  useState,
  useCallback,
  useRef,
  type MutableRefObject,
} from "react";
import type {
  LocalDownloadProgress,
  LocalModelInfo,
  LocalServerStatus,
  LocalServerUpdateStatus,
} from "@/api/types";
import { useAppMessage } from "@/hooks/useAppMessage";
import { useTranslation } from "react-i18next";
import api from "@/api";
import {
  isSameServerStatus,
  isSameServerUpdateStatus,
  isSameDownloadProgress,
  isBusyDownloadStatus,
} from "./shared";

const POLL_INTERVAL_MS = 3000;

export interface UseLocalModelVerifyParams {
  message: ReturnType<typeof useAppMessage>["message"];
  t: ReturnType<typeof useTranslation>["t"];
  onSavedRef: MutableRefObject<() => void>;
}

export function useLocalModelVerify({
  message,
  t,
  onSavedRef,
}: UseLocalModelVerifyParams) {
  const [localModels, setLocalModels] = useState<LocalModelInfo[]>([]);
  const [loadingLocal, setLoadingLocal] = useState(false);
  const [loadingStatus, setLoadingStatus] = useState(false);
  const [serverStatus, setServerStatus] = useState<LocalServerStatus | null>(
    null,
  );
  const [serverUpdateStatus, setServerUpdateStatus] =
    useState<LocalServerUpdateStatus | null>(null);
  const [llamacppDownload, setLlamacppDownload] =
    useState<LocalDownloadProgress | null>(null);
  const [modelDownload, setModelDownload] =
    useState<LocalDownloadProgress | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const modelDownloadRef = useRef<LocalDownloadProgress | null>(null);
  const previousLlamacppStatusRef = useRef<string | null>(null);
  const previousModelStatusRef = useRef<string | null>(null);

  const stopPolling = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  const fetchLocalModels = useCallback(async () => {
    setLoadingLocal(true);
    try {
      const data = await api.listRecommendedLocalModels();
      setLocalModels(Array.isArray(data) ? data : []);
    } catch {
      setLocalModels([]);
    } finally {
      setLoadingLocal(false);
    }
  }, []);

  const setModelDownloadState = useCallback(
    (
      value:
        | LocalDownloadProgress
        | null
        | ((
            prev: LocalDownloadProgress | null,
          ) => LocalDownloadProgress | null),
    ) => {
      setModelDownload((prev) => {
        const next = typeof value === "function" ? value(prev) : value;
        modelDownloadRef.current = next;
        return next;
      });
    },
    [],
  );

  const refreshUpdateStatus = useCallback(
    async (nextServerStatus?: LocalServerStatus | null) => {
      const effectiveServerStatus = nextServerStatus ?? serverStatus;

      if (
        !effectiveServerStatus?.installable ||
        !effectiveServerStatus.installed
      ) {
        const fallbackStatus = { has_update: false };
        setServerUpdateStatus((prev) =>
          isSameServerUpdateStatus(prev, fallbackStatus)
            ? prev
            : fallbackStatus,
        );
        return fallbackStatus;
      }

      try {
        const nextUpdateStatus = await api.getLocalServerUpdateStatus();
        setServerUpdateStatus((prev) =>
          isSameServerUpdateStatus(prev, nextUpdateStatus)
            ? prev
            : nextUpdateStatus,
        );
        return nextUpdateStatus;
      } catch {
        return null;
      }
    },
    [serverStatus],
  );

  const refreshStatus = useCallback(
    async (showLoading = false) => {
      if (showLoading) {
        setLoadingStatus(true);
      }
      try {
        const [nextServerStatus, nextLlamacppDownload, nextModelDownload] =
          await Promise.all([
            api.getLocalServerStatus(),
            api.getLlamacppDownloadProgress(),
            api.getLocalModelDownloadProgress(),
          ]);

        setServerStatus((prev) =>
          isSameServerStatus(prev, nextServerStatus) ? prev : nextServerStatus,
        );
        if (!nextServerStatus.installable || !nextServerStatus.installed) {
          setServerUpdateStatus((prev) =>
            isSameServerUpdateStatus(prev, { has_update: false })
              ? prev
              : { has_update: false },
          );
        }
        setLlamacppDownload((prev) =>
          isSameDownloadProgress(prev, nextLlamacppDownload)
            ? prev
            : nextLlamacppDownload,
        );
        setModelDownloadState((prev) =>
          isSameDownloadProgress(prev, nextModelDownload)
            ? prev
            : nextModelDownload,
        );

        if (
          (previousLlamacppStatusRef.current === "pending" ||
            previousLlamacppStatusRef.current === "downloading") &&
          nextLlamacppDownload.status === "completed"
        ) {
          message.success(t("models.localLlamacppInstallSuccess"));
          setServerUpdateStatus((prev) =>
            isSameServerUpdateStatus(prev, { has_update: false })
              ? prev
              : { has_update: false },
          );
          void refreshUpdateStatus(nextServerStatus);
        }

        if (
          (previousModelStatusRef.current === "pending" ||
            previousModelStatusRef.current === "downloading") &&
          nextModelDownload.status === "completed"
        ) {
          message.success(t("models.localDownloadSuccess"));
          onSavedRef.current();
          void fetchLocalModels();
        }

        if (
          previousLlamacppStatusRef.current !== "failed" &&
          nextLlamacppDownload.status === "failed" &&
          nextLlamacppDownload.error
        ) {
          message.error(nextLlamacppDownload.error);
        }
        if (
          previousModelStatusRef.current !== "failed" &&
          nextModelDownload.status === "failed" &&
          nextModelDownload.error
        ) {
          message.error(nextModelDownload.error);
        }

        previousLlamacppStatusRef.current = nextLlamacppDownload.status;
        previousModelStatusRef.current = nextModelDownload.status;

        if (
          !isBusyDownloadStatus(nextLlamacppDownload.status) &&
          !isBusyDownloadStatus(nextModelDownload.status)
        ) {
          stopPolling();
        }

        return {
          server: nextServerStatus,
          llamacpp: nextLlamacppDownload,
          model: nextModelDownload,
        };
      } catch {
        return null;
      } finally {
        if (showLoading) {
          setLoadingStatus(false);
        }
      }
    },
    [fetchLocalModels, refreshUpdateStatus, stopPolling, t],
  );

  const startPolling = useCallback(() => {
    if (pollRef.current) return;
    pollRef.current = setInterval(() => {
      void refreshStatus();
    }, POLL_INTERVAL_MS);
  }, [refreshStatus]);

  return {
    localModels,
    loadingLocal,
    loadingStatus,
    serverStatus,
    serverUpdateStatus,
    llamacppDownload,
    modelDownload,
    modelDownloadRef,
    previousLlamacppStatusRef,
    previousModelStatusRef,
    setLlamacppDownload,
    setServerUpdateStatus,
    setModelDownloadState,
    fetchLocalModels,
    refreshUpdateStatus,
    refreshStatus,
    startPolling,
    stopPolling,
  };
}
