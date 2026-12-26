import { useEffect, useState } from "react";
import { Card, Switch, Select, Alert } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { agentApi } from "@/api/modules/agent";
import {
  isAutoReadEnabled,
  setAutoReadEnabled,
  getPreferredVoice,
  setPreferredVoice,
} from "@/components/chatRuntime/ttsSettings";
import styles from "../index.module.less";

const VOICE_OPTIONS = [
  { value: "longxiaochun", label: "龙小淳（女·温暖）" },
  { value: "longwan", label: "龙婉（女·亲和）" },
  { value: "longshu", label: "龙书（男·标准）" },
  { value: "longhua", label: "龙华（男·新闻）" },
  { value: "longcheng", label: "龙橙（男·活力）" },
];

/** Speech-output settings: auto-read toggle + preferred voice. */
export function TtsCard() {
  const { t } = useTranslation();
  const [autoRead, setAutoRead] = useState(isAutoReadEnabled());
  const [voice, setVoice] = useState(getPreferredVoice());
  const [configured, setConfigured] = useState<boolean | null>(null);

  useEffect(() => {
    agentApi
      .getTtsStatus()
      .then((s) => setConfigured(s.configured))
      .catch(() => setConfigured(false));
  }, []);

  return (
    <Card className={styles.card}>
      <h3 className={styles.cardTitle}>{t("chat.tts.title")}</h3>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 16,
          marginBottom: 12,
        }}
      >
        <span className={styles.optionLabel}>
          {t("chat.tts.autoRead")}
        </span>
        <Switch
          checked={autoRead}
          onChange={(v: boolean) => {
            setAutoRead(v);
            setAutoReadEnabled(v);
          }}
        />
      </div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 16,
        }}
      >
        <span className={styles.optionLabel}>
          {t("voiceTranscription.ttsVoiceLabel")}
        </span>
        <Select
          style={{ width: 200 }}
          value={voice || "longxiaochun"}
          options={VOICE_OPTIONS}
          onChange={(v: string) => {
            setVoice(v);
            setPreferredVoice(v);
          }}
        />
      </div>
      {configured === false && (
        <div style={{ marginTop: 12 }}>
          <Alert
            type="warning"
            showIcon
            message={t("voiceTranscription.ttsStatusMissing")}
          />
        </div>
      )}
    </Card>
  );
}
