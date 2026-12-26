// Requires: @xterm/xterm @xterm/addon-fit
/**
 * TerminalPanel – xterm.js-based terminal for Coding Mode.
 *
 * Features:
 *   • On mount, creates a terminal session via API, then connects via WebSocket
 *   • Uses @xterm/xterm and @xterm/addon-fit
 *   • Handles terminal resize (notifies backend via WebSocket JSON)
 *   • Supports multiple terminal tabs (create/close/switch)
 *   • Copy/paste support
 *   • Clean up WebSocket and terminal on unmount
 *   • "New Terminal" button for additional sessions
 *   • Fallback message if xterm is not available
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Plus, X } from "lucide-react";
import { terminalApi } from "../../api/modules/terminal";
import { getApiToken } from "../../api/config";
import styles from "./TerminalPanel.module.less";

// ---- xterm dynamic import --------------------------------------------------
let TerminalClass: any;
let FitAddonClass: any;
let xtermAvailable = false;

try {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const xtermModule = require("@xterm/xterm");
  TerminalClass = xtermModule.Terminal;
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const fitModule = require("@xterm/addon-fit");
  FitAddonClass = fitModule.FitAddon;
  xtermAvailable = true;
} catch {
  xtermAvailable = false;
}

// ---- Types -----------------------------------------------------------------
interface TerminalTab {
  id: string;
  sessionId: string;
  terminal: any; // xterm Terminal instance
  fitAddon: any; // FitAddon instance
  ws: WebSocket | null;
}

// ---- Component -------------------------------------------------------------
export default function TerminalPanel() {
  const [tabs, setTabs] = useState<TerminalTab[]>([]);
  const [activeTabId, setActiveTabId] = useState<string>("");
  const containerRef = useRef<HTMLDivElement>(null);
  const tabsRef = useRef(tabs);
  tabsRef.current = tabs;

  // ---- Create a new terminal session ---------------------------------------
  const createTerminal = useCallback(async () => {
    if (!xtermAvailable) return;

    try {
      const result = await terminalApi.create();
      const { session_id } = result;

      // Create xterm instance
      const terminal = new TerminalClass({
        cursorBlink: true,
        fontSize: 13,
        fontFamily: '"SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace',
        theme: {
          background: "#1e1e1e",
          foreground: "#d4d4d4",
          cursor: "#d4d4d4",
          selectionBackground: "rgba(77, 163, 255, 0.3)",
          black: "#1e1e1e",
          red: "#f44747",
          green: "#6a9955",
          yellow: "#d7ba7d",
          blue: "#569cd6",
          magenta: "#c586c0",
          cyan: "#4ec9b0",
          white: "#d4d4d4",
          brightBlack: "#666666",
          brightRed: "#f44747",
          brightGreen: "#6a9955",
          brightYellow: "#d7ba7d",
          brightBlue: "#569cd6",
          brightMagenta: "#c586c0",
          brightCyan: "#4ec9b0",
          brightWhite: "#d4d4d4",
        },
        allowProposedApi: true,
      });

      const fitAddon = new FitAddonClass();
      terminal.loadAddon(fitAddon);

      // Connect WebSocket
      const token = getApiToken();
      const wsBase = terminalApi.getWsUrl();
      const wsUrl = `${wsBase}?session_id=${encodeURIComponent(session_id)}&token=${encodeURIComponent(token)}`;
      const wsProtocol = wsUrl.startsWith("https") || wsUrl.startsWith("wss") ? "wss" : "ws";
      const wsFullPath = wsUrl.replace(/^https?/, wsProtocol);

      const ws = new WebSocket(wsFullPath);

      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.type === "output" && data.data) {
            terminal.write(data.data);
          }
        } catch {
          // Plain text output
          terminal.write(event.data);
        }
      };

      ws.onclose = () => {
        terminal.write("\r\n\x1b[90m— Connection closed —\x1b[0m\r\n");
      };

      ws.onerror = () => {
        terminal.write("\r\n\x1b[31m— Connection error —\x1b[0m\r\n");
      };

      // Send terminal input to WebSocket
      terminal.onData((data: string) => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "input", data }));
        }
      });

      // Handle resize
      terminal.onResize(({ cols, rows }: { cols: number; rows: number }) => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "resize", cols, rows }));
        }
      });

      const tabId = `term-${session_id}`;
      const newTab: TerminalTab = {
        id: tabId,
        sessionId: session_id,
        terminal,
        fitAddon,
        ws,
      };

      setTabs((prev) => [...prev, newTab]);
      setActiveTabId(tabId);
    } catch (err) {
      console.error("Failed to create terminal session:", err);
    }
  }, []);

  // ---- Close a terminal tab ------------------------------------------------
  const closeTab = useCallback(
    async (tabId: string) => {
      const tab = tabsRef.current.find((t) => t.id === tabId);
      if (!tab) return;

      // Close WebSocket
      if (tab.ws) {
        tab.ws.close();
      }

      // Dispose terminal
      tab.terminal.dispose();

      // Kill session on backend
      try {
        await terminalApi.kill(tab.sessionId);
      } catch {
        // ignore
      }

      setTabs((prev) => {
        const next = prev.filter((t) => t.id !== tabId);
        // If closing the active tab, switch to the last remaining one
        if (activeTabId === tabId && next.length > 0) {
          setActiveTabId(next[next.length - 1].id);
        } else if (next.length === 0) {
          setActiveTabId("");
        }
        return next;
      });
    },
    [activeTabId],
  );

  // ---- Auto-create first terminal on mount ---------------------------------
  useEffect(() => {
    if (xtermAvailable && tabs.length === 0) {
      void createTerminal();
    }
    // Only run once on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---- Attach/detach terminal to DOM when active tab changes ---------------
  useEffect(() => {
    if (!containerRef.current) return;

    const activeTab = tabs.find((t) => t.id === activeTabId);
    if (!activeTab) return;

    // Clear container
    containerRef.current.innerHTML = "";

    // Open terminal in container
    activeTab.terminal.open(containerRef.current);

    // Fit after a short delay to ensure DOM is ready
    requestAnimationFrame(() => {
      try {
        activeTab.fitAddon.fit();
        // Notify backend of initial size
        const { cols, rows } = activeTab.terminal;
        if (activeTab.ws?.readyState === WebSocket.OPEN) {
          activeTab.ws.send(JSON.stringify({ type: "resize", cols, rows }));
        }
      } catch {
        // ignore fit errors
      }
    });
  }, [activeTabId, tabs]);

  // ---- Handle container resize ---------------------------------------------
  useEffect(() => {
    if (!containerRef.current) return;
    const activeTab = tabs.find((t) => t.id === activeTabId);
    if (!activeTab) return;

    const observer = new ResizeObserver(() => {
      try {
        activeTab.fitAddon.fit();
      } catch {
        // ignore
      }
    });
    observer.observe(containerRef.current);
    return () => observer.disconnect();
  }, [activeTabId, tabs]);

  // ---- Cleanup on unmount --------------------------------------------------
  useEffect(() => {
    return () => {
      for (const tab of tabsRef.current) {
        if (tab.ws) tab.ws.close();
        tab.terminal.dispose();
      }
    };
  }, []);

  // ---- Fallback when xterm is not available --------------------------------
  if (!xtermAvailable) {
    return (
      <div className={styles.terminalPanel}>
        <div className={styles.fallback}>
          <span>Terminal requires xterm.js packages.</span>
          <span>Install them with:</span>
          <code className={styles.fallbackCode}>
            npm install @xterm/xterm @xterm/addon-fit
          </code>
        </div>
      </div>
    );
  }

  return (
    <div className={styles.terminalPanel}>
      {/* Tab bar */}
      <div className={styles.tabBar}>
        {tabs.map((tab) => (
          <button
            key={tab.id}
            type="button"
            className={`${styles.tab} ${
              tab.id === activeTabId ? styles.tabActive : ""
            }`}
            onClick={() => setActiveTabId(tab.id)}
          >
            <span>Terminal</span>
            <button
              type="button"
              className={styles.tabClose}
              onClick={(e: any) => {
                e.stopPropagation();
                void closeTab(tab.id);
              }}
            >
              <X size={10} />
            </button>
          </button>
        ))}
        <button
          type="button"
          className={styles.newTabBtn}
          onClick={() => void createTerminal()}
          title="New Terminal"
        >
          <Plus size={13} />
        </button>
      </div>

      {/* Terminal container */}
      <div
        ref={containerRef}
        className={styles.terminalContainer}
      />
    </div>
  );
}
