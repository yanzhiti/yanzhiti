import { Modal } from "@/components/ui";
import { useTranslation } from "react-i18next";
import ModelsPage from "../../pages/Settings/Models";
import styles from "./index.module.less";

interface ModelsModalProps {
  open: boolean;
  onClose: () => void;
}

export default function ModelsModal({ open, onClose }: ModelsModalProps) {
  const { t } = useTranslation();

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={t("nav.models")}
      footer={null}
      destroyOnHidden
      width="90vw"
      centered
      className={styles.modelsModal}
      styles={{
        body: {
          height: "75vh",
          overflow: "auto",
          padding: "16px 24px",
        },
      }}
    >
      <ModelsPage />
    </Modal>
  );
}
