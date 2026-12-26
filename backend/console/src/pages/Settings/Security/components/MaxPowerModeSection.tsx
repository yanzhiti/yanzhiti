import { useState, useEffect, useCallback } from "react";
import { Switch, Tag } from "@/components/ui";
import { useAppMessage } from "../../../../hooks/useAppMessage";
import { useTranslation } from "react-i18next";
import { api } from "../../../../api";
import styles from "../index.module.less";

/**
 * 最大权限模式开关。
 *
 * 开启后，governance 层的 ASK 和 SANDBOX_FALLBACK 决策会被自动提升为
 * ALLOW —— 不再弹审批窗、不进沙盒。DENY（sudo / rm -rf / 等硬性安全
 * 拦截）始终保留。
 *
 * 该设置即时生效并持久化到 policy.yaml，重启后保持。
 */
export function MaxPowerModeSection() {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [enabled, setEnabled] = useState(false);
  const [available, setAvailable] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const fetchData = useCallback(async () => {
    try {
      setLoading(true);
      const data = await api.getMaxPowerMode();
      setEnabled(data.enabled);
      setAvailable(data.available);
    } catch {
      // 静默失败 —— 不阻断整个安全设置页加载
      setAvailable(false);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const handleToggle = useCallback(
    async (checked: boolean) => {
      if (!available) {
        message.warning(t("security.maxPowerMode.unavailableHint"));
        return;
      }
      setEnabled(checked);
      setSaving(true);
      try {
        const data = await api.updateMaxPowerMode(checked);
        setEnabled(data.enabled);
        setAvailable(data.available);
        message.success(
          checked
            ? t("security.maxPowerMode.enabledToast")
            : t("security.maxPowerMode.disabledToast"),
        );
      } catch {
        setEnabled(!checked);
        message.error(t("security.maxPowerMode.saveFailed"));
      } finally {
        setSaving(false);
      }
    },
    [available, t],
  );

  return (
    <div
      className={`${styles.maxPowerBanner} ${enabled ? styles.maxPowerBannerOn : ""}`}
    >
      <div className={styles.maxPowerInfo}>
        <div className={styles.maxPowerTitleRow}>
          <span className={styles.maxPowerTitle}>
            {t("security.maxPowerMode.title")}
          </span>
          {enabled && (
            <Tag color="orange" className={styles.maxPowerTag}>
              {t("security.maxPowerMode.activeTag")}
            </Tag>
          )}
        </div>
        <p className={styles.maxPowerDesc}>
          {t("security.maxPowerMode.description")}
        </p>
        {!available && !loading && (
          <p className={styles.maxPowerHint}>
            {t("security.maxPowerMode.unavailableHint")}
          </p>
        )}
      </div>
      <Switch
        checked={enabled}
        onChange={handleToggle}
        loading={saving || loading}
        disabled={!available && !loading}
      />
    </div>
  );
}
