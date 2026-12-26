import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Input } from "@yanzhiti/design";
import {
  MessageOutlined,
  ReloadOutlined,
  StopOutlined,
} from "@ant-design/icons";

import styles from "./index.module.less";

export interface StepRecordingProps {
  taskName: string;
  eventCount: number;
  maskedCount: number;
  usingBrowser: boolean;
  browserRunning: boolean;
  lastAction: string;
  stopping: boolean;
  onAddNote: (note: string) => Promise<void> | void;
  onStop: () => void;
  onReopenBrowser: () => void;
}

function formatDuration(seconds: number): string {
  const mm = Math.floor(seconds / 60)
    .toString()
    .padStart(2, "0");
  const ss = Math.floor(seconds % 60)
    .toString()
    .padStart(2, "0");
  return `${mm}:${ss}`;
}

/**
 * Step 2: the live recording panel.
 *
 * Recording must always be visible; we never collect silently.
 */
export function StepRecording({
  taskName,
  eventCount,
  maskedCount,
  usingBrowser,
  browserRunning,
  lastAction,
  stopping,
  onAddNote,
  onStop,
  onReopenBrowser,
}: StepRecordingProps) {
  const { t } = useTranslation();
  const [elapsed, setElapsed] = useState(0);
  const [noteOpen, setNoteOpen] = useState(false);
  const [note, setNote] = useState("");

  useEffect(() => {
    const timer = setInterval(() => setElapsed((v) => v + 1), 1000);
    return () => clearInterval(timer);
  }, []);

  const submitNote = async (): Promise<void> => {
    const text = note.trim();
    if (!text) return;
    await onAddNote(text);
    setNote("");
    setNoteOpen(false);
  };

  return (
    <div className={styles.stepBody} data-recorder-ui>
      <div className={styles.recordingBar}>
        <span className={styles.recordingDot} />
        <span className={styles.recordingTime}>{formatDuration(elapsed)}</span>
        <span className={styles.recordingCount}>
          {t("skillRecorder.stepsRecorded", { count: eventCount })}
        </span>
      </div>

      <p className={styles.recordingTask}>{taskName}</p>

      {lastAction ? (
        <div className={styles.lastAction}>
          <span className={styles.lastActionLabel}>
            {t("skillRecorder.lastAction")}
          </span>
          <span className={styles.lastActionText}>{lastAction}</span>
        </div>
      ) : (
        <p className={styles.lead}>
          {usingBrowser
            ? t("skillRecorder.recordingBrowserLead")
            : t("skillRecorder.recordingHereLead")}
        </p>
      )}

      {usingBrowser && !browserRunning ? (
        <div className={styles.reopenHint}>
          <span>{t("skillRecorder.browserClosedHint")}</span>
          <Button size="small" icon={<ReloadOutlined />} onClick={onReopenBrowser}>
            {t("skillRecorder.reopenBrowser")}
          </Button>
        </div>
      ) : null}

      {noteOpen ? (
        <div className={styles.noteBox}>
          <Input.TextArea
            autoFocus
            rows={2}
            value={note}
            maxLength={200}
            placeholder={t("skillRecorder.notePlaceholder")}
            onChange={(event) => setNote(event.target.value)}
          />
          <div className={styles.noteActions}>
            <Button size="small" onClick={() => setNoteOpen(false)}>
              {t("common.cancel")}
            </Button>
            <Button size="small" type="primary" onClick={submitNote}>
              {t("skillRecorder.addNote")}
            </Button>
          </div>
        </div>
      ) : (
        <Button
          block
          icon={<MessageOutlined />}
          onClick={() => setNoteOpen(true)}
        >
          {t("skillRecorder.noteButton")}
        </Button>
      )}

      <Button
        block
        danger
        type="primary"
        size="large"
        loading={stopping}
        icon={<StopOutlined />}
        onClick={onStop}
        className={styles.stopButton}
      >
        {t("skillRecorder.stopButton")}
      </Button>

      <div className={styles.privacyHint}>
        {maskedCount > 0
          ? t("skillRecorder.maskedCount", { count: maskedCount })
          : t("skillRecorder.maskedNone")}
      </div>
    </div>
  );
}

export default StepRecording;
