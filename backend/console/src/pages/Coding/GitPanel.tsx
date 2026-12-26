/**
 * GitPanel – Source Control panel for Coding Mode.
 *
 * Layout:
 *   • Branch bar (GitBranchSelect) – branch switcher + push/pull/fetch/refresh
 *   • Tabs:
 *       - Changes (GitStatus) – staged/unstaged file lists
 *       - History            – recent commits log (inline)
 *       - Conflicts          – AI conflict analysis & resolution
 *   • Commit box (GitCommit) – message input + commit/stash actions
 *   • Diff modal (GitDiff)   – unified diff viewer
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Button, message, Popconfirm, Tabs, Tooltip } from "@/components/ui";
import { FileDiff, GitMerge, Undo2 } from "lucide-react";
import { gitApi } from "../../api/modules/git";
import type {
  BranchInfo,
  CommitInfo,
  ConflictBlock,
  GitStatus,
} from "../../api/modules/git";
import { useProjectDir } from "../../stores/codingModeStore";
import styles from "./GitPanel.module.less";
import { GitBranchSelect } from "./GitPanel/GitBranchSelect";
import { GitStatus as GitStatusPane } from "./GitPanel/GitStatus";
import { GitCommit as GitCommitBox } from "./GitPanel/GitCommit";
import { GitDiff, type DiffFileState } from "./GitPanel/GitDiff";

export default function GitPanel() {
  const { projectDir } = useProjectDir();
  const [status, setStatus] = useState<GitStatus | null>(null);
  const [branches, setBranches] = useState<BranchInfo[]>([]);
  const [log, setLog] = useState<CommitInfo[]>([]);
  const [diffFile, setDiffFile] = useState<DiffFileState | null>(null);
  const [msgApi, contextHolder] = message.useMessage();
  const pollingRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // ---- Conflict resolution state ----
  const [conflicts, setConflicts] = useState<ConflictBlock[]>([]);
  const [analyzing, setAnalyzing] = useState(false);
  const [resolving, setResolving] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [s, b] = await Promise.all([gitApi.status(), gitApi.branches()]);
      setStatus(s);
      setBranches(b);
    } catch {
      // Not a git repo or git not available – silently hide
      setStatus(null);
    }
  }, []);

  const refreshLog = useCallback(async () => {
    try {
      setLog(await gitApi.log(50));
    } catch {
      setLog([]);
    }
  }, []);

  // Re-fetch everything when the active coding project changes
  useEffect(() => {
    setStatus(null);
    setLog([]);
    void refresh();
    void refreshLog();
  }, [projectDir, refresh, refreshLog]);

  useEffect(() => {
    // Poll every 10 s — reduced from 5 s to cut API load
    pollingRef.current = setInterval(() => void refresh(), 10000);
    return () => {
      if (pollingRef.current) clearInterval(pollingRef.current);
    };
  }, [refresh]);

  const handleShowCommitDiff = useCallback(async (commit: CommitInfo) => {
    try {
      const res = await gitApi.commitDiff(commit.hash);
      setDiffFile({
        path: commit.hash,
        staged: false,
        diff: res.diff,
        title: `${commit.hash} · ${commit.message}`,
      });
    } catch {
      // ignore
    }
  }, []);

  const handleRevert = useCallback(
    async (commit: CommitInfo) => {
      try {
        await gitApi.revert(commit.hash);
        await refresh();
        await refreshLog();
        void msgApi.success(`已撤销提交 ${commit.hash}`);
      } catch (e: unknown) {
        void msgApi.error(String(e));
      }
    },
    [refresh, refreshLog, msgApi],
  );

  // ---- Conflict Analysis & Resolution -------------------------------------

  const handleAnalyzeConflicts = useCallback(async () => {
    setAnalyzing(true);
    try {
      const res = await gitApi.analyzeConflicts();
      setConflicts(res.conflicts || []);
      if (!res.conflicts?.length) {
        void msgApi.info("未检测到合并冲突。");
      } else {
        void msgApi.success(`检测到 ${res.conflicts.length} 个冲突块。`);
      }
    } catch (e: unknown) {
      const raw = e instanceof Error ? e.message : String(e);
      void msgApi.error(`冲突分析失败: ${raw}`);
    } finally {
      setAnalyzing(false);
    }
  }, [msgApi]);

  const handleResolveConflict = useCallback(
    async (filePath: string, blocks: ConflictBlock[]) => {
      setResolving(true);
      try {
        await gitApi.resolveConflict(filePath, blocks);
        await refresh();
        setConflicts((prev) => prev.filter((c) => c.file_path !== filePath));
        void msgApi.success(`已解决 ${filePath} 中的冲突`);
      } catch (e: unknown) {
        const raw = e instanceof Error ? e.message : String(e);
        void msgApi.error(`解决失败: ${raw}`);
      } finally {
        setResolving(false);
      }
    },
    [refresh, msgApi],
  );

  // ---- Render ---------------------------------------------------------------

  if (status === null) return null; // not a git repo

  return (
    <div className={styles.panel}>
      {contextHolder}

      <GitBranchSelect
        status={status}
        branches={branches}
        msgApi={msgApi}
        onRefresh={refresh}
      />

      <Tabs
        size="small"
        className={styles.tabs}
        items={[
          {
            key: "changes",
            label: (
              <span>
                变更
                {status.changes.length > 0 && (
                  <span className={styles.badge}>{status.changes.length}</span>
                )}
              </span>
            ),
            children: (
              <GitStatusPane
                status={status}
                msgApi={msgApi}
                onRefresh={refresh}
                onDiffOpen={setDiffFile}
              />
            ),
          },
          {
            key: "log",
            label: "历史",
            children: (
              <div className={styles.logPane}>
                {log.length === 0 ? (
                  <p className={styles.empty}>暂无提交</p>
                ) : (
                  log.map((c) => (
                    <div key={c.hash} className={styles.logEntry}>
                      <div className={styles.logEntryTop}>
                        <span className={styles.logHash}>{c.hash}</span>
                        <span className={styles.logMsg}>{c.message}</span>
                        <div className={styles.logActions}>
                          <Tooltip title="查看差异">
                            <button
                              type="button"
                              className={styles.iconBtn}
                              onClick={() => void handleShowCommitDiff(c)}
                            >
                              <FileDiff size={11} />
                            </button>
                          </Tooltip>
                          <Popconfirm
                            title={`撤销提交 "${c.message}"？`}
                            description="这将创建一个新的提交来撤销这些更改。"
                            onConfirm={() => void handleRevert(c)}
                            okText="撤销"
                            cancelText="取消"
                            placement="topRight"
                          >
                            <Tooltip title="撤销此提交">
                              <button type="button" className={styles.iconBtn}>
                                <Undo2 size={11} />
                              </button>
                            </Tooltip>
                          </Popconfirm>
                        </div>
                      </div>
                      <span className={styles.logMeta}>
                        {c.author} · {c.date}
                      </span>
                    </div>
                  ))
                )}
              </div>
            ),
          },
          {
            key: "conflicts",
            label: (
              <span>
                冲突
                {conflicts.length > 0 && (
                  <span className={styles.badge}>{conflicts.length}</span>
                )}
              </span>
            ),
            children: (
              <div className={styles.conflictsPane}>
                <div className={styles.conflictActions}>
                  <Button
                    size="small"
                    type="primary"
                    icon={<GitMerge size={11} />}
                    loading={analyzing}
                    onClick={() => void handleAnalyzeConflicts()}
                  >
                    AI 分析冲突
                  </Button>
                </div>
                {conflicts.length === 0 ? (
                  <p className={styles.empty}>未检测到冲突</p>
                ) : (
                  (() => {
                    const grouped = conflicts.reduce<Record<string, ConflictBlock[]>>(
                      (acc: any, c: any) => {
                        (acc[c.file_path] ??= []).push(c);
                        return acc;
                      },
                      {},
                    );
                    return Object.entries(grouped).map(([filePath, blocks]) => (
                      <div key={filePath} className={styles.conflictFile}>
                        <div className={styles.conflictFileHeader}>
                          <span className={styles.conflictFileName}>{filePath}</span>
                          <Button
                            size="small"
                            type="primary"
                            loading={resolving}
                            onClick={() => void handleResolveConflict(filePath, blocks)}
                          >
                            应用 AI 建议
                          </Button>
                        </div>
                        {blocks.map((block: any, idx: any) => (
                          <div key={idx} className={styles.conflictBlock}>
                            <div className={styles.conflictSection}>
                              <span className={styles.conflictLabel}>当前</span>
                              <pre className={styles.conflictCode}>{block.ours}</pre>
                            </div>
                            <div className={styles.conflictSection}>
                              <span className={styles.conflictLabel}>对方</span>
                              <pre className={styles.conflictCode}>{block.theirs}</pre>
                            </div>
                            <div className={`${styles.conflictSection} ${styles.conflictSuggestion}`}>
                              <span className={styles.conflictLabel}>AI 建议</span>
                              <pre className={styles.conflictCode}>{block.suggestion}</pre>
                            </div>
                          </div>
                        ))}
                      </div>
                    ));
                  })()
                )}
              </div>
            ),
          },
        ]}
      />

      <GitCommitBox
        status={status}
        msgApi={msgApi}
        onRefresh={refresh}
        onRefreshLog={refreshLog}
      />

      <GitDiff diffFile={diffFile} onClose={() => setDiffFile(null)} />
    </div>
  );
}
