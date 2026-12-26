/**
 * ProjectSelectModal
 *
 * Shown when the user first enters Coding Mode (or clicks "Switch Project").
 * Four tabs:
 *   1. Default Workspace  – use the agent's default workspace_dir
 *   2. Clone Repository   – git clone a public URL with SSE progress
 *   3. Open Local Path    – enter an absolute path
 *   4. New Project        – create an empty dir + git init
 */

import { useState } from "react";
import { Modal, Tabs } from "@/components/ui";
import {
  FolderOpen,
  FolderSymlink,
  GitBranch,
  HardDrive,
  PlusCircle,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  codingProjectApi,
  type ProjectListItem,
} from "../../api/modules/codingProject";
import { useProjectDir } from "../../stores/codingModeStore";
import styles from "./index.module.less";
import WorkspaceTab from "./WorkspaceTab";
import CloneTab from "./CloneTab";
import OpenDirTab from "./OpenDirTab";
import LocalPathTab from "./LocalPathTab";
import NewProjectTab from "./NewProjectTab";
import RecentProjects from "./RecentProjects";

interface ProjectSelectModalProps {
  open: boolean;
  onClose: () => void;
  onConfirm: (path: string | null) => void;
}

export default function ProjectSelectModal({
  open,
  onClose,
  onConfirm,
}: ProjectSelectModalProps) {
  const { t } = useTranslation();
  const { setProjectDir } = useProjectDir();
  const [projects, setProjects] = useState<ProjectListItem[]>([]);
  const [activeTab, setActiveTab] = useState("workspace");
  // The agent's default workspace directory (fetched from backend)
  const [workspaceDir, setWorkspaceDir] = useState<string | null>(null);

  const handleOpen = () => {
    codingProjectApi
      .list()
      .then(setProjects)
      .catch(() => undefined);
    // GET returns workspace_dir field alongside the active project
    codingProjectApi
      .get()
      .then((info) => {
        if (info.workspace_dir) setWorkspaceDir(info.workspace_dir);
      })
      .catch(() => undefined);
  };

  const handleConfirm = async (path: string | null) => {
    if (path !== undefined) {
      // For workspace default (path === null), explicitly reset on backend too
      if (path === null) {
        try {
          await codingProjectApi.set(null);
        } catch {
          // ignore – best effort
        }
      }
      setProjectDir(path);
      onConfirm(path);
    }
  };

  const handlePathSelected = async (path: string) => {
    try {
      await codingProjectApi.set(path);
    } catch {
      // best effort
    }
    setProjectDir(path);
    onConfirm(path);
  };

  const handleCloneDone = async (path: string) => {
    // After clone, the server already set the active project; update store.
    setProjectDir(path);
    onConfirm(path);
  };

  const handleLocalDone = (path: string) => {
    setProjectDir(path);
    onConfirm(path);
  };

  const handleNewDone = (path: string) => {
    setProjectDir(path);
    onConfirm(path);
  };

  const tabItems = [
    {
      key: "workspace",
      label: (
        <span className={styles.tabLabel}>
          <HardDrive size={13} />
          {t("codingMode.tabWorkspace")}
        </span>
      ),
      children: (
        <WorkspaceTab
          workspaceDir={workspaceDir}
          onSelect={() => void handleConfirm(null)}
        />
      ),
    },
    {
      key: "clone",
      label: (
        <span className={styles.tabLabel}>
          <GitBranch size={13} />
          {t("codingMode.tabClone")}
        </span>
      ),
      children: <CloneTab onDone={(p) => void handleCloneDone(p)} />,
    },
    {
      key: "opendir",
      label: (
        <span className={styles.tabLabel}>
          <FolderSymlink size={13} />
          {t("codingMode.tabOpenDir")}
        </span>
      ),
      children: <OpenDirTab onSelect={(p) => void handlePathSelected(p)} />,
    },
    {
      key: "local",
      label: (
        <span className={styles.tabLabel}>
          <FolderOpen size={13} />
          {t("codingMode.tabLocal")}
        </span>
      ),
      children: <LocalPathTab onSelect={handleLocalDone} />,
    },
    {
      key: "new",
      label: (
        <span className={styles.tabLabel}>
          <PlusCircle size={13} />
          {t("codingMode.tabNew")}
        </span>
      ),
      children: <NewProjectTab onDone={handleNewDone} />,
    },
  ];

  return (
    <Modal
      open={open}
      title={t("codingMode.selectProject")}
      onCancel={onClose}
      footer={null}
      width={560}
      afterOpenChange={(isOpen) => isOpen && handleOpen()}
      className={styles.modal}
    >
      <p className={styles.desc}>{t("codingMode.selectProjectDesc")}</p>
      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={tabItems}
        size="small"
      />
      <RecentProjects
        projects={projects}
        onSelect={(p) => void handlePathSelected(p)}
      />
    </Modal>
  );
}
