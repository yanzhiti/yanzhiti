import { useCallback, useEffect, useState } from "react";
import { Button, Card, InputNumber, Switch, Tag } from "@/components/ui";
import { useAppMessage } from "../../hooks/useAppMessage";
import { useTranslation } from "react-i18next";
import api, {
  type EmbodimentRecord,
  type EmbodimentStatusResponse,
  type CognitionResponse,
  type SurpriseResult,
} from "../../api";
import { PageHeader } from "@/components/PageHeader";
import styles from "./index.module.less";

type KindFilter = "all" | "scene" | "event" | "insight";

const KIND_COLORS: Record<string, string> = {
  scene: "#0EA5E9",
  event: "#F59E0B",
  insight: "#8B5CF6",
};

function frameUrl(imagePath?: string): string | undefined {
  if (!imagePath) return undefined;
  const name = imagePath.split(/[\\/]/).pop();
  return name ? api.getApiUrl(`/embodiment/frames/${encodeURIComponent(name)}`) : undefined;
}

function fmtTime(ts?: number): string {
  if (!ts) return "-";
  return new Date(ts * 1000).toLocaleString();
}

export default function EmbodimentPage() {
  const { t } = useTranslation();
  const { message } = useAppMessage();

  const [status, setStatus] = useState<EmbodimentStatusResponse | null>(null);
  const [cognition, setCognition] = useState<CognitionResponse | null>(null);
  const [records, setRecords] = useState<EmbodimentRecord[]>([]);
  const [kind, setKind] = useState<KindFilter>("all");
  const [busy, setBusy] = useState<string>("");
  const [surprise, setSurprise] = useState<SurpriseResult | null>(null);
  const [snapFrame, setSnapFrame] = useState<string>("");

  // watch form
  const [interval, setIntervalSec] = useState(10);
  const [sensitivity, setSensitivity] = useState(10);
  const [cooldown, setCooldown] = useState(60);
  const [describe, setDescribe] = useState(false);
  const [notify, setNotify] = useState(true);

  const loadStatus = useCallback(async () => {
    try {
      const s = await api.embodiment.getStatus();
      setStatus(s);
    } catch {
      /* endpoint down — page still usable */
    }
  }, []);

  const loadCognition = useCallback(async () => {
    try {
      setCognition(await api.embodiment.getCognition());
    } catch {
      /* ignore */
    }
  }, []);

  const loadRecords = useCallback(async (k: KindFilter) => {
    try {
      const params = k === "all" ? { limit: 50 } : { kind: k, limit: 50 };
      const res = await api.embodiment.getMemories(params);
      setRecords(res.records || []);
    } catch {
      setRecords([]);
    }
  }, []);

  useEffect(() => {
    loadStatus();
    loadCognition();
  }, [loadStatus, loadCognition]);

  useEffect(() => {
    loadRecords(kind);
  }, [kind, loadRecords]);

  const startWatch = async () => {
    setBusy("watch");
    try {
      await api.embodiment.startWatch({
        interval,
        sensitivity,
        cooldown,
        describe,
        notify,
      });
      message.success(t("embodiment.watchStarted"));
      await loadStatus();
    } catch (e) {
      message.error(String((e as Error).message || e));
    } finally {
      setBusy("");
    }
  };

  const stopWatch = async () => {
    setBusy("watch");
    try {
      await api.embodiment.stopWatch();
      message.success(t("embodiment.watchStopped"));
      await loadStatus();
    } catch (e) {
      message.error(String((e as Error).message || e));
    } finally {
      setBusy("");
    }
  };

  const doSnap = async () => {
    setBusy("snap");
    try {
      const res = await api.embodiment.snap(true);
      setSnapFrame(api.getApiUrl(res.frame_url));
      message.success(
        res.describe_error
          ? `${t("embodiment.snapOk")} (${res.describe_error.slice(0, 60)})`
          : t("embodiment.snapOk"),
      );
      await Promise.all([loadStatus(), loadCognition(), loadRecords(kind)]);
    } catch (e) {
      message.error(String((e as Error).message || e));
    } finally {
      setBusy("");
    }
  };

  const doSurprise = async () => {
    setBusy("surprise");
    try {
      const res = await api.embodiment.surprise();
      setSurprise(res.surprise);
      if (!res.surprise.available) {
        message.info(res.surprise.reason || t("embodiment.surpriseUnavailable"));
      }
    } catch (e) {
      message.error(String((e as Error).message || e));
    } finally {
      setBusy("");
    }
  };

  const doReflect = async () => {
    setBusy("reflect");
    try {
      const res = await api.embodiment.reflect(24);
      message.success(
        res.count !== undefined
          ? t("embodiment.reflectDone", { count: res.count })
          : res.note || t("embodiment.reflectDone", { count: 0 }),
      );
      await Promise.all([loadCognition(), loadRecords("insight")]);
      setKind("insight");
    } catch (e) {
      message.error(String((e as Error).message || e));
    } finally {
      setBusy("");
    }
  };

  const w = status?.watcher;

  return (
    <div className={styles.page}>
      <PageHeader items={[{ title: t("nav.control") }, { title: t("nav.embodiment") }]} />
      <div className={styles.content}>
        {/* ── 状态总览 ───────────────────────────────── */}
        <Card className={styles.card}>
          <div className={styles.cardTitle}>{t("embodiment.statusTitle")}</div>
          <div className={styles.statGrid}>
            <div className={styles.statItem}>
              <span className={styles.statLabel}>{t("embodiment.watcherState")}</span>
              <Tag color={w?.running ? "green" : "default"}>
                {w?.running ? t("embodiment.running") : t("embodiment.stopped")}
              </Tag>
            </div>
            <div className={styles.statItem}>
              <span className={styles.statLabel}>{t("embodiment.ticksEvents")}</span>
              <span>
                {w?.ticks ?? 0} / {w?.events ?? 0}
              </span>
            </div>
            <div className={styles.statItem}>
              <span className={styles.statLabel}>{t("embodiment.vlmReady")}</span>
              <Tag color={status?.vlm_available ? "green" : "red"}>
                {status?.vlm_available ? "✓" : "✗"}
              </Tag>
            </div>
            <div className={styles.statItem}>
              <span className={styles.statLabel}>{t("embodiment.memoryCount")}</span>
              <span>
                {status ? `${status.memory.scenes}+${status.memory.events}` : "-"}
              </span>
            </div>
            <div className={styles.statItem}>
              <span className={styles.statLabel}>{t("embodiment.expectationReady")}</span>
              <Tag color={cognition?.stats.expectation_ready ? "green" : "default"}>
                {cognition?.stats.expectation_ready ? "✓" : "…"}
              </Tag>
            </div>
            <div className={styles.statItem}>
              <span className={styles.statLabel}>{t("embodiment.insightCount")}</span>
              <span>{cognition?.stats.insights ?? 0}</span>
            </div>
          </div>
          {w?.running && (
            <div className={styles.hintLine}>
              {t("embodiment.lastError")}: {w.last_error || "—"}
            </div>
          )}
          {cognition?.expectation && (
            <div className={styles.hintLine}>
              {t("embodiment.currentExpectation", {
                hour: cognition.expectation.hour,
              })}
              :{cognition.expectation.description}
            </div>
          )}
        </Card>

        {/* ── 监视控制 ───────────────────────────────── */}
        <Card className={styles.card}>
          <div className={styles.cardTitle}>{t("embodiment.watchTitle")}</div>
          <div className={styles.formRow}>
            <label>
              {t("embodiment.interval")}
              <InputNumber
                min={2}
                max={600}
                value={interval}
                onChange={(v) => setIntervalSec(v ?? 10)}
              />
            </label>
            <label>
              {t("embodiment.sensitivity")}
              <InputNumber
                min={1}
                max={100}
                value={sensitivity}
                onChange={(v) => setSensitivity(v ?? 10)}
              />
            </label>
            <label>
              {t("embodiment.cooldown")}
              <InputNumber
                min={5}
                max={3600}
                value={cooldown}
                onChange={(v) => setCooldown(v ?? 60)}
              />
            </label>
          </div>
          <div className={styles.formRow}>
            <label className={styles.switchLabel}>
              <span>{t("embodiment.describeEach")}</span>
              <Switch size="small" checked={describe} onChange={setDescribe} />
            </label>
            <label className={styles.switchLabel}>
              <span>{t("embodiment.notifyInbox")}</span>
              <Switch size="small" checked={notify} onChange={setNotify} />
            </label>
          </div>
          <div className={styles.btnRow}>
            <Button type="primary" loading={busy === "watch"} disabled={!!w?.running} onClick={startWatch}>
              {t("embodiment.startWatch")}
            </Button>
            <Button danger loading={busy === "watch"} disabled={!w?.running} onClick={stopWatch}>
              {t("embodiment.stopWatch")}
            </Button>
            <span className={styles.flex1} />
            <Button loading={busy === "snap"} onClick={doSnap}>
              {t("embodiment.snapNow")}
            </Button>
            <Button loading={busy === "surprise"} onClick={doSurprise}>
              {t("embodiment.checkSurprise")}
            </Button>
            <Button loading={busy === "reflect"} onClick={doReflect}>
              {t("embodiment.reflectNow")}
            </Button>
          </div>

          {snapFrame && (
            <img className={styles.snapshot} src={snapFrame} alt="snapshot" />
          )}

          {surprise?.available && (
            <div className={styles.surpriseBox}>
              <strong>{t("embodiment.surpriseScore", { score: surprise.score })}</strong>
              <p>{surprise.reason}</p>
            </div>
          )}
        </Card>

        {/* ── 记忆时间线 ─────────────────────────────── */}
        <Card className={styles.card}>
          <div className={styles.cardTitle}>{t("embodiment.memoryTitle")}</div>
          <div className={styles.tabRow}>
            {(["all", "scene", "event", "insight"] as KindFilter[]).map((k) => (
              <button
                key={k}
                className={`${styles.tabBtn} ${kind === k ? styles.tabActive : ""}`}
                onClick={() => setKind(k)}
              >
                {t(`embodiment.kind_${k}`)}
              </button>
            ))}
          </div>
          <div className={styles.timeline}>
            {records.length === 0 && (
              <div className={styles.empty}>{t("embodiment.emptyMemories")}</div>
            )}
            {records.map((r) => {
              const url = frameUrl(r.image);
              return (
                <div key={`${r.ts}-${r.kind}`} className={styles.recordRow}>
                  {url && <img className={styles.thumb} src={url} alt="" />}
                  <div className={styles.recordBody}>
                    <div className={styles.recordHead}>
                      <Tag color={KIND_COLORS[r.kind] || "default"}>
                        {t(`embodiment.kind_${r.kind}`)}
                      </Tag>
                      <span className={styles.recordTime}>{fmtTime(r.ts)}</span>
                      {typeof r.diff === "number" && r.kind === "event" && (
                        <span className={styles.recordDiff}>Δ{r.diff.toFixed(1)}</span>
                      )}
                    </div>
                    <div className={styles.recordDesc}>
                      {r.title ? `【${r.title}】${r.description}` : r.description || "—"}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      </div>
    </div>
  );
}
