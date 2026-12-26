/**
 * PreviewPanel – iframe-based browser preview for Coding Mode.
 *
 * Features:
 *   • Toolbar: URL input, refresh, open-in-new-window, start/stop
 *   • When not running: centered "Start Preview" button
 *   • When running: page rendered in iframe via proxy URL
 *   • Captures console errors from iframe (postMessage)
 *   • Collapsible error panel at bottom with "Send to AI" per error
 *   • Auto-polls preview status every 5 s when running
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Button, Input, Tooltip } from "@/components/ui";
import {
  Play,
  Square,
  RefreshCw,
  ExternalLink,
  AlertTriangle,
} from "lucide-react";
import { previewApi } from "../../api/modules/preview";
import type { PreviewStatus } from "../../api/modules/preview";
import styles from "./PreviewPanel.module.less";

interface ConsoleError {
  id: number;
  message: string;
  source?: string;
  lineno?: number;
  colno?: number;
}

let errorIdCounter = 0;

export default function PreviewPanel() {
  const [status, setStatus] = useState<PreviewStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [url, setUrl] = useState("");
  const [errors, setErrors] = useState<ConsoleError[]>([]);
  const [errorsOpen, setErrorsOpen] = useState(false);
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // ---- Fetch status --------------------------------------------------------
  const refreshStatus = useCallback(async () => {
    try {
      const s = await previewApi.status();
      setStatus(s);
      if (s.running && s.url) {
        setUrl(s.url);
      }
    } catch {
      setStatus(null);
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
  }, [refreshStatus]);

  // ---- Polling when running ------------------------------------------------
  useEffect(() => {
    if (status?.running) {
      pollRef.current = setInterval(() => void refreshStatus(), 5000);
    }
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [status?.running, refreshStatus]);

  // ---- Listen for console errors from iframe --------------------------------
  useEffect(() => {
    const handler = (event: MessageEvent) => {
      if (event.data?.type === "yanzhiti-preview-error") {
        setErrors((prev) => [
          ...prev,
          {
            id: ++errorIdCounter,
            message: event.data.message ?? String(event.data),
            source: event.data.source,
            lineno: event.data.lineno,
            colno: event.data.colno,
          },
        ]);
      }
    };
    window.addEventListener("message", handler);
    return () => window.removeEventListener("message", handler);
  }, []);

  // ---- Actions -------------------------------------------------------------
  const handleStart = useCallback(async () => {
    setLoading(true);
    try {
      const s = await previewApi.start();
      setStatus(s);
      if (s.url) setUrl(s.url);
    } catch {
      // ignore
    } finally {
      setLoading(false);
    }
  }, []);

  const handleStop = useCallback(async () => {
    try {
      await previewApi.stop();
      setStatus((prev) => (prev ? { ...prev, running: false } : prev));
    } catch {
      // ignore
    }
  }, []);

  const handleRefresh = useCallback(() => {
    if (iframeRef.current) {
      iframeRef.current.src = iframeRef.current.src;
    }
  }, []);

  const handleOpenExternal = useCallback(() => {
    if (status?.url) {
      window.open(status.url, "_blank");
    }
  }, [status?.url]);

  const handleNavigate = useCallback(() => {
    if (iframeRef.current && url) {
      iframeRef.current.src = url;
    }
  }, [url]);

  const handleSendToAi = useCallback(async (error: ConsoleError) => {
    const text = error.source
      ? `${error.message} (${error.source}:${error.lineno}:${error.colno})`
      : error.message;
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // fallback: ignore
    }
  }, []);

  const handleClearErrors = useCallback(() => {
    setErrors([]);
  }, []);

  // ---- Compute proxy URL for iframe ----------------------------------------
  const proxyUrl = status?.running ? previewApi.getProxyUrl("/") : "";

  // ---- Render --------------------------------------------------------------
  return (
    <div className={styles.previewPanel}>
      {/* Toolbar */}
      <div className={styles.toolbar}>
        <Input
          size="small"
          className={styles.urlInput}
          value={url}
          onChange={(e: any) => setUrl(e.target.value)}
          onPressEnter={handleNavigate}
          placeholder="URL"
          disabled={!status?.running}
        />
        <Tooltip title="Refresh">
          <button
            type="button"
            className={styles.toolBtn}
            onClick={handleRefresh}
            disabled={!status?.running}
          >
            <RefreshCw size={13} />
          </button>
        </Tooltip>
        <Tooltip title="Open in new window">
          <button
            type="button"
            className={styles.toolBtn}
            onClick={handleOpenExternal}
            disabled={!status?.running}
          >
            <ExternalLink size={13} />
          </button>
        </Tooltip>
        {status?.running ? (
          <Tooltip title="Stop preview">
            <button
              type="button"
              className={`${styles.toolBtn} ${styles.toolBtnActive}`}
              onClick={handleStop}
            >
              <Square size={13} />
            </button>
          </Tooltip>
        ) : (
          <Tooltip title="Start preview">
            <button
              type="button"
              className={styles.toolBtn}
              onClick={handleStart}
              disabled={loading}
            >
              <Play size={13} />
            </button>
          </Tooltip>
        )}
      </div>

      {/* Content area */}
      {status?.running ? (
        <div className={styles.iframeWrap}>
          <iframe
            ref={iframeRef}
            className={styles.iframe}
            src={proxyUrl}
            title="Preview"
            sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-modals"
            onLoad={() => {
              // Inject console error capture script into the iframe
              try {
                const doc = iframeRef.current?.contentDocument;
                if (!doc) return;
                const script = doc.createElement("script");
                script.textContent = `
                  (function() {
                    var origError = console.error;
                    console.error = function() {
                      var args = Array.prototype.slice.call(arguments);
                      var msg = args.map(function(a) {
                        return typeof a === 'object' ? JSON.stringify(a) : String(a);
                      }).join(' ');
                      try {
                        window.parent.postMessage({
                          type: 'yanzhiti-preview-error',
                          message: msg
                        }, '*');
                      } catch(e) {}
                      origError.apply(console, args);
                    };
                    window.addEventListener('error', function(e) {
                      try {
                        window.parent.postMessage({
                          type: 'yanzhiti-preview-error',
                          message: e.message,
                          source: e.filename,
                          lineno: e.lineno,
                          colno: e.colno
                        }, '*');
                      } catch(err) {}
                    });
                  })();
                `;
                (doc.head || doc.documentElement).appendChild(script);
              } catch {
                // Cross-origin iframe — cannot inject script
              }
            }}
          />
        </div>
      ) : (
        <div className={styles.emptyState}>
          <Play size={32} className={styles.emptyIcon} />
          <Button
            type="primary"
            icon={<Play size={14} />}
            loading={loading}
            onClick={handleStart}
          >
            Start Preview
          </Button>
          <p className={styles.emptyDesc}>
            Start a development server to preview your project in the browser.
          </p>
        </div>
      )}

      {/* Error panel */}
      {errors.length > 0 && (
        <div className={styles.errorPanel}>
          <div
            className={styles.errorPanelHeader}
            onClick={() => setErrorsOpen((v) => !v)}
          >
            <span>
              <AlertTriangle
                size={11}
                style={{ marginRight: 4, color: "#d9534f" }}
              />
              Console Errors ({errors.length})
            </span>
            <span>{errorsOpen ? "▾" : "▸"}</span>
          </div>
          {errorsOpen && (
            <div className={styles.errorList}>
              {errors.map((err: any) => (
                <div key={err.id} className={styles.errorItem}>
                  <AlertTriangle size={11} className={styles.errorIcon} />
                  <span className={styles.errorText} title={err.message}>
                    {err.message}
                  </span>
                  <button
                    type="button"
                    className={styles.sendToAiBtn}
                    onClick={() => handleSendToAi(err)}
                  >
                    Copy
                  </button>
                </div>
              ))}
              <button
                type="button"
                className={styles.sendToAiBtn}
                style={{ marginTop: 4 }}
                onClick={handleClearErrors}
              >
                Clear all
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
