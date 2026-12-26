import { useCallback, useState } from "react";
import { Modal, Tooltip, message } from "@/components/ui";
import { Code, FlaskConical, MessageSquare } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useCodingMode } from "../../stores/codingModeStore";
import { codingModeApi } from "../../api/modules/codingMode";
import { useNavigate } from "react-router-dom";
import ProjectSelectModal from "../ProjectSelectModal";
import styles from "./index.module.less";

const CONFIRMED_KEY = "yanzhiti-coding-mode-confirmed";

export default function CodingModeToggle() {
  const { t } = useTranslation();
  const { codingMode, initialized, setCodingMode } = useCodingMode();
  const navigate = useNavigate();
  const [loading, setLoading] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [showProjectSelect, setShowProjectSelect] = useState(false);

  const activate = useCallback(async () => {
    if (loading) return;
    setLoading(true);
    try {
      await codingModeApi.toggle(true);
      setCodingMode(true);
      navigate("/coding");
    } catch (err) {
      message.error(
        t("codingMode.activateFailed", "Failed to activate coding mode"),
      );
      console.error("Failed to activate coding mode:", err);
    } finally {
      setLoading(false);
    }
  }, [loading, setCodingMode, navigate, t]);

  const deactivate = useCallback(async () => {
    if (loading) return;
    setLoading(true);
    try {
      await codingModeApi.toggle(false);
      setCodingMode(false);
      navigate("/chat");
    } catch (err) {
      message.error(
        t("codingMode.deactivateFailed", "Failed to exit coding mode"),
      );
      console.error("Failed to deactivate coding mode:", err);
    } finally {
      setLoading(false);
    }
  }, [loading, setCodingMode, navigate, t]);

  const toggle = useCallback(async () => {
    if (codingMode) {
      await deactivate();
      return;
    }
    // 直接进入编码模式，不再弹窗确认
    await activate();
  }, [codingMode, activate, deactivate]);

  const handleConfirm = useCallback(() => {
    localStorage.setItem(CONFIRMED_KEY, "1");
    setShowConfirm(false);
    // After confirming experimental warning, show project selection
    setShowProjectSelect(true);
  }, []);

  const handleProjectConfirm = useCallback(async () => {
    setShowProjectSelect(false);
    await activate();
  }, [activate]);

  return (
    <>
      <Tooltip
        title={
          codingMode
            ? t("codingMode.exitTooltip")
            : t("codingMode.enterTooltip")
        }
        placement="bottom"
      >
        <button
          type="button"
          className={`${styles.toggle} ${codingMode ? styles.active : ""}`}
          onClick={() => void toggle()}
          disabled={loading || !initialized}
          aria-label={
            codingMode
              ? t("codingMode.exitTooltip")
              : t("codingMode.enterTooltip")
          }
        >
          <span className={styles.icon}>
            {codingMode ? <MessageSquare size={14} /> : <Code size={14} />}
          </span>
          <span className={styles.label}>
            {codingMode ? t("codingMode.btnChat") : t("codingMode.btnCode")}
          </span>
        </button>
      </Tooltip>

      {/* Step 1: Experimental warning */}
      <Modal
        open={showConfirm}
        title={
          <span className={styles.modalTitle}>
            <FlaskConical size={16} className={styles.flaskIcon} />
            {t("codingMode.experimental")}
          </span>
        }
        okText={t("codingMode.confirmBtn")}
        cancelText={t("common.cancel")}
        onOk={handleConfirm}
        onCancel={() => setShowConfirm(false)}
        confirmLoading={loading}
        width={440}
      >
        <div className={styles.modalBody}>
          <p className={styles.modalDesc}>{t("codingMode.experimentalDesc")}</p>
          <p className={styles.modalNote}>{t("codingMode.experimentalNote")}</p>
        </div>
      </Modal>

      {/* Step 2: Project selection */}
      <ProjectSelectModal
        open={showProjectSelect}
        onClose={() => {
          // User dismissed → cancel, do not activate
          setShowProjectSelect(false);
        }}
        onConfirm={() => void handleProjectConfirm()}
      />
    </>
  );
}
