/**
 * StatusBar – minimal status bar at the bottom of the Coding page.
 *
 * Features:
 *   • Left side: Git branch name (clickable to open Git panel)
 *   • Right side: cursor position (line:col), encoding, language
 *   • Height: 22px
 *   • Dark mode support
 */

import { GitBranch } from "lucide-react";
import styles from "./StatusBar.module.less";

interface StatusBarProps {
  branch?: string;
  cursorPosition?: string;
  language?: string;
  onBranchClick?: () => void;
}

export default function StatusBar({
  branch,
  cursorPosition = "Ln 1, Col 1",
  language = "Plain Text",
  onBranchClick,
}: StatusBarProps) {
  return (
    <div className={styles.statusBar}>
      {/* Left side */}
      <div className={styles.left}>
        {branch && (
          <button
            type="button"
            className={styles.branchBtn}
            onClick={onBranchClick}
            title="Open Source Control"
          >
            <GitBranch size={11} />
            {branch}
          </button>
        )}
      </div>

      {/* Right side */}
      <div className={styles.right}>
        <span className={styles.statusItem}>{cursorPosition}</span>
        <span className={styles.statusItem}>UTF-8</span>
        <span className={styles.statusItem}>{language}</span>
      </div>
    </div>
  );
}
