import prettyBytes from "pretty-bytes";
import type {
  LocalDownloadProgress,
  LocalModelConfig,
  LocalServerStatus,
  LocalServerUpdateStatus,
} from "../../../../../../api/types";

export function isDownloadActive(
  progress: LocalDownloadProgress | null,
): boolean {
  return (
    progress?.status === "pending" ||
    progress?.status === "downloading" ||
    progress?.status === "canceling"
  );
}

export function getProgressPercent(
  progress: LocalDownloadProgress | null,
): number | null {
  if (!progress?.total_bytes || progress.total_bytes <= 0) {
    return null;
  }
  return Math.min(
    100,
    Math.round((progress.downloaded_bytes / progress.total_bytes) * 100),
  );
}

export function formatProgressText(
  progress: LocalDownloadProgress | null,
): string {
  if (!progress) {
    return "";
  }

  const percent = getProgressPercent(progress);
  if (percent === null) {
    return `${prettyBytes(progress.downloaded_bytes)}`;
  }

  return `${percent}% · ${prettyBytes(
    progress.downloaded_bytes,
  )} / ${prettyBytes(progress.total_bytes || 0)}`;
}

// ── Pure helpers extracted from LocalModelManageModal.tsx (round 6, P0#2) ──

const DEFAULT_LOCAL_MAX_CONTEXT_LENGTH = 65536;
const MIN_LOCAL_MAX_CONTEXT_LENGTH = 32768;
const MIN_LOCAL_SERVER_PORT = 1;
const MAX_LOCAL_SERVER_PORT = 65535;

export {
  DEFAULT_LOCAL_MAX_CONTEXT_LENGTH,
  MIN_LOCAL_MAX_CONTEXT_LENGTH,
  MIN_LOCAL_SERVER_PORT,
  MAX_LOCAL_SERVER_PORT,
};

export type LocalDownloadStatus = LocalDownloadProgress["status"];

export function getInitialLocalModelConfig(config?: LocalModelConfig | null): {
  maxContextLength: number;
  port: number | null;
} {
  return {
    maxContextLength:
      typeof config?.max_context_length === "number" &&
      Number.isInteger(config.max_context_length) &&
      config.max_context_length >= MIN_LOCAL_MAX_CONTEXT_LENGTH
        ? config.max_context_length
        : DEFAULT_LOCAL_MAX_CONTEXT_LENGTH,
    port:
      typeof config?.port === "number" &&
      Number.isInteger(config.port) &&
      config.port >= MIN_LOCAL_SERVER_PORT &&
      config.port <= MAX_LOCAL_SERVER_PORT
        ? config.port
        : null,
  };
}

export function isSameServerStatus(
  left: LocalServerStatus | null,
  right: LocalServerStatus | null,
): boolean {
  return (
    left?.available === right?.available &&
    left?.installable === right?.installable &&
    left?.installed === right?.installed &&
    left?.port === right?.port &&
    left?.model_name === right?.model_name &&
    left?.message === right?.message
  );
}

export function isSameServerUpdateStatus(
  left: LocalServerUpdateStatus | null,
  right: LocalServerUpdateStatus | null,
): boolean {
  return left?.has_update === right?.has_update;
}

export function isSameDownloadProgress(
  left: LocalDownloadProgress | null,
  right: LocalDownloadProgress | null,
): boolean {
  return (
    left?.status === right?.status &&
    left?.model_name === right?.model_name &&
    left?.downloaded_bytes === right?.downloaded_bytes &&
    left?.total_bytes === right?.total_bytes &&
    left?.speed_bytes_per_sec === right?.speed_bytes_per_sec &&
    left?.source === right?.source &&
    left?.error === right?.error
  );
}

export function isBusyDownloadStatus(
  status: LocalDownloadStatus | null | undefined,
): boolean {
  return (
    status === "pending" || status === "downloading" || status === "canceling"
  );
}
