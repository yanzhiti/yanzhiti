import { useTranslation } from "react-i18next";
import { Alert, Button, Input, Spinner } from "@yanzhiti/design";
import { PlusOutlined } from "@ant-design/icons";

import type { DraftStep } from "@/api/modules/skillRecorder";

import { StepCard } from "./StepCard";
import styles from "./index.module.less";

export interface StepReviewProps {
  analyzing: boolean;
  progress: string;
  fallback: boolean;
  intent: string;
  onIntentChange: (intent: string) => void;
  steps: DraftStep[];
  onStepsChange: (steps: DraftStep[]) => void;
  onAddStep: () => void;
}

/**
 * Step 3: let the user fix what the analysis got wrong.
 *
 * Editing beats re-recording, so every step can be renamed, reordered,
 * disabled or deleted.
 */
export function StepReview({
  analyzing,
  progress,
  fallback,
  intent,
  onIntentChange,
  steps,
  onStepsChange,
  onAddStep,
}: StepReviewProps) {
  const { t } = useTranslation();

  const updateStep = (id: string, patch: Partial<DraftStep>): void => {
    onStepsChange(
      steps.map((step) => (step.id === id ? { ...step, ...patch } : step)),
    );
  };

  const moveStep = (index: number, direction: -1 | 1): void => {
    const target = index + direction;
    if (target < 0 || target >= steps.length) return;
    const next = [...steps];
    [next[index], next[target]] = [next[target], next[index]];
    onStepsChange(next.map((step, i) => ({ ...step, order: i })));
  };

  const deleteStep = (id: string): void => {
    onStepsChange(
      steps
        .filter((step) => step.id !== id)
        .map((step, i) => ({ ...step, order: i })),
    );
  };

  if (analyzing) {
    return (
      <div className={styles.analyzing}>
        <Spinner />
        <p className={styles.analyzingText}>
          {progress || t("skillRecorder.analyzing")}
        </p>
      </div>
    );
  }

  return (
    <div className={styles.stepBody}>
      {fallback ? (
        <Alert
          type="warning"
          showIcon
          message={t("skillRecorder.fallbackTitle")}
          description={t("skillRecorder.fallbackDesc")}
        />
      ) : null}

      <label className={styles.fieldLabel} htmlFor="recorder-intent">
        {t("skillRecorder.intentLabel")}
      </label>
      <Input
        id="recorder-intent"
        value={intent}
        maxLength={120}
        placeholder={t("skillRecorder.intentPlaceholder")}
        onChange={(event) => onIntentChange(event.target.value)}
      />

      <div className={styles.reviewHeader}>
        <span>{t("skillRecorder.stepsTitle")}</span>
        <span className={styles.reviewHint}>
          {t("skillRecorder.stepsHint")}
        </span>
      </div>

      {steps.length === 0 ? (
        <div className={styles.emptySteps}>
          <p className={styles.emptyStepsText}>
            {t("skillRecorder.noSteps")}
          </p>
          <Button
            type="dashed"
            icon={<PlusOutlined />}
            onClick={onAddStep}
          >
            {t("skillRecorder.addStep")}
          </Button>
        </div>
      ) : (
        <div className={styles.stepList}>
          {steps.map((step, index) => (
            <StepCard
              key={step.id}
              step={step}
              index={index}
              isFirst={index === 0}
              isLast={index === steps.length - 1}
              onChange={(patch) => updateStep(step.id, patch)}
              onMove={(direction) => moveStep(index, direction)}
              onDelete={() => deleteStep(step.id)}
              onParamsChange={(params) => updateStep(step.id, { params })}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export default StepReview;
