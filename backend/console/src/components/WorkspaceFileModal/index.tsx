import { Modal } from "@/components/ui";
import {
  useAgentsData,
  FileListPanel,
  FileEditor,
} from "../../pages/Agent/Workspace/components";
import { useTranslation } from "react-i18next";
import styles from "./index.module.less";

interface WorkspaceFileModalProps {
  open: boolean;
  onClose: () => void;
}

export default function WorkspaceFileModal({
  open,
  onClose,
}: WorkspaceFileModalProps) {
  const { t } = useTranslation();

  const {
    files,
    selectedFile,
    dailyMemories,
    expandedMemory,
    fileContent,
    loading,
    workspacePath,
    hasChanges,
    enabledFiles,
    setFileContent,
    fetchFiles,
    handleFileClick,
    handleDailyMemoryClick,
    handleSave,
    handleReset,
    handleToggleFileEnabled,
    handleReorderFiles,
  } = useAgentsData();

  return (
    <Modal
      open={open}
      title={t("workspaceFileModal.title")}
      onCancel={onClose}
      footer={null}
      width={960}
      centered
      destroyOnHidden
      className={styles.modal}
    >
      <div className={styles.content}>
        <FileListPanel
          files={files}
          selectedFile={selectedFile}
          dailyMemories={dailyMemories}
          expandedMemory={expandedMemory}
          workspacePath={workspacePath}
          enabledFiles={enabledFiles}
          onRefresh={fetchFiles}
          onFileClick={handleFileClick}
          onDailyMemoryClick={handleDailyMemoryClick}
          onToggleEnabled={handleToggleFileEnabled}
          onReorder={handleReorderFiles}
        />

        <FileEditor
          selectedFile={selectedFile}
          fileContent={fileContent}
          loading={loading}
          hasChanges={hasChanges}
          onContentChange={setFileContent}
          onSave={handleSave}
          onReset={handleReset}
        />
      </div>
    </Modal>
  );
}
