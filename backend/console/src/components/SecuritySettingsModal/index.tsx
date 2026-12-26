import { Modal } from "@/components/ui";
import { useTranslation } from "react-i18next";
import SecurityPage from "../../pages/Settings/Security";
import styles from "./index.module.less";

interface SecuritySettingsModalProps {
  open: boolean;
  onClose: () => void;
}

export default function SecuritySettingsModal({
  open,
  onClose,
}: SecuritySettingsModalProps) {
  const { t } = useTranslation();

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={t("security.security", "Security Settings")}
      footer={null}
      destroyOnHidden
      width="90vw"
      centered
      className={styles.securityModal}
      styles={{
        body: {
          height: "75vh",
          overflow: "auto",
          padding: "16px 24px",
        },
      }}
    >
      <SecurityPage />
    </Modal>
  );
}
