import { useState } from "react";
import { Popconfirm, Tooltip } from "@/components/ui";
import type { MessageInstance } from "@/components/ui/types";
import { FileDiff, Minus, Plus, RotateCcw } from "lucide-react";
import { gitApi } from "../../../api/modules/git";
import type { GitChangedFile, GitStatus } from "../../../api/modules/git";
import type { DiffFileState } from "./GitDiff";
import styles from "../GitPanel.module.less";

const STATUS_LABELS: Record<string, { label: string; color: string }> = {
  M: { label: "M", color: "#f0ad4e" },
  A: { label: "A", color: "#5cb85c" },
  D: { label: "D", color: "#d9534f" },
  R: { label: "R", color: "#5bc0de" },
  "?": { label: "U", color: "#aaa" },
};

function StatusBadge({ status }: { status: string }) {
  const info = STATUS_LABELS[status] ?? { label: status, color: "#aaa" };
  return (
    <span className={styles.statusBadge} style={{ color: info.color }}>
      {info.label}
    </span>
  );
}

interface FileRowProps {
  file: GitChangedFile;
  onStage: () => void;
  onDiff: () => void;
  onDiscard?: () => void;
  actionIcon: React.ReactNode;
  actionTip: string;
}

function FileRow({
  file,
  onStage,
  onDiff,
  onDiscard,
  actionIcon,
  actionTip,
}: FileRowProps) {
  const name = file.path.split("/").pop() ?? file.path;
  return (
    <div className={styles.fileRow}>
      <StatusBadge status={file.status} />
      <Tooltip title={file.path}>
        <span className={styles.fileName}>{name}</span>
      </Tooltip>
      <div className={styles.fileActions}>
        <Tooltip title="View diff">
          <button type="button" className={styles.iconBtn} onClick={onDiff}>
            <FileDiff size={11} />
          </button>
        </Tooltip>
        {onDiscard && (
          <Popconfirm
            title="Discard changes?"
            description={`Discard all changes in ${file.path}?`}
            onConfirm={onDiscard}
            okText="Discard"
            cancelText="Cancel"
            okButtonProps={{ danger: true }}
            placement="topRight"
          >
            <Tooltip title="Discard changes">
              <button type="button" className={styles.iconBtn}>
                <RotateCcw size={11} />
              </button>
            </Tooltip>
          </Popconfirm>
        )}
        <Tooltip title={actionTip}>
          <button type="button" className={styles.iconBtn} onClick={onStage}>
            {actionIcon}
          </button>
        </Tooltip>
      </div>
    </div>
  );
}

export function GitStatus({
  status,
  msgApi,
  onRefresh,
  onDiffOpen,
}: {
  status: GitStatus;
  msgApi: MessageInstance;
  onRefresh: () => Promise<void>;
  onDiffOpen: (diff: DiffFileState) => void;
}) {
  const [showAllUnstaged, setShowAllUnstaged] = useState(false);
  const [showAllStaged, setShowAllStaged] = useState(false);
  const FILE_LIMIT = 50;

  const staged = status.changes.filter((f) => f.staged);
  const unstaged = status.changes.filter((f) => !f.staged);
  const visibleStaged = showAllStaged ? staged : staged.slice(0, FILE_LIMIT);
  const visibleUnstaged = showAllUnstaged
    ? unstaged
    : unstaged.slice(0, FILE_LIMIT);

  const handleStage = async (file: GitChangedFile) => {
    await gitApi.stage([file.path]);
    await onRefresh();
  };

  const handleUnstage = async (file: GitChangedFile) => {
    await gitApi.unstage([file.path]);
    await onRefresh();
  };

  const handleStageAll = async () => {
    await gitApi.stage([]);
    await onRefresh();
  };

  const handleDiscard = async (file: GitChangedFile) => {
    try {
      await gitApi.discard([file.path]);
      await onRefresh();
      void msgApi.success(`Discarded changes in ${file.path}`);
    } catch (e: unknown) {
      void msgApi.error(String(e));
    }
  };

  const handleShowDiff = async (file: GitChangedFile) => {
    try {
      const isUntracked = file.status === "?";
      const res = await gitApi.diff(file.path, file.staged, isUntracked);
      onDiffOpen({
        path: file.path,
        staged: file.staged,
        diff: res.diff,
        title: `${file.path}${file.staged ? " (staged)" : ""}`,
      });
    } catch {
      // ignore
    }
  };

  return (
    <div className={styles.changesPane}>
      {/* Staged */}
      {staged.length > 0 && (
        <div className={styles.section}>
          <div className={styles.sectionHeader}>
            <span>Staged ({staged.length})</span>
            <Tooltip title="Unstage all">
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => void gitApi.unstage([]).then(onRefresh)}
              >
                <Minus size={11} />
              </button>
            </Tooltip>
          </div>
          {visibleStaged.map((f) => (
            <FileRow
              key={f.path + "-staged"}
              file={f}
              onStage={() => void handleUnstage(f)}
              onDiff={() => void handleShowDiff(f)}
              actionIcon={<Minus size={11} />}
              actionTip="Unstage"
            />
          ))}
          {!showAllStaged && staged.length > FILE_LIMIT && (
            <button
              type="button"
              className={styles.showMoreBtn}
              onClick={() => setShowAllStaged(true)}
            >
              Show all {staged.length} files…
            </button>
          )}
        </div>
      )}

      {/* Unstaged */}
      {unstaged.length > 0 && (
        <div className={styles.section}>
          <div className={styles.sectionHeader}>
            <span>Changes ({unstaged.length})</span>
            <Tooltip title="Stage all">
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => void handleStageAll()}
              >
                <Plus size={11} />
              </button>
            </Tooltip>
          </div>
          {visibleUnstaged.map((f) => (
            <FileRow
              key={f.path + "-unstaged"}
              file={f}
              onStage={() => void handleStage(f)}
              onDiff={() => void handleShowDiff(f)}
              onDiscard={() => void handleDiscard(f)}
              actionIcon={<Plus size={11} />}
              actionTip="Stage"
            />
          ))}
          {!showAllUnstaged && unstaged.length > FILE_LIMIT && (
            <button
              type="button"
              className={styles.showMoreBtn}
              onClick={() => setShowAllUnstaged(true)}
            >
              Show all {unstaged.length} files…
            </button>
          )}
        </div>
      )}

      {status.changes.length === 0 && (
        <p className={styles.empty}>No changes</p>
      )}
    </div>
  );
}
