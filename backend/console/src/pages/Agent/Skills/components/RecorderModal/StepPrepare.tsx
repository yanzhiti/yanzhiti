import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Input } from "@yanzhiti/design";
import { GlobalOutlined, HomeOutlined } from "@ant-design/icons";

import styles from "./index.module.less";

export interface StepPrepareProps {
  name: string;
  onNameChange: (name: string) => void;
  startUrl: string;
  onStartUrlChange: (url: string) => void;
  starting: boolean;
  onStartHere: () => void;
  onStartBrowser: () => void;
}

/**
 * Step 1: name the task and choose where to record.
 *
 * The start URL is only meaningful for the embedded browser, so it lives
 * inside the browser card instead of being a standalone field that could
 * confuse users recording inside the console.
 */
export function StepPrepare({
  name,
  onNameChange,
  startUrl,
  onStartUrlChange,
  starting,
  onStartHere,
  onStartBrowser,
}: StepPrepareProps) {
  const { t } = useTranslation();
  const [focusBrowser, setFocusBrowser] = useState(false);
  const disabled = !name.trim() || starting;

  const onNameKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter" && !disabled) {
      onStartHere();
    }
  };

  return (
    <div className={styles.stepBody}>
      <p className={styles.lead}>{t("skillRecorder.prepareLead")}</p>

      <label className={styles.fieldLabel} htmlFor="recorder-task-name">
        {t("skillRecorder.taskNameLabel")}
      </label>
      <Input
        id="recorder-task-name"
        size="large"
        value={name}
        maxLength={60}
        placeholder={t("skillRecorder.taskNamePlaceholder")}
        onPressEnter={onNameKeyDown}
        onChange={(event) => onNameChange(event.target.value)}
      />

      <div className={styles.choiceGrid}>
        <button
          type="button"
          className={styles.choiceCard}
          disabled={disabled}
          onClick={onStartHere}
        >
          <HomeOutlined className={styles.choiceIcon} />
          <span className={styles.choiceTitle}>
            {t("skillRecorder.recordHere")}
          </span>
          <span className={styles.choiceDesc}>
            {t("skillRecorder.recordHereDesc")}
          </span>
        </button>

        <button
          type="button"
          className={`${styles.choiceCard} ${focusBrowser ? styles.choiceCardActive : ""}`}
          disabled={disabled}
          onClick={() => {
            setFocusBrowser(true);
            onStartBrowser();
          }}
          onMouseEnter={() => setFocusBrowser(true)}
          onFocus={() => setFocusBrowser(true)}
        >
          <GlobalOutlined className={styles.choiceIcon} />
          <span className={styles.choiceTitle}>
            {t("skillRecorder.recordBrowser")}
          </span>
          <span className={styles.choiceDesc}>
            {t("skillRecorder.recordBrowserDesc")}
          </span>
          {focusBrowser ? (
            <div className={styles.choiceInnerField}>
              <Input
                id="recorder-start-url"
                size="small"
                value={startUrl}
                placeholder={t("skillRecorder.startUrlPlaceholderInside")}
                onClick={(event) => event.stopPropagation()}
                onChange={(event) => onStartUrlChange(event.target.value)}
              />
              <span className={styles.choiceInnerHint}>
                {t("skillRecorder.startUrlInside")}
              </span>
            </div>
          ) : null}
        </button>
      </div>

      <div className={styles.privacyHint}>{t("skillRecorder.privacyHint")}</div>

      {starting ? (
        <Button type="primary" loading block>
          {t("skillRecorder.starting")}
        </Button>
      ) : (
        <span className={styles.enterHint}>{t("skillRecorder.enterToStart")}</span>
      )}
    </div>
  );
}

export default StepPrepare;
