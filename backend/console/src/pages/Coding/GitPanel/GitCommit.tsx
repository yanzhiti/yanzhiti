import { useState } from "react";
import { Button, Input, Tooltip } from "@/components/ui";
import type { MessageInstance } from "@/components/ui/types";
import {
  Archive,
  ArchiveRestore,
  GitCommit as GitCommitIcon,
  Sparkles,
} from "lucide-react";
import { gitApi } from "../../../api/modules/git";
import type { GitStatus } from "../../../api/modules/git";
import styles from "../GitPanel.module.less";

export function GitCommit({
  status,
  msgApi,
  onRefresh,
  onRefreshLog,
}: {
  status: GitStatus;
  msgApi: MessageInstance;
  onRefresh: () => Promise<void>;
  onRefreshLog: () => Promise<void>;
}) {
  const [commitMsg, setCommitMsg] = useState("");
  const [committing, setCommitting] = useState(false);
  const [stashing, setStashing] = useState(false);
  const [popping, setPopping] = useState(false);
  const [generatingMsg, setGeneratingMsg] = useState(false);

  const handleCommit = async () => {
    if (!commitMsg.trim()) {
      void msgApi.warning("Please enter a commit message");
      return;
    }
    const hasStaged = status.changes.some((f) => f.staged);
    if (!hasStaged) {
      void msgApi.warning("No staged files. Stage changes before committing.");
      return;
    }
    setCommitting(true);
    try {
      await gitApi.commit(commitMsg.trim());
      setCommitMsg("");
      await onRefresh();
      await onRefreshLog();
      void msgApi.success("Committed successfully");
    } catch (e: unknown) {
      const raw = e instanceof Error ? e.message : String(e);
      if (raw.includes("nothing to commit")) {
        void msgApi.warning("Nothing to commit");
      } else if (raw.includes("nothing added to commit")) {
        void msgApi.warning(
          "No staged files. Stage changes before committing.",
        );
      } else {
        void msgApi.error(raw);
      }
    } finally {
      setCommitting(false);
    }
  };

  const handleStash = async () => {
    setStashing(true);
    try {
      const res = await gitApi.stash();
      await onRefresh();
      void msgApi.success(res.output || "Stash completed");
    } catch (e: unknown) {
      void msgApi.error(String(e));
    } finally {
      setStashing(false);
    }
  };

  const handleStashPop = async () => {
    setPopping(true);
    try {
      const res = await gitApi.stashPop();
      await onRefresh();
      void msgApi.success(res.output || "Stash pop completed");
    } catch (e: unknown) {
      void msgApi.error(String(e));
    } finally {
      setPopping(false);
    }
  };

  const handleGenerateCommitMsg = async () => {
    setGeneratingMsg(true);
    try {
      const res = await gitApi.diff();
      const diffText = res.diff || "";
      if (!diffText.trim()) {
        void msgApi.warning("No diff available to generate a commit message from.");
        return;
      }
      const clipboardText = `Generate a commit message for these changes:\n${diffText}`;
      await navigator.clipboard.writeText(clipboardText);
      void msgApi.success("Diff copied! Paste it in the chat to generate a commit message.");
    } catch {
      void msgApi.error("Failed to copy diff to clipboard");
    } finally {
      setGeneratingMsg(false);
    }
  };

  return (
    <div className={styles.commitBox}>
      <div className={styles.commitInputRow}>
        <Input.TextArea
          rows={2}
          placeholder="Commit message…"
          value={commitMsg}
          onChange={(e: any) => setCommitMsg(e.target.value)}
          className={styles.commitInput}
          onKeyDown={(e: any) => {
            if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
              void handleCommit();
            }
          }}
        />
        <Tooltip title="AI commit message">
          <button
            type="button"
            className={styles.iconBtn}
            disabled={generatingMsg}
            onClick={() => void handleGenerateCommitMsg()}
            style={{ alignSelf: "flex-start", marginTop: 2 }}
          >
            <Sparkles size={13} className={generatingMsg ? styles.spinning : ""} />
          </button>
        </Tooltip>
      </div>
      <Button
        type="primary"
        size="small"
        block
        loading={committing}
        onClick={handleCommit}
        icon={<GitCommitIcon size={12} />}
      >
        Commit
      </Button>
      <div className={styles.stashRow}>
        <Button
          size="small"
          loading={stashing}
          onClick={() => void handleStash()}
          icon={<Archive size={11} />}
          className={styles.stashBtn}
        >
          Stash
        </Button>
        <Button
          size="small"
          loading={popping}
          onClick={() => void handleStashPop()}
          icon={<ArchiveRestore size={11} />}
          className={styles.stashBtn}
        >
          Pop
        </Button>
      </div>
    </div>
  );
}
