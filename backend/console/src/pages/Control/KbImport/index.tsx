import { useCallback, useEffect, useMemo, useState, type ChangeEvent } from "react";
import { Button, Empty, Input, Spin, Tag, Upload } from "@/components/ui";
import { Inbox } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useAppMessage } from "../../../hooks/useAppMessage";
import { kbImportApi } from "../../../api/modules/kbImport";
import type {
  KbCandidate,
  KbCommitResult,
} from "../../../api/modules/kbImport";
import { PageHeader } from "@/components/PageHeader";
import { PageContainer } from "@/components/PageContainer";
import styles from "./index.module.less";

type Decision = "approve" | "discard";

function ConfidenceTag({ value }: { value: string }) {
  const color =
    value === "高" ? "green" : value === "需复核" ? "orange" : "blue";
  return <Tag color={color}>{value}</Tag>;
}

export default function KbImportPage() {
  const { t } = useTranslation();
  const { message } = useAppMessage();

  const [parsing, setParsing] = useState(false);
  const [fileName, setFileName] = useState("");
  const [fileType, setFileType] = useState("");
  const [totalSegments, setTotalSegments] = useState(0);
  const [candidates, setCandidates] = useState<KbCandidate[]>([]);
  const [idx, setIdx] = useState(0);
  const [decisions, setDecisions] = useState<Record<number, Decision>>({});
  const [editing, setEditing] = useState(false);
  const [draftQ, setDraftQ] = useState("");
  const [draftA, setDraftA] = useState("");
  const [packName, setPackName] = useState("default");
  const [committing, setCommitting] = useState(false);
  const [result, setResult] = useState<KbCommitResult | null>(null);

  const current: KbCandidate | undefined = candidates[idx];
  const approved = useMemo(
    () =>
      candidates.filter(
        (_, i) => decisions[i] === "approve",
      ),
    [candidates, decisions],
  );
  const finished = candidates.length > 0 && idx >= candidates.length;

  const startEdit = useCallback(
    (c: KbCandidate) => {
      setDraftQ(c.question);
      setDraftA(c.answer);
      setEditing(true);
    },
    [],
  );

  const goNext = useCallback(() => {
    setEditing(false);
    setIdx((i) => i + 1);
  }, []);

  const decide = useCallback(
    (d: Decision) => {
      if (!current) return;
      if (d === "approve" && editing) {
        setCandidates((cs) =>
          cs.map((c, i) =>
            i === idx
              ? { ...c, question: draftQ.trim(), answer: draftA.trim() }
              : c,
          ),
        );
      }
      setDecisions((prev) => ({ ...prev, [idx]: d }));
      goNext();
    },
    [current, editing, draftQ, draftA, idx, goNext],
  );

  useEffect(() => {
    if (finished || !current) return;
    const handler = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (target && ["INPUT", "TEXTAREA"].includes(target.tagName)) return;
      const key = e.key.toLowerCase();
      if (key === "a") decide("approve");
      else if (key === "d") decide("discard");
      else if (key === "e" && !editing) startEdit(current);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [finished, current, editing, decide, startEdit]);

  const handleFile = useCallback(
    async (file: File) => {
      setParsing(true);
      try {
        const data = await kbImportApi.parseFile(file);
        setFileName(file.name);
        setFileType(data.file_type);
        setTotalSegments(data.total_segments);
        setCandidates(data.candidates ?? []);
        setIdx(0);
        setDecisions({});
        setResult(null);
        if (!data.candidates?.length) {
          message.warning(t("kbImport.noCandidates"));
        }
      } catch (err) {
        console.error("kb import parse failed:", err);
        message.error(t("kbImport.parseFailed"));
      } finally {
        setParsing(false);
      }
      return false;
    },
    [message, t],
  );

  const handleCommit = useCallback(async () => {
    if (!approved.length) return;
    setCommitting(true);
    try {
      const res = await kbImportApi.commit(packName.trim() || "default", approved);
      setResult(res);
      message.success(t("kbImport.commitDone", { count: res.committed }));
    } catch (err) {
      console.error("kb commit failed:", err);
      message.error(t("kbImport.commitFailed"));
    } finally {
      setCommitting(false);
    }
  }, [approved, packName, message, t]);

  const reset = useCallback(() => {
    setCandidates([]);
    setDecisions({});
    setIdx(0);
    setEditing(false);
    setResult(null);
    setFileName("");
  }, []);

  const pageHeader = (
    <PageHeader parent={t("nav.control")} current={t("nav.kbImport")} />
  );

  return (
    <PageContainer header={pageHeader}>
      <div className={styles.page}>
        {parsing ? (
          <Spin tip={t("kbImport.parsing")} />
        ) : candidates.length === 0 ? (
          <div className={styles.uploadZone}>
            <Upload.Dragger
              accept=".csv,.txt,.md,.markdown"
              multiple={false}
              showUploadList={false}
              beforeUpload={(file: File) => {
                handleFile(file);
                return false;
              }}
            >
              <div className={styles.dragInner}>
                <Inbox size={36} />
                <div className={styles.dragTitle}>{t("kbImport.dropTitle")}</div>
                <div className={styles.dragHint}>{t("kbImport.dropHint")}</div>
              </div>
            </Upload.Dragger>
          </div>
        ) : !finished ? (
          <div className={styles.reviewWrap}>
            <div className={styles.progressRow}>
              <span className={styles.fileName}>
                {fileName} · {t(`kbImport.type_${fileType}`, fileType)} ·{" "}
                {totalSegments} {t("kbImport.segments")}
              </span>
              <span className={styles.counter}>
                {idx + 1} / {candidates.length} ·{" "}
                <span className={styles.approvedCount}>
                  {t("kbImport.approvedN", { n: approved.length })}
                </span>
              </span>
            </div>

            {current && (
              <div className={styles.card}>
                <div className={styles.cardLeft}>
                  <div className={styles.metaTitle}>{t("kbImport.sourceContext")}</div>
                  <div className={styles.sourceLine}>{current.source}</div>
                  <div className={styles.metaRow}>
                    <ConfidenceTag value={current.confidence} />
                    {current.pii_hits > 0 && (
                      <Tag color="red">{t("kbImport.piiMasked", { n: current.pii_hits })}</Tag>
                    )}
                  </div>
                  {current.boundary && (
                    <div className={styles.boundaryBox}>{current.boundary}</div>
                  )}
                </div>
                <div className={styles.cardRight}>
                  <label className={styles.fieldLabel}>Q</label>
                  {editing ? (
                    <Input.TextArea
                      value={draftQ}
                      onChange={(e: ChangeEvent<HTMLTextAreaElement>) => setDraftQ(e.target.value)}
                      autoSize={{ minRows: 2, maxRows: 5 }}
                    />
                  ) : (
                    <div className={styles.qText}>{current.question}</div>
                  )}
                  <label className={styles.fieldLabel}>
                    {t("kbImport.standardAnswer")}
                  </label>
                  {editing ? (
                    <Input.TextArea
                      value={draftA}
                      onChange={(e: ChangeEvent<HTMLTextAreaElement>) => setDraftA(e.target.value)}
                      autoSize={{ minRows: 3, maxRows: 8 }}
                    />
                  ) : (
                    <div className={styles.aText}>{current.answer}</div>
                  )}
                </div>
              </div>
            )}

            <div className={styles.actions}>
              <Button onClick={() => decide("discard")} danger>
                {t("kbImport.discard")} (D)
              </Button>
              {editing ? (
                <Button onClick={() => setEditing(false)}>
                  {t("kbImport.doneEdit")}
                </Button>
              ) : (
                <Button onClick={() => current && startEdit(current)}>
                  {t("kbImport.edit")} (E)
                </Button>
              )}
              <Button type="primary" onClick={() => decide("approve")}>
                {t("kbImport.approve")} (A)
              </Button>
            </div>
          </div>
        ) : result ? (
          <div className={styles.doneBox}>
            <div className={styles.doneTitle}>{t("kbImport.commitDoneTitle")}</div>
            <div className={styles.doneMeta}>
              {t("kbImport.committedN", { n: result.committed })} ·{" "}
              {t("kbImport.dupSkipped", { n: result.skipped_duplicate })}
            </div>
            <pre className={styles.filesList}>
              {result.written_files.join("\n")}
            </pre>
            <div className={styles.actions}>
              <Button type="primary" onClick={reset}>
                {t("kbImport.importAnother")}
              </Button>
            </div>
          </div>
        ) : (
          <div className={styles.doneBox}>
            <Empty description={t("kbImport.reviewDone")} />
            <div className={styles.packRow}>
              <span>{t("kbImport.packName")}</span>
              <Input
                value={packName}
                onChange={(e: ChangeEvent<HTMLInputElement>) => setPackName(e.target.value)}
                style={{ width: 220 }}
              />
            </div>
            <div className={styles.doneMeta}>
              {t("kbImport.readyToCommit", { n: approved.length })}
            </div>
            <div className={styles.actions}>
              <Button onClick={() => { setIdx(0); setDecisions({}); }}>
                {t("kbImport.redoReview")}
              </Button>
              <Button
                type="primary"
                loading={committing}
                disabled={!approved.length}
                onClick={handleCommit}
              >
                {t("kbImport.commitBtn")}
              </Button>
            </div>
          </div>
        )}
      </div>
    </PageContainer>
  );
}
