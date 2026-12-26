import { useCallback, useState } from "react";
import { Input, Modal, Select, Tag, Tooltip } from "@/components/ui";
import type { MessageInstance } from "@/components/ui/types";
import {
  GitBranch,
  GitMerge,
  Plus,
  RefreshCw,
  Download,
  Upload,
} from "lucide-react";
import { gitApi } from "../../../api/modules/git";
import type { BranchInfo, GitStatus } from "../../../api/modules/git";
import styles from "../GitPanel.module.less";

export function GitBranchSelect({
  status,
  branches,
  msgApi,
  onRefresh,
}: {
  status: GitStatus;
  branches: BranchInfo[];
  msgApi: MessageInstance;
  onRefresh: () => Promise<void>;
}) {
  const [loading, setLoading] = useState(false);
  const [pushing, setPushing] = useState(false);
  const [pulling, setPulling] = useState(false);
  const [fetching, setFetching] = useState(false);
  const [newBranchModal, setNewBranchModal] = useState(false);
  const [newBranchName, setNewBranchName] = useState("");

  const localBranches = branches.filter((b) => !b.remote);

  const handleCheckout = useCallback(
    async (branch: string) => {
      try {
        await gitApi.checkout(branch);
        await onRefresh();
        void msgApi.success(`Switched to ${branch}`);
      } catch (e: unknown) {
        void msgApi.error(String(e));
      }
    },
    [onRefresh, msgApi],
  );

  const handleCreateBranch = useCallback(async () => {
    if (!newBranchName.trim()) return;
    try {
      await gitApi.checkout(newBranchName.trim(), true);
      setNewBranchModal(false);
      setNewBranchName("");
      await onRefresh();
      void msgApi.success(`Created & switched to ${newBranchName.trim()}`);
    } catch (e: unknown) {
      void msgApi.error(String(e));
    }
  }, [newBranchName, onRefresh, msgApi]);

  const handlePush = useCallback(async () => {
    setPushing(true);
    try {
      const res = await gitApi.push();
      await onRefresh();
      void msgApi.success(res.output || "Push completed");
    } catch (e: unknown) {
      void msgApi.error(String(e));
    } finally {
      setPushing(false);
    }
  }, [onRefresh, msgApi]);

  const handlePull = useCallback(async () => {
    setPulling(true);
    try {
      const res = await gitApi.pull();
      await onRefresh();
      void msgApi.success(res.output || "Pull completed");
    } catch (e: unknown) {
      void msgApi.error(String(e));
    } finally {
      setPulling(false);
    }
  }, [onRefresh, msgApi]);

  const handleFetch = useCallback(async () => {
    setFetching(true);
    try {
      const res = await gitApi.fetch();
      await onRefresh();
      void msgApi.success(res.output || "Fetch completed");
    } catch (e: unknown) {
      void msgApi.error(String(e));
    } finally {
      setFetching(false);
    }
  }, [onRefresh, msgApi]);

  return (
    <>
      <div className={styles.branchBar}>
        <GitBranch size={13} className={styles.branchIcon} />
        <Select
          size="small"
          className={styles.branchSelect}
          value={status.branch}
          onChange={handleCheckout}
          options={localBranches.map((b) => ({
            value: b.name,
            label: b.name,
          }))}
          popupRender={(menu) => (
            <>
              {menu}
              <div
                className={styles.newBranchOption}
                onClick={() => setNewBranchModal(true)}
              >
                <Plus size={12} /> New branch
              </div>
            </>
          )}
        />
        {status.ahead > 0 && (
          <Tag color="blue" className={styles.syncTag}>
            ↑{status.ahead}
          </Tag>
        )}
        {status.behind > 0 && (
          <Tag color="orange" className={styles.syncTag}>
            ↓{status.behind}
          </Tag>
        )}
        <Tooltip title="Push">
          <button
            type="button"
            className={styles.iconBtn}
            disabled={pushing}
            onClick={() => void handlePush()}
          >
            <Upload size={12} className={pushing ? styles.spinning : ""} />
          </button>
        </Tooltip>
        <Tooltip title="Pull">
          <button
            type="button"
            className={styles.iconBtn}
            disabled={pulling}
            onClick={() => void handlePull()}
          >
            <Download size={12} className={pulling ? styles.spinning : ""} />
          </button>
        </Tooltip>
        <Tooltip title="Fetch">
          <button
            type="button"
            className={styles.iconBtn}
            disabled={fetching}
            onClick={() => void handleFetch()}
          >
            <RefreshCw size={12} className={fetching ? styles.spinning : ""} />
          </button>
        </Tooltip>
        <Tooltip title="Refresh">
          <button
            type="button"
            className={styles.iconBtn}
            onClick={() => {
              setLoading(true);
              void onRefresh().finally(() => setLoading(false));
            }}
          >
            <RefreshCw size={12} className={loading ? styles.spinning : ""} />
          </button>
        </Tooltip>
      </div>

      <Modal
        open={newBranchModal}
        title={
          <span>
            <GitMerge size={14} style={{ marginRight: 6 }} />
            New branch
          </span>
        }
        onOk={handleCreateBranch}
        onCancel={() => {
          setNewBranchModal(false);
          setNewBranchName("");
        }}
        okText="Create & Switch"
        width={360}
      >
        <Input
          placeholder="branch-name"
          value={newBranchName}
          onChange={(e: any) => setNewBranchName(e.target.value)}
          onPressEnter={handleCreateBranch}
          autoFocus
        />
      </Modal>
    </>
  );
}
