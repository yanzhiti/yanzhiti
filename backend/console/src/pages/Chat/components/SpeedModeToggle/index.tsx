import { useCallback, useState } from "react";
import { Tooltip, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { useSpeedMode } from "@/stores/speedModeStore";
import { speedModeApi } from "@/api/modules/speedMode";
import styles from "./index.module.less";

/**
 * SpeedModeToggle — compact switch placed near the chat input box.
 * Default ON; toggling trims/restores the system prompt for faster TTFT
 * on local / small models.
 */
export default function SpeedModeToggle() {
  const { t } = useTranslation();
  const { speedMode, initialized, setSpeedMode } = useSpeedMode();
  const [loading, setLoading] = useState(false);

  const handleChange = useCallback(
    async (checked: boolean) => {
      if (loading) return;
      setLoading(true);
      try {
        await speedModeApi.toggle(checked);
        setSpeedMode(checked);
      } catch (err) {
        console.error("Failed to toggle speed mode:", err);
        // revert UI on failure
        setSpeedMode(!checked);
      } finally {
        setLoading(false);
      }
    },
    [loading, speedMode, setSpeedMode],
  );

  if (!initialized) return null;

  return (
    <Tooltip
      title={t("speedMode.tooltipOn", "Speed Mode — trim prompt for faster first token on local models")}
      placement="top"
    >
      <span className={styles.wrap}>
        <Switch
          size="small"
          checked={speedMode}
          onChange={(checked) => void handleChange(checked)}
          loading={loading}
        />
        <span className={styles.label}>
          {t("speedMode.label", "Speed")}
        </span>
      </span>
    </Tooltip>
  );
}