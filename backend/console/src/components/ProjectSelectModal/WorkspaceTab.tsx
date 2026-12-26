import { Button, Alert } from "@/components/ui";
import { useTranslation } from "react-i18next";
import styles from "./index.module.less";

function WorkspaceTab({
  workspaceDir,
  onSelect,
}: {
  workspaceDir: string | null;
  onSelect: (path: null) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.tabContent}>
      <Alert
        type="info"
        showIcon
        message={t("codingMode.workspaceDesc")}
        className={styles.workspaceAlert}
      />
      {workspaceDir && (
        <div className={styles.currentInfo}>
          <span className={styles.currentLabel}>
            {t("codingMode.workingDir")}:
          </span>
          <code className={styles.currentPath}>{workspaceDir}</code>
        </div>
      )}
      <Button
        type="primary"
        onClick={() => onSelect(null)}
        className={styles.actionBtn}
      >
        {t("codingMode.confirmBtn")}
      </Button>
    </div>
  );
}

export default WorkspaceTab;
