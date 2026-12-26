/**
 * Coding Mode – 对话即编码（比 TRAE IDE 更简洁）
 *
 *   ┌──────────────────────────────────────────────────────────┐
 *   │  ←                                        📁  ⚡       │  几乎看不见的顶栏
 *   │──────────────────────────────────────────────────────────│
 *   │                                                          │
 *   │              Chat 全屏（和普通聊天完全一样）               │
 *   │                                                          │
 *   │   用户: 帮我写一个 Python 脚本                            │
 *   │                                                          │
 *   │   AI: 好的，我创建了 main.py                              │
 *   │   ┌──────────────────────────────────────┐               │
 *   │   │ 📄 main.py                           │               │
 *   │   │ print("Hello World")                 │               │
 *   │   └──────────────────────────────────────┘               │
 *   │                                                          │
 *   │   [输入框]                                                │
 *   └──────────────────────────────────────────────────────────┘
 *
 *   点击 📁 → 文件树从左侧浮出（半透明遮罩，不挤压 Chat）
 *   点击 ⚡  → 终端从底部浮出（半透明遮罩，不挤压 Chat）
 *
 * 设计原则：
 * 1. 默认就是纯 Chat，零学习成本
 * 2. 文件树/终端按需浮出，用完即走
 * 3. 没有任何永久占位的面板
 * 4. 顶栏几乎看不见，只有返回箭头和2个小图标
 * 5. 和 Chat 模式体验完全一致，只是 AI 多了编码能力
 */

import { useCallback, useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { message, Tooltip } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { ArrowLeft, FolderTree, Terminal, X, Globe, Code2, GitBranch } from "lucide-react";
import FileTree from "./FileTree";
import Chat from "../Chat";
import TerminalPanel from "./TerminalPanel";
import PreviewPanel from "./PreviewPanel";
import GitPanel from "./GitPanel";
import SustainabilityBadge from "./SustainabilityBadge";
import { useCodingMode } from "../../stores/codingModeStore";
import { codingModeApi } from "../../api/modules/codingMode";
import styles from "./index.module.less";

export default function CodingPage() {
  const { t } = useTranslation();
  const { codingMode, initialized, setCodingMode } = useCodingMode();
  const navigate = useNavigate();

  // ---- Overlay panels (hidden by default) --------------------------------
  const [showFiles, setShowFiles] = useState(false);
  const [showTerminal, setShowTerminal] = useState(false);
  const [showPreview, setShowPreview] = useState(false);
  const [showGit, setShowGit] = useState(false);

  // ---- Switch back to Chat mode -----------------------------------------
  const switchToChat = useCallback(async () => {
    try {
      await codingModeApi.toggle(false);
      setCodingMode(false);
      navigate("/chat");
    } catch (err) {
      message.error(t("coding.exitFailed"));
      console.error("Failed to exit coding mode:", err);
    }
  }, [setCodingMode, navigate]);

  if (initialized && !codingMode) {
    return <Navigate to="/chat" replace />;
  }

  return (
    <div className={styles.root}>
      {/* ── 顶栏：明显的返回按钮 + 模式标识 ────────────────────────────── */}
      <div className={styles.header}>
        <Tooltip
          title={t("codingMode.exitTooltip")}
          placement="bottom"
        >
          <button
            type="button"
            className={styles.backBtn}
            onClick={() => void switchToChat()}
            aria-label={t("codingMode.exitTooltip")}
          >
            <ArrowLeft size={16} />
            <span className={styles.backBtnLabel}>
              {t("codingMode.backToChat")}
            </span>
          </button>
        </Tooltip>

        <div className={styles.modeBadge}>
          <Code2 size={13} />
          <span>{t("codingMode.title")}</span>
        </div>

        <div className={styles.headerRight}>
          <button
            type="button"
            className={`${styles.iconBtn} ${showFiles ? styles.iconBtnActive : ""}`}
            onClick={() => setShowFiles((v) => !v)}
            aria-label={t("coding.fileTree")}
          >
            <FolderTree size={16} />
          </button>
          <Tooltip title={t("coding.gitPanel", "智能 Git 助手")}>
            <button
              type="button"
              className={`${styles.iconBtn} ${showGit ? styles.iconBtnActive : ""}`}
              onClick={() => setShowGit((v) => !v)}
              aria-label={t("coding.gitPanel", "智能 Git 助手")}
            >
              <GitBranch size={16} />
            </button>
          </Tooltip>
          <button
            type="button"
            className={`${styles.iconBtn} ${showPreview ? styles.iconBtnActive : ""}`}
            onClick={() => setShowPreview((v) => !v)}
            aria-label={t("coding.previewWindow")}
          >
            <Globe size={16} />
          </button>
          <button
            type="button"
            className={`${styles.iconBtn} ${showTerminal ? styles.iconBtnActive : ""}`}
            onClick={() => setShowTerminal((v) => !v)}
            aria-label={t("coding.terminalWindow")}
          >
            <Terminal size={16} />
          </button>
          <SustainabilityBadge />
        </div>
      </div>

      {/* ── Chat 全屏（主工作区，永远占满） ────────────────────────────── */}
      <div className={styles.chatFull}>
        <Chat />
      </div>

      {/* ── 文件树浮层（从左侧滑出） ───────────────────────────────────── */}
      {showFiles && (
        <>
          <div
            className={styles.overlay}
            onClick={() => setShowFiles(false)}
          />
          <div className={styles.fileDrawer}>
            <div className={styles.drawerHeader}>
              <span className={styles.drawerTitle}>{t("coding.fileTree")}</span>
              <button
                type="button"
                className={styles.drawerClose}
                onClick={() => setShowFiles(false)}
              >
                <X size={14} />
              </button>
            </div>
            <div className={styles.drawerBody}>
              <FileTree onFileSelect={() => {}} />
            </div>
          </div>
        </>
      )}

      {/* ── 终端浮层（从底部滑出） ─────────────────────────────────────── */}
      {showTerminal && (
        <>
          <div
            className={styles.overlay}
            onClick={() => setShowTerminal(false)}
          />
          <div className={styles.terminalDrawer}>
            <div className={styles.drawerHeader}>
              <span className={styles.drawerTitle}>{t("coding.terminalWindow")}</span>
              <button
                type="button"
                className={styles.drawerClose}
                onClick={() => setShowTerminal(false)}
              >
                <X size={14} />
              </button>
            </div>
            <div className={styles.drawerBody}>
              <TerminalPanel />
            </div>
          </div>
        </>
      )}

      {/* ── 预览浮层（从右侧滑出） ─────────────────────────────────────── */}
      {showPreview && (
        <>
          <div
            className={styles.overlay}
            onClick={() => setShowPreview(false)}
          />
          <div className={styles.previewDrawer}>
            <div className={styles.drawerHeader}>
              <span className={styles.drawerTitle}>{t("coding.previewWindow")}</span>
              <button
                type="button"
                className={styles.drawerClose}
                onClick={() => setShowPreview(false)}
              >
                <X size={14} />
              </button>
            </div>
            <div className={styles.drawerBody}>
              <PreviewPanel />
            </div>
          </div>
        </>
      )}

      {/* ── 智能 Git 浮层（从左侧滑出） ─────────────────────────────────── */}
      {showGit && (
        <>
          <div
            className={styles.overlay}
            onClick={() => setShowGit(false)}
          />
          <div className={styles.gitDrawer}>
            <div className={styles.drawerHeader}>
              <span className={styles.drawerTitle}>
                <GitBranch size={12} style={{ marginRight: 4, verticalAlign: -1 }} />
                {t("coding.gitPanel", "智能 Git 助手")}
              </span>
              <button
                type="button"
                className={styles.drawerClose}
                onClick={() => setShowGit(false)}
              >
                <X size={14} />
              </button>
            </div>
            <div className={styles.drawerBody}>
              <GitPanel />
            </div>
          </div>
        </>
      )}
    </div>
  );
}
