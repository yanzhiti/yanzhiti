import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { agentApi } from "@/api/modules/agent";
import { prepareSpeechChunks } from "@/utils/ttsText";
import {
  isAutoReadEnabled,
  getPreferredVoice,
} from "./ttsSettings";

/**
 * Speaker button on assistant messages: reads the prose part aloud.
 * Code blocks / tables / URLs are never read (see utils/ttsText.ts).
 * Server-side DashScope synthesis with automatic fallback to the
 * browser's speechSynthesis when the server has no TTS key.
 */

// ─── module-level singleton playback state ──────────────────────────────────

let currentStop: (() => void) | null = null;
const audioCache = new Map<string, string>();
let ttsConfigured: boolean | null = null;

/** Trim the blob cache so long sessions don't leak object URLs. */
function cacheChunk(key: string, url: string): void {
  if (audioCache.size >= 60) {
    const oldest = audioCache.keys().next().value;
    if (oldest !== undefined) {
      const old = audioCache.get(oldest);
      if (old) URL.revokeObjectURL(old);
      audioCache.delete(oldest);
    }
  }
  audioCache.set(key, url);
}

// ─── component ──────────────────────────────────────────────────────────────

interface SpeakButtonProps {
  text: string;
  streaming: boolean;
  /** True on the last assistant message — used for auto-read. */
  autoTrigger?: boolean;
}

type SpeakState = "idle" | "loading" | "playing";

export function SpeakButton({ text, streaming, autoTrigger }: SpeakButtonProps) {
  const { t } = useTranslation();
  const [state, setState] = useState<SpeakState>("idle");
  const [failed, setFailed] = useState(false);
  const ownedRef = useRef(false);
  const stopRef = useRef<() => void>(() => {});

  const speech = useMemo(() => prepareSpeechChunks(text), [text]);

  useEffect(
    () => () => {
      if (ownedRef.current) stopRef.current();
    },
    [],
  );

  function stop(): void {
    stopRef.current();
  }

  function start(): void {
    const chunks = speech.chunks;
    if (!chunks.length || state !== "idle") return;

    const controller = new AbortController();
    let cancelled = false;
    let audio: HTMLAudioElement | null = null;

    const doStop = () => {
      cancelled = true;
      controller.abort();
      if (audio) {
        audio.pause();
        audio.src = "";
      }
      window.speechSynthesis?.cancel();
      if (currentStop === doStop) currentStop = null;
      ownedRef.current = false;
      setState("idle");
    };
    stopRef.current = doStop;

    currentStop?.();
    currentStop = doStop;
    ownedRef.current = true;
    setFailed(false);
    setState("loading");

    const waitEnded = (src: string) =>
      new Promise<void>((resolve) => {
        audio = new Audio(src);
        audio.onended = () => resolve();
        audio.onerror = () => resolve();
        audio.play().catch(() => resolve());
      });

    const speakBrowser = (chunk: string) =>
      new Promise<void>((resolve) => {
        if (!("speechSynthesis" in window)) return resolve();
        const u = new SpeechSynthesisUtterance(chunk);
        u.onend = () => resolve();
        u.onerror = () => resolve();
        window.speechSynthesis.speak(u);
      });

    (async () => {
      if (ttsConfigured === null) {
        try {
          ttsConfigured = (await agentApi.getTtsStatus()).configured;
        } catch {
          ttsConfigured = false;
        }
      }

      let useServer = ttsConfigured;
      for (const chunk of chunks) {
        if (cancelled) return;
        try {
          if (useServer) {
            let url = audioCache.get(chunk);
            if (!url) {
              const blob = await agentApi.synthesizeSpeech(
                chunk,
                getPreferredVoice() || undefined,
              );
              if (cancelled) return;
              url = URL.createObjectURL(blob);
              cacheChunk(chunk, url);
            }
            if (cancelled) return;
            setState("playing");
            await waitEnded(url);
          } else {
            setState("playing");
            await speakBrowser(chunk);
          }
        } catch {
          if (cancelled) return;
          // Server synthesis broke mid-queue — degrade for the rest.
          if (useServer) {
            useServer = false;
            setFailed(true);
            setState("playing");
            await speakBrowser(chunk);
          }
        }
      }
      if (!cancelled) {
        if (currentStop === doStop) currentStop = null;
        ownedRef.current = false;
        setState("idle");
      }
    })();
  }

  // Auto-read: once streaming finishes on the last assistant message.
  const autoDoneRef = useRef(false);
  useEffect(() => {
    if (streaming) {
      autoDoneRef.current = false;
      return;
    }
    if (!autoTrigger || autoDoneRef.current || streaming) return;
    if (!isAutoReadEnabled() || !speech.hasSpeech) return;
    autoDoneRef.current = true;
    start();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [streaming, autoTrigger]);

  if (streaming || !text) return null;
  if (!speech.hasSpeech) {
    return (
      <div style={{ marginTop: 6 }}>
        <button
          type="button"
          disabled
          title={t("chat.tts.noSpeech")}
          style={{
            border: "none",
            background: "transparent",
            cursor: "not-allowed",
            fontSize: 13,
            opacity: 0.45,
            padding: "2px 4px",
          }}
        >
          🔇
        </button>
      </div>
    );
  }

  const title =
    state === "playing" || state === "loading"
      ? t("chat.tts.stop")
      : failed
        ? `${t("chat.tts.play")} (${t("chat.tts.fallback")})`
        : speech.truncated
          ? `${t("chat.tts.play")} — ${t("chat.tts.truncated")}`
          : t("chat.tts.play");

  return (
    <div style={{ marginTop: 6 }}>
      <button
        type="button"
        onClick={state === "idle" ? start : stop}
        title={title}
        style={{
          border: "1px solid var(--color-border, #e5e7eb)",
          background: "transparent",
          cursor: "pointer",
          fontSize: 13,
          borderRadius: 6,
          padding: "2px 8px",
          display: "inline-flex",
          alignItems: "center",
          gap: 4,
          color: "var(--color-text-secondary, #888)",
        }}
      >
        {state === "loading" ? "⏳" : state === "playing" ? "⏹" : "🔊"}
        {state === "loading" ? t("chat.tts.loading") : null}
        {state === "playing" ? t("chat.tts.stop") : null}
      </button>
    </div>
  );
}
