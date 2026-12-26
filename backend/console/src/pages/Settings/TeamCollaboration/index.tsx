import { Alert, Button, Input, Spin } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { PageHeader } from "@/components/PageHeader";
import { useTeamCollaboration } from "./useTeamCollaboration";
import styles from "./index.module.less";

function TeamCollaborationPage() {
  const { t } = useTranslation();
  const {
    loading,
    saving,
    providerId,
    setProviderId,
    model,
    setModel,
    dirty,
    fetchSettings,
    handleSave,
  } = useTeamCollaboration();

  if (loading) {
    return (
      <div className={styles.page}>
        <div className={styles.centerState}>
          <Spin />
        </div>
      </div>
    );
  }

  return (
    <div className={styles.teamCollaborationPage}>
      <PageHeader
        items={[
          { title: t("nav.settings") },
          { title: t("teamCollaboration.title") },
        ]}
      />
      <Alert
        type="info"
        showIcon
        message={t("teamCollaboration.infoTitle")}
        description={t("teamCollaboration.infoDesc")}
      />
      <div className={styles.content}>
        <div className={styles.card}>
          <div className={styles.field}>
            <label className={styles.label}>
              {t("teamCollaboration.providerId")}
            </label>
            <Input
              value={providerId}
              onChange={(e: { target: { value: string } }) =>
                setProviderId(e.target.value)
              }
              placeholder="zhipu"
            />
          </div>
          <div className={styles.field}>
            <label className={styles.label}>
              {t("teamCollaboration.model")}
            </label>
            <Input
              value={model}
              onChange={(e: { target: { value: string } }) =>
                setModel(e.target.value)
              }
              placeholder="glm-5"
            />
          </div>
          <p className={styles.hint}>{t("teamCollaboration.hint")}</p>
        </div>
      </div>

      <div className={styles.footerButtons}>
        <Button
          onClick={fetchSettings}
          disabled={saving}
          style={{ marginRight: 8 }}
        >
          {t("common.reset")}
        </Button>
        <Button
          type="primary"
          onClick={handleSave}
          loading={saving}
          disabled={!dirty}
        >
          {t("common.save")}
        </Button>
      </div>
    </div>
  );
}

export default TeamCollaborationPage;
