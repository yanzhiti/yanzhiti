import { Modal } from "@/components/ui";
import { FileDiff } from "lucide-react";
import styles from "../GitPanel.module.less";

export interface DiffFileState {
  path: string;
  staged: boolean;
  diff: string;
  title?: string;
}

export function GitDiff({
  diffFile,
  onClose,
}: {
  diffFile: DiffFileState | null;
  onClose: () => void;
}) {
  return (
    <Modal
      open={!!diffFile}
      title={
        <span>
          <FileDiff size={14} style={{ marginRight: 6 }} />
          {diffFile?.title ?? diffFile?.path}
        </span>
      }
      onCancel={onClose}
      footer={null}
      width="80vw"
      styles={{ body: { padding: 0 } }}
    >
      {diffFile && <UnifiedDiffView diff={diffFile.diff} />}
    </Modal>
  );
}

function UnifiedDiffView({ diff }: { diff: string }) {
  if (!diff.trim()) {
    return <div className={styles.diffEmpty}>No diff available.</div>;
  }
  const lines = diff.split("\n");
  return (
    <pre className={styles.diffViewer}>
      {lines.map((line: any, i: any) => {
        let cls = styles.diffCtx;
        if (line.startsWith("+++") || line.startsWith("---")) {
          cls = styles.diffMeta;
        } else if (line.startsWith("@@")) {
          cls = styles.diffHunk;
        } else if (line.startsWith("+")) {
          cls = styles.diffAdd;
        } else if (line.startsWith("-")) {
          cls = styles.diffDel;
        } else if (line.startsWith("diff ") || line.startsWith("index ")) {
          cls = styles.diffMeta;
        }
        return (
          <div key={i} className={cls}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}
