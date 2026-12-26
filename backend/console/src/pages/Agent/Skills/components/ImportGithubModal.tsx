import { useState } from "react";
import type React from "react";
import { useTranslation } from "react-i18next";
import {
  Button,
  Input,
  Modal,
  Spin,
  Switch,
  Tag,
  Typography,
} from "@/components/ui";
import { useAppMessage } from "@/hooks/useAppMessage";
import { parseErrorDetail } from "@/utils/error";
import api from "../../../../api";
import styles from "./ImportHubModal.module.less";

const { Paragraph, Text } = Typography;

interface ImportGithubModalProps {
  open: boolean;
  onCancel: () => void;
  onImported: () => void;
}

interface GithubImportResult {
  repo: string;
  ref: string;
  found: number;
  installed: string[];
  skipped: Array<{ name: string; reason: string; source: string }>;
  failed: Array<{ name: string; source: string; error: string }>;
}

export function ImportGithubModal({
  open,
  onCancel,
  onImported,
}: ImportGithubModalProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [repoUrl, setRepoUrl] = useState("");
  const [enable, setEnable] = useState(false);
  const [importing, setImporting] = useState(false);
  const [result, setResult] = useState<GithubImportResult | null>(null);

  const valid = /^https?:\/\/(www\.)?github\.com\/[\w.-]+\/[\w.-]+/.test(
    repoUrl.trim(),
  ) || /^github\.com\/[\w.-]+\/[\w.-]+/.test(repoUrl.trim());

  const handleClose = () => {
    if (importing) return;
    setRepoUrl("");
    setResult(null);
    onCancel();
  };

  const handleConfirm = async () => {
    if (!valid || importing) return;
    setImporting(true);
    setResult(null);
    try {
      const res = await api.importSkillsFromGithub({
        repo_url: repoUrl.trim(),
        enable,
      });
      setResult(res);
      if (res.installed.length > 0) {
        message.success(
          t("skills.githubImportDone", { count: res.installed.length }),
        );
        onImported();
      } else if (res.skipped.length > 0) {
        message.warning(t("skills.githubImportAllSkipped"));
      }
    } catch (error) {
      const detail = parseErrorDetail(error);
      const text =
        (typeof detail?.detail === "string" && detail.detail) ||
        (error instanceof Error && error.message) ||
        t("skills.githubImportFailed");
      message.error(String(text));
    } finally {
      setImporting(false);
    }
  };

  return (
    <Modal
      className={styles.importHubModal}
      title={t("skills.importGithub")}
      open={open}
      onCancel={handleClose}
      footer={
        result ? (
          <Button type="primary" onClick={handleClose}>
            {t("common.close")}
          </Button>
        ) : undefined
      }
      onOk={() => void handleConfirm()}
      okText={t("skills.importGithubGo")}
      okButtonProps={{ disabled: !valid, loading: importing }}
    >
      <Paragraph type="secondary">{t("skills.githubImportHint")}</Paragraph>
      <Input
        value={repoUrl}
        placeholder="github.com/SpaceZephyr/pm-skills"
        onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
          setRepoUrl(e.target.value)
        }
        onPressEnter={() => void handleConfirm()}
        disabled={importing || !!result}
      />
      <div style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 8 }}>
        <Switch checked={enable} onChange={setEnable} disabled={importing} />
        <Text>{t("skills.githubImportEnable")}</Text>
      </div>

      {importing && (
        <div style={{ marginTop: 16 }}>
          <Spin /> <Text>{t("skills.githubImportRunning")}</Text>
        </div>
      )}

      {result && (
        <div style={{ marginTop: 16 }}>
          <Paragraph>
            repo: <Tag>{`${result.repo}@${result.ref}`}</Tag>{" "}
            {t("skills.githubFound", { count: result.found })}
          </Paragraph>
          {result.installed.map((name) => (
            <Paragraph key={name}>
              <Tag color="green">installed</Tag> {name}
            </Paragraph>
          ))}
          {result.skipped.map((s) => (
            <Paragraph key={`skip-${s.name}`}>
              <Tag color="orange">skipped</Tag> {s.name} ({s.reason})
            </Paragraph>
          ))}
          {result.failed.map((f) => (
            <Paragraph key={`fail-${f.name}`}>
              <Tag color="red">failed</Tag> {f.name}: {f.error}
            </Paragraph>
          ))}
        </div>
      )}
    </Modal>
  );
}
