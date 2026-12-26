import { useState, useRef, useEffect } from "react";
import { Button, Alert } from "@/components/ui";
import { FolderOpen, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { codingProjectApi } from "../../api/modules/codingProject";
import styles from "./index.module.less";

const SKIP_SEGMENTS = new Set([
  "node_modules",
  ".git",
  ".next",
  "dist",
  "build",
  "__pycache__",
  ".cache",
  ".venv",
  "venv",
  ".mypy_cache",
  ".tox",
]);

function shouldSkipPath(path: string): boolean {
  return path.split("/").some((seg) => SKIP_SEGMENTS.has(seg));
}

async function readDirFiltered(
  entry: FileSystemDirectoryEntry,
): Promise<Array<{ path: string; file: File }>> {
  const result: Array<{ path: string; file: File }> = [];
  const reader = entry.createReader();
  const readBatch = (): Promise<FileSystemEntry[]> =>
    new Promise((resolve: any, reject: any) => reader.readEntries(resolve, reject));
  let batch: FileSystemEntry[];
  do {
    batch = await readBatch();
    for (const item of batch) {
      if (shouldSkipPath(item.fullPath)) continue;
      if (item.isFile) {
        const file = await new Promise<File>((resolve: any, reject: any) =>
          (item as FileSystemFileEntry).file(resolve, reject),
        );
        result.push({ path: item.fullPath.replace(/^\//, ""), file });
      } else if (item.isDirectory) {
        const sub = await readDirFiltered(item as FileSystemDirectoryEntry);
        result.push(...sub);
      }
    }
  } while (batch.length > 0);
  return result;
}

type FolderSelection = {
  name: string;
  entries: Array<{ path: string; file: File }>;
};

function LocalPathTab({ onSelect }: { onSelect: (path: string) => void }) {
  const { t } = useTranslation();
  const [localSel, setLocalSel] = useState<FolderSelection | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dirInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const prevent = (e: DragEvent) => e.preventDefault();
    const clear = () => setDragOver(false);
    document.addEventListener("dragover", prevent);
    document.addEventListener("drop", prevent);
    window.addEventListener("dragend", clear);
    window.addEventListener("drop", clear);
    return () => {
      document.removeEventListener("dragover", prevent);
      document.removeEventListener("drop", prevent);
      window.removeEventListener("dragend", clear);
      window.removeEventListener("drop", clear);
    };
  }, []);

  // System folder picker — same hidden input pattern as plugin install modal
  const handleDirPicked = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []).filter(
      (f) => !shouldSkipPath(f.webkitRelativePath),
    );
    if (files.length === 0) return;
    const folderName = files[0].webkitRelativePath.split("/")[0];
    setLocalSel({
      name: folderName,
      entries: files.map((f) => ({ path: f.webkitRelativePath, file: f })),
    });
    e.target.value = "";
  };

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(false);
  };

  const handleDrop = async (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(false);
    const items = Array.from(e.dataTransfer.items);
    if (items.length === 0) return;
    const entry = items[0].webkitGetAsEntry();
    if (!entry?.isDirectory) return;
    try {
      const entries = await readDirFiltered(entry as FileSystemDirectoryEntry);
      setLocalSel({ name: entry.name, entries });
    } catch {
      setError(t("codingMode.dropFailed"));
    }
  };

  const handleImport = async () => {
    if (!localSel) return;
    setLoading(true);
    setError(null);
    try {
      const { default: JSZip } = await import("jszip");
      const zip = new JSZip();
      for (const { path, file } of localSel.entries) {
        zip.file(path, file);
      }
      const blob = await zip.generateAsync({ type: "blob" });
      const zipFile = new File([blob], `${localSel.name}.zip`, {
        type: "application/zip",
      });
      const res = await codingProjectApi.uploadZip(zipFile, localSel.name);
      onSelect(res.path);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Import failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className={styles.tabContent}>
      <Alert
        type="info"
        showIcon
        message={t("codingMode.importCopyDesc")}
        className={styles.alert}
      />
      <input
        ref={dirInputRef}
        type="file"
        // @ts-expect-error webkitdirectory is not in standard HTML typings
        webkitdirectory=""
        multiple
        style={{ display: "none" }}
        onChange={handleDirPicked}
      />

      {localSel ? (
        <>
          <div className={styles.selectionCard}>
            <FolderOpen size={18} />
            <span className={styles.selectionName}>{localSel.name}</span>
            <Button
              type="text"
              size="small"
              icon={<X size={14} />}
              onClick={() => {
                setLocalSel(null);
                setError(null);
              }}
            />
          </div>
          <Alert
            type="warning"
            showIcon
            message={t("codingMode.importCopyNote")}
            className={styles.alert}
          />
          {error && (
            <Alert
              type="error"
              message={error}
              showIcon
              className={styles.alert}
            />
          )}
          <Button
            type="primary"
            block
            loading={loading}
            onClick={() => void handleImport()}
          >
            {loading ? t("codingMode.importing") : t("codingMode.openBtn")}
          </Button>
        </>
      ) : (
        <div
          className={`${styles.dropZone} ${
            dragOver ? styles.dropZoneActive : ""
          }`}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={(e: any) => void handleDrop(e)}
          onClick={() => dirInputRef.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e: any) => e.key === "Enter" && dirInputRef.current?.click()}
        >
          <FolderOpen size={36} strokeWidth={1.2} className={styles.dropIcon} />
          <span className={styles.dropPrimary}>
            {t("codingMode.dropPrimary")}
          </span>
          <span className={styles.dropSecondary}>
            {t("codingMode.dropSecondary")}
          </span>
        </div>
      )}
    </div>
  );
}

export default LocalPathTab;
