import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Steps, message as staticMessage } from "@yanzhiti/design";
import { Modal } from "@/components/ui";
import { ExclamationCircleFilled } from "@ant-design/icons";

import skillRecorderApi, {
  type DraftStep,
} from "@/api/modules/skillRecorder";
import {
  startConsoleRecorder,
  type RecorderHandle,
} from "@/utils/recorder";

import { StepPrepare } from "./StepPrepare";
import { StepRecording } from "./StepRecording";
import { StepReview } from "./StepReview";
import styles from "./index.module.less";

/** Poll interval for pulling events out of the embedded browser. */
const BROWSER_SYNC_MS = 1500;

export interface RecorderModalProps {
  open: boolean;
  onClose: () => void;
  /** Called with the generated SKILL.md so the drawer can take over. */
  onGenerated: (skillName: string, markdown: string) => void;
}

type Phase = "prepare" | "recording" | "review";

/**
 * The record-a-skill wizard.
 *
 * Prepare → record → review → hand the SKILL.md to the existing drawer.
 */
export function RecorderModal({
  open,
  onClose,
  onGenerated,
}: RecorderModalProps) {
  const { t } = useTranslation();

  const [phase, setPhase] = useState<Phase>("prepare");
  const [name, setName] = useState("");
  const [startUrl, setStartUrl] = useState("");
  const [sessionId, setSessionId] = useState("");
  const [usingBrowser, setUsingBrowser] = useState(false);
  const [starting, setStarting] = useState(false);
  const [stopping, setStopping] = useState(false);

  const [eventCount, setEventCount] = useState(0);
  const [maskedCount, setMaskedCount] = useState(0);
  const [lastAction, setLastAction] = useState("");
  const [browserRunning, setBrowserRunning] = useState(true);
  const [showCloseConfirm, setShowCloseConfirm] = useState(false);

  const [analyzing, setAnalyzing] = useState(false);
  const [progress, setProgress] = useState("");
  const [fallback, setFallback] = useState(false);
  const [intent, setIntent] = useState("");
  const [steps, setSteps] = useState<DraftStep[]>([]);
  const [saving, setSaving] = useState(false);

  const recorderRef = useRef<RecorderHandle | null>(null);
  const syncTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const sessionIdRef = useRef("");

  const clearSyncTimer = useCallback(() => {
    if (syncTimerRef.current !== null) {
      clearInterval(syncTimerRef.current);
      syncTimerRef.current = null;
    }
  }, []);

  const teardown = useCallback(async () => {
    clearSyncTimer();
    abortRef.current?.abort();
    abortRef.current = null;
    const recorder = recorderRef.current;
    recorderRef.current = null;
    if (recorder) {
      await recorder.stop();
    }
    // Stop the backend recording session too, which tears down the embedded
    // browser process. Without this the browser leaks when the modal closes.
    const id = sessionIdRef.current;
    if (id) {
      try {
        await skillRecorderApi.stopSession(id);
      } catch {
        // best effort
      }
    }
  }, [clearSyncTimer]);

  const reset = useCallback(() => {
    setPhase("prepare");
    setName("");
    setStartUrl("");
    setSessionId("");
    setUsingBrowser(false);
    setStarting(false);
    setStopping(false);
    setEventCount(0);
    setMaskedCount(0);
    setAnalyzing(false);
    setProgress("");
    setFallback(false);
    setIntent("");
    setSteps([]);
    setSaving(false);
  }, []);

  useEffect(() => {
    if (!open) {
      void teardown();
      reset();
    }
  }, [open, reset, teardown]);

  useEffect(() => () => void teardown(), [teardown]);

  const attachConsoleRecorder = useCallback((id: string) => {
    recorderRef.current = startConsoleRecorder({
      onFlush: async (events) => {
        const result = await skillRecorderApi.pushEvents(id, events);
        setEventCount(result.event_count);
        setMaskedCount(result.masked_field_count);
        if (result.last_action) {
          setLastAction(result.last_action);
        }
      },
      onEvent: (total) => {
        setEventCount((current) => Math.max(current, total));
      },
    });
  }, []);

  const beginSession = useCallback(async (): Promise<string | null> => {
    try {
      const { session } = await skillRecorderApi.createSession(name.trim());
      setSessionId(session.id);
      sessionIdRef.current = session.id;
      setLastAction("");
      setBrowserRunning(true);
      return session.id;
    } catch (error) {
      staticMessage.error(
        error instanceof Error ? error.message : String(error),
      );
      return null;
    }
  }, [name]);

  const handleStartHere = useCallback(async () => {
    setStarting(true);
    const id = await beginSession();
    if (!id) {
      setStarting(false);
      return;
    }
    attachConsoleRecorder(id);
    setUsingBrowser(false);
    setPhase("recording");
    setStarting(false);
  }, [attachConsoleRecorder, beginSession]);

  const handleStartBrowser = useCallback(async () => {
    setStarting(true);
    const id = await beginSession();
    if (!id) {
      setStarting(false);
      return;
    }
    try {
      const url = startUrl.trim();
      const normalised = /^https?:\/\//i.test(url) ? url : `https://${url}`;
      await skillRecorderApi.openBrowser(id, normalised);
    } catch (error) {
      staticMessage.error(
        error instanceof Error ? error.message : String(error),
      );
      // Clean up the backend session so a failed launch does not leak.
      try {
        await skillRecorderApi.stopSession(id);
      } catch {
        // best effort
      }
      setStarting(false);
      return;
    }
    setUsingBrowser(true);
    setPhase("recording");
    setStarting(false);

    syncTimerRef.current = setInterval(() => {
      void skillRecorderApi
        .syncBrowser(id)
        .then((result) => {
          setEventCount(result.event_count);
          setMaskedCount(result.masked_field_count);
          if (result.last_action) {
            setLastAction(result.last_action);
          }
          if (typeof result.running === "boolean") {
            setBrowserRunning(result.running);
          }
        })
        .catch(() => {
          // A dropped poll is harmless; the next tick retries.
        });
    }, BROWSER_SYNC_MS);
  }, [beginSession, startUrl]);

  const handleAddNote = useCallback(
    async (note: string) => {
      if (!sessionId) return;
      try {
        const result = await skillRecorderApi.addNote(sessionId, note);
        setEventCount(result.event_count);
      } catch (error) {
        staticMessage.error(
          error instanceof Error ? error.message : String(error),
        );
      }
    },
    [sessionId],
  );

  const runAnalysis = useCallback(
    async (id: string) => {
      setAnalyzing(true);
      setProgress(t("skillRecorder.analyzing"));
      const controller = new AbortController();
      abortRef.current = controller;

      try {
        await skillRecorderApi.streamAnalyze(
          id,
          (frame) => {
            if (frame.message) setProgress(frame.message);
            if (frame.stage === "done") {
              setSteps(frame.steps ?? []);
              setIntent(frame.intent ?? "");
              setFallback(Boolean(frame.fallback));
            }
          },
          controller.signal,
        );
      } catch (error) {
        // Soft landing: fetch whatever the backend already persisted.
        try {
          const { session } = await skillRecorderApi.getSession(id);
          setSteps(session.draft_steps);
          setIntent(session.intent);
          setFallback(true);
        } catch {
          staticMessage.error(
            error instanceof Error ? error.message : String(error),
          );
        }
      } finally {
        setAnalyzing(false);
        abortRef.current = null;
      }
    },
    [t],
  );

  const handleStop = useCallback(async () => {
    if (!sessionId) return;
    setStopping(true);
    // Flush the latest browser actions before tearing the session down, so the
    // last few seconds of work are not lost between poll ticks.
    if (usingBrowser) {
      try {
        const result = await skillRecorderApi.syncBrowser(sessionId);
        setEventCount(result.event_count);
        setMaskedCount(result.masked_field_count);
        if (result.last_action) setLastAction(result.last_action);
      } catch {
        // best effort
      }
    }
    await teardown();
    try {
      const result = await skillRecorderApi.stopSession(sessionId);
      setEventCount(result.session.event_count);
      setMaskedCount(result.session.masked_field_count);
    } catch {
      // Analysis can still run on whatever was stored.
    }
    setPhase("review");
    setStopping(false);
    void runAnalysis(sessionId);
  }, [runAnalysis, sessionId, teardown, usingBrowser]);

  const handleAddStep = useCallback(() => {
    setSteps((current) => [
      ...current,
      {
        id: `manual-${Date.now()}-${current.length}`,
        order: current.length,
        title: t("skillRecorder.newStepTitle"),
        detail: "",
        kind: "manual",
        tool: "",
        tool_args: {},
        params: [],
        source_event_ids: [],
        screenshot_path: "",
        enabled: true,
      },
    ]);
  }, [t]);

  const handleSave = useCallback(async () => {
    if (!sessionId) return;
    setSaving(true);
    // Collect every parameter the user highlighted across all steps so the
    // rendered SKILL.md documents them as reusable inputs.
    const seen: Record<string, { name: string; desc?: string; example?: string }> =
      {};
    for (const step of steps) {
      for (const param of step.params ?? []) {
        if (param.name && !seen[param.name]) {
          seen[param.name] = {
            name: param.name,
            example: param.value || undefined,
          };
        }
      }
    }
    const params = Object.values(seen);
    try {
      const result = await skillRecorderApi.buildSkill(sessionId, {
        name: name.trim(),
        intent: intent.trim(),
        steps: steps.map((step, index) => ({ ...step, order: index })),
        params,
      });
      staticMessage.success(
        t("skillRecorder.saveSuccess", { name: result.skill_name }),
      );
      onGenerated(result.skill_name, result.markdown);
      onClose();
    } catch (error) {
      staticMessage.error(
        error instanceof Error ? error.message : String(error),
      );
    } finally {
      setSaving(false);
    }
  }, [intent, name, onClose, onGenerated, sessionId, steps]);

  const currentStepIndex =
    phase === "prepare" ? 0 : phase === "recording" ? 1 : 2;

  const handleRequestClose = useCallback(() => {
    if (phase === "recording") {
      setShowCloseConfirm(true);
      return;
    }
    onClose();
  }, [onClose, phase]);

  const confirmClose = useCallback(async () => {
    setShowCloseConfirm(false);
    await teardown();
    onClose();
  }, [onClose, teardown]);

  const handleReopenBrowser = useCallback(async () => {
    if (!sessionId) return;
    try {
      await skillRecorderApi.openBrowser(sessionId, "");
      setBrowserRunning(true);
    } catch (error) {
      staticMessage.error(
        error instanceof Error ? error.message : String(error),
      );
    }
  }, [sessionId]);

  const footer =
    phase === "review" ? (
      <div className={styles.footer}>
        <Button onClick={handleRequestClose}>{t("common.cancel")}</Button>
        <Button
          type="primary"
          loading={saving}
          disabled={analyzing || steps.length === 0}
          onClick={handleSave}
        >
          {t("skillRecorder.saveAsSkill")}
        </Button>
      </div>
    ) : null;

  return (
    <Modal
      open={open}
      title={t("skillRecorder.title")}
      width={720}
      onCancel={handleRequestClose}
      maskClosable={false}
      destroyOnHidden
      footer={footer}
    >
      <Steps
        size="small"
        current={currentStepIndex}
        className={styles.steps}
        items={[
          { title: t("skillRecorder.stepPrepare") },
          { title: t("skillRecorder.stepRecording") },
          { title: t("skillRecorder.stepReview") },
        ]}
      />

      {phase === "prepare" ? (
        <StepPrepare
          name={name}
          onNameChange={setName}
          startUrl={startUrl}
          onStartUrlChange={setStartUrl}
          starting={starting}
          onStartHere={handleStartHere}
          onStartBrowser={handleStartBrowser}
        />
      ) : null}

      {phase === "recording" ? (
        <StepRecording
          taskName={name}
          eventCount={eventCount}
          maskedCount={maskedCount}
          usingBrowser={usingBrowser}
          browserRunning={browserRunning}
          lastAction={lastAction}
          stopping={stopping}
          onAddNote={handleAddNote}
          onStop={handleStop}
          onReopenBrowser={handleReopenBrowser}
        />
      ) : null}

      {phase === "review" ? (
        <StepReview
          analyzing={analyzing}
          progress={progress}
          fallback={fallback}
          intent={intent}
          onIntentChange={setIntent}
          steps={steps}
          onStepsChange={setSteps}
          onAddStep={handleAddStep}
        />
      ) : null}

      <Modal
        open={showCloseConfirm}
        title={t("skillRecorder.closeConfirmTitle")}
        width={420}
        onCancel={() => setShowCloseConfirm(false)}
        footer={[
          <Button key="keep" onClick={() => setShowCloseConfirm(false)}>
            {t("skillRecorder.keepRecording")}
          </Button>,
          <Button
            key="discard"
            danger
            type="primary"
            onClick={confirmClose}
          >
            {t("skillRecorder.discardRecording")}
          </Button>,
        ]}
      >
        <p className={styles.confirmText}>
          <ExclamationCircleFilled className={styles.confirmIcon} />
          {t("skillRecorder.closeConfirm")}
        </p>
      </Modal>
    </Modal>
  );
}

export default RecorderModal;
