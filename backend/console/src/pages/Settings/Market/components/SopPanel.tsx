import { useCallback, useEffect, useMemo, useState } from "react";
import { Button, Input, Modal, Tag } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { marketApi, type SopRunResult } from "../../../../api/modules/market";
import styles from "./SopPanel.module.less";

interface SopPanelProps {
  /** Pre-selected industry, optionally propagated from the flywheel card. */
  industry?: string | null;
}

export function SopPanel({ industry }: SopPanelProps) {
  const { t } = useTranslation();
  const [sops, setSops] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [runningSlug, setRunningSlug] = useState<string | null>(null);
  const [result, setResult] = useState<SopRunResult | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await marketApi.listSops();
      setSops(list);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const cards = useMemo(
    () =>
      sops.map((slug) => (
        <SopCard
          key={slug}
          slug={slug}
          defaultIndustry={industry}
          onRunningChange={setRunningSlug}
          onResult={setResult}
        />
      )),
    [sops, industry],
  );

  return (
    <div className={styles.sopPanel}>
      <div className={styles.header}>
        <span className={styles.title}>{t("market.sop.title")}</span>
        <Button size="small" onClick={load} loading={loading}>
          {t("common.refresh")}
        </Button>
      </div>
      {error ? <div className={styles.error}>{error}</div> : null}
      {!loading && sops.length === 0 ? (
        <div className={styles.empty}>{t("market.sop.empty")}</div>
      ) : (
        <div className={styles.grid}>{cards}</div>
      )}

      <Modal
        open={result !== null}
        title={t("market.sop.resultTitle")}
        footer={
          <Button onClick={() => setResult(null)}>
            {t("common.close")}
          </Button>
        }
        onCancel={() => setResult(null)}
      >
        {result ? (
          <pre className={styles.resultBox}>
            {JSON.stringify(result, null, 2)}
          </pre>
        ) : null}
      </Modal>

      {runningSlug ? (
        <div className={styles.runningHint}>
          {t("market.sop.running", { slug: runningSlug })}
        </div>
      ) : null}
    </div>
  );
}

function SopCard({
  slug,
  defaultIndustry,
  onRunningChange,
  onResult,
}: {
  slug: string;
  defaultIndustry?: string | null;
  onRunningChange: (slug: string | null) => void;
  onResult: (r: SopRunResult | null) => void;
}) {
  const { t } = useTranslation();
  const [inputs, setInputs] = useState("");
  const [callerUser, setCallerUser] = useState("anonymous");
  const [industry, setIndustry] = useState(defaultIndustry ?? "");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const run = useCallback(async () => {
    setLoading(true);
    setErr(null);
    onRunningChange(slug);
    try {
      let parsed: Record<string, unknown> = {};
      if (inputs.trim()) {
        try {
          parsed = JSON.parse(inputs);
        } catch {
          parsed = { note: inputs };
        }
      }
      const res = await marketApi.runSop({
        sop_slug: slug,
        inputs: parsed,
        caller_user: callerUser || "anonymous",
        industry: industry || null,
      });
      onResult(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
      onRunningChange(null);
    }
  }, [slug, inputs, callerUser, industry, onResult, onRunningChange]);

  return (
    <div className={styles.card}>
      <div className={styles.cardTitle}>
        <Tag color="purple">{slug}</Tag>
      </div>
      <label className={styles.field}>
        <span>{t("market.sop.industry")}</span>
        <Input
          value={industry}
          onChange={(e: any) => setIndustry(e.target.value)}
          placeholder="legal / support / ..."
        />
      </label>
      <label className={styles.field}>
        <span>{t("market.sop.caller")}</span>
        <Input
          value={callerUser}
          onChange={(e: any) => setCallerUser(e.target.value)}
        />
      </label>
      <label className={styles.field}>
        <span>{t("market.sop.inputs")}</span>
        <Input.TextArea
          value={inputs}
          onChange={(e: any) => setInputs(e.target.value)}
          rows={3}
          placeholder='{"key":"value"}'
        />
      </label>
      {err ? <div className={styles.cardError}>{err}</div> : null}
      <Button
        type="primary"
        block
        loading={loading}
        onClick={run}
      >
        {t("market.sop.run")}
      </Button>
    </div>
  );
}
