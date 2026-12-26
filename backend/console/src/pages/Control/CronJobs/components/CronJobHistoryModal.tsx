import { useState, useEffect } from "react";
import { Modal } from "@/components/ui";
import dayjs from "dayjs";
import timezone from "dayjs/plugin/timezone";
import utc from "dayjs/plugin/utc";
import { useTranslation } from "react-i18next";
import api from "../../../../api";
import type {
  CronJobExecutionRecord,
  CronJobSpecOutput,
} from "../../../../api/types";
import styles from "../index.module.less";

dayjs.extend(utc);
dayjs.extend(timezone);

type CronJob = CronJobSpecOutput;

const HISTORY_ERROR_PREVIEW_LINES = 4;
const HISTORY_ERROR_PREVIEW_CHARS = 280;

const shouldShowErrorToggle = (errorText: string) => {
  const lineCount = errorText.split("\n").length;
  return (
    lineCount > HISTORY_ERROR_PREVIEW_LINES ||
    errorText.length > HISTORY_ERROR_PREVIEW_CHARS
  );
};

interface CronJobHistoryModalProps {
  job: CronJob | null;
  userTimezone: string;
  onClose: () => void;
}

export function CronJobHistoryModal({
  job,
  userTimezone,
  onClose,
}: CronJobHistoryModalProps) {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(false);
  const [records, setRecords] = useState<CronJobExecutionRecord[]>([]);
  const [expandedErrors, setExpandedErrors] = useState<Set<string>>(
    new Set(),
  );

  useEffect(() => {
    if (!job) {
      setRecords([]);
      setExpandedErrors(new Set());
      return;
    }
    let cancelled = false;
    setExpandedErrors(new Set());
    setLoading(true);
    api
      .getCronJobHistory(job.id)
      .then((res: any) => {
        if (!cancelled) {
          setRecords(res || []);
        }
      })
      .catch((error: any) => {
        console.error("Failed to fetch cron history", error);
        if (!cancelled) {
          setRecords([]);
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [job]);

  const toggleError = (recordKey: string) => {
    setExpandedErrors((prev) => {
      const next = new Set(prev);
      if (next.has(recordKey)) {
        next.delete(recordKey);
      } else {
        next.add(recordKey);
      }
      return next;
    });
  };

  return (
    <Modal
      visible={job !== null}
      title={t("cronJobs.historyTitle", { name: job?.name ?? "" })}
      footer={null}
      onCancel={onClose}
    >
      <div className={styles.historyList}>
        {loading ? (
          <div className={styles.historyEmpty}>{t("common.loading")}</div>
        ) : records.length === 0 ? (
          <div className={styles.historyEmpty}>
            {t("cronJobs.historyEmpty")}
          </div>
        ) : (
          records.map((record: any, index: any) => (
            <div
              key={`${record.run_at}-${index}`}
              className={styles.historyItem}
            >
              <div className={styles.historyItemMain}>
                <span className={styles.historyItemTime}>
                  {dayjs(record.run_at)
                    .tz(userTimezone)
                    .format("YYYY-MM-DD HH:mm:ss")}
                </span>
                <span
                  className={`${styles.historyItemStatus} ${
                    record.status === "success"
                      ? styles.historyItemStatusSuccess
                      : styles.historyItemStatusError
                  }`}
                >
                  {record.status === "success"
                    ? t("cronJobs.historyStatusSuccess")
                    : record.status === "running"
                    ? t("cronJobs.historyStatusRunning")
                    : record.status === "cancelled"
                    ? t("cronJobs.historyStatusCancelled")
                    : t("cronJobs.historyStatusFailed")}
                </span>
              </div>
              <div className={styles.historyItemMeta}>
                {record.trigger === "manual"
                  ? t("cronJobs.historyTriggerManual")
                  : t("cronJobs.historyTriggerScheduled")}
              </div>
              {record.error &&
                (() => {
                  const recordKey = `${record.run_at}-${index}`;
                  const expanded = expandedErrors.has(recordKey);
                  const showToggle = shouldShowErrorToggle(record.error);
                  return (
                    <div>
                      <div
                        className={`${styles.historyItemError} ${
                          !expanded && showToggle
                            ? styles.historyItemErrorCollapsed
                            : ""
                        }`}
                      >
                        {record.error}
                      </div>
                      {showToggle && (
                        <button
                          type="button"
                          className={styles.historyItemErrorToggle}
                          onClick={() => toggleError(recordKey)}
                        >
                          {expanded
                            ? t("cronJobs.historyCollapse")
                            : t("cronJobs.historyExpand")}
                        </button>
                      )}
                    </div>
                  );
                })()}
            </div>
          ))
        )}
      </div>
    </Modal>
  );
}
