import { Button, Input, Select } from "@/components/ui";
import { DownloadOutlined } from "@/components/ui/icons";
import { useTranslation } from "react-i18next";
import type { LocalDownloadSource } from "../../../../../../api/types";
import styles from "../../../index.module.less";

export interface CustomModelDownloadBlockProps {
  repoId: string;
  onRepoIdChange: (value: string) => void;
  source: LocalDownloadSource;
  onSourceChange: (value: LocalDownloadSource) => void;
  onDownload: () => void;
  disabled: boolean;
}

/**
 * Renders the "custom model" row at the bottom of the local model list.
 *
 * Lets the user paste a HuggingFace / ModelScope repo id and trigger a manual
 * download. Extracted from `LocalModelManageModal.tsx` (round 7 of P0#2) to
 * shrink the 1201-line god component.
 */
export function CustomModelDownloadBlock({
  repoId,
  onRepoIdChange,
  source,
  onSourceChange,
  onDownload,
  disabled,
}: CustomModelDownloadBlockProps) {
  const { t } = useTranslation();

  return (
    <div
      className={`${styles.modelListItem} ${styles.customModelListItem}`}
    >
      <div className={styles.customModelHeader}>
        <div className={styles.customModelListItemInfo}>
          <span className={styles.modelListItemName}>
            {t("models.localCustomModelTitle")}
          </span>
          <span className={styles.customModelHint}>
            {t("models.localCustomModelHint")}
          </span>
        </div>
        <Button
          type="primary"
          size="small"
          icon={<DownloadOutlined />}
          onClick={onDownload}
          disabled={disabled}
        >
          {t("common.download")}
        </Button>
      </div>
      <div className={styles.customModelInputRow}>
        <Input
          value={repoId}
          onChange={(e: any) => onRepoIdChange(e.target.value)}
          onPressEnter={onDownload}
          placeholder={t("models.localRepoIdPlaceholder")}
          className={styles.customModelRepoInput}
        />
        <Select
          value={source}
          onChange={(value: any) => onSourceChange(value as LocalDownloadSource)}
          className={styles.customModelSourceSelect}
          options={[
            {
              value: "huggingface",
              label: t("models.localSourceHuggingFace"),
            },
            {
              value: "modelscope",
              label: t("models.localSourceModelScope"),
            },
          ]}
        />
      </div>
    </div>
  );
}
