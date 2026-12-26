import React from "react";
import styles from "./ui.module.less";

export interface UploadFile {
  uid: string;
  name: string;
  status?: "uploading" | "done" | "error" | "removed";
  url?: string;
  size?: number;
  percent?: number;
  response?: any;
  originFileObj?: File;
}

export interface UploadProps {
  action?: string;
  accept?: string;
  multiple?: boolean;
  disabled?: boolean;
  showUploadList?: boolean;
  listType?: "text" | "picture" | "picture-card";
  fileList?: UploadFile[];
  defaultFileList?: UploadFile[];
  beforeUpload?: (file: File, fileList: File[]) => boolean | Promise<void> | any;
  customRequest?: (options: { file: File; onProgress: (e: any) => void; onSuccess: (b: any) => void; onError: (e: any) => void }) => void;
  onChange?: (info: { file: UploadFile; fileList: UploadFile[] }) => void;
  onRemove?: (file: UploadFile) => void | boolean;
  headers?: Record<string, string>;
  data?: Record<string, any>;
  maxCount?: number;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

let uidCounter = 0;

export const Upload: React.FC<UploadProps> & {
  Dragger: typeof Upload;
} = ({
  accept,
  multiple,
  disabled,
  showUploadList = true,
  listType = "text",
  fileList: fileListProp,
  beforeUpload,
  customRequest,
  onChange,
  onRemove,
  maxCount,
  className,
  style,
  children,
}) => {
  const isControlled = fileListProp !== undefined;
  const [inner, setInner] = React.useState<UploadFile[]>([]);
  const fileList = isControlled ? fileListProp! : inner;
  const inputRef = React.useRef<HTMLInputElement>(null);

  const update = (next: UploadFile[]) => {
    if (!isControlled) setInner(next);
    onChange?.({ file: next[next.length - 1], fileList: next });
  };

  const doUpload = async (files: FileList) => {
    const arr = Array.from(files);
    for (const file of arr) {
      const uid = `rc-upload-${++uidCounter}`;
      const item: UploadFile = { uid, name: file.name, status: "uploading", originFileObj: file };
      const next = [...fileList, item];
      update(next);
      const allow = beforeUpload ? beforeUpload(file, arr) : true;
      if ((allow as any) === false) {
        update(next.map((f) => (f.uid === uid ? { ...f, status: "removed" } : f)));
        continue;
      }
      if (customRequest) {
        customRequest({
          file,
          onProgress: (e: any) => update(next.map((f) => (f.uid === uid ? { ...f, percent: e.percent } : f))),
          onSuccess: (b) => update(next.map((f) => (f.uid === uid ? { ...f, status: "done", response: b } : f))),
          onError: () => update(next.map((f) => (f.uid === uid ? { ...f, status: "error" } : f))),
        });
      } else {
        // 无 customRequest 时本地模拟完成
        update(next.map((f) => (f.uid === uid ? { ...f, status: "done", url: URL.createObjectURL(file) } : f)));
      }
    }
  };

  const handleRemove = (file: UploadFile) => {
    const ok = onRemove ? onRemove(file) : true;
    if (ok !== false) {
      update(fileList.filter((f) => f.uid !== file.uid));
    }
  };

  const tooMany = maxCount != null && fileList.length >= maxCount;

  return (
    <div className={[styles.upload, className ?? ""].join(" ")} style={style}>
      <div
        className={styles.uploadButton}
        onClick={() => !disabled && !tooMany && inputRef.current?.click()}
      >
        {children ?? <span className={styles.uploadDefault}>＋ 上传</span>}
      </div>
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        multiple={multiple}
        style={{ display: "none" }}
        onChange={(e: any) => {
          if (e.target.files) doUpload(e.target.files);
          e.target.value = "";
        }}
      />
      {showUploadList && (
        <ul className={[styles.uploadList, styles[`uploadList${listType[0].toUpperCase()}${listType.slice(1)}`]].join(" ")}>
          {fileList.map((f) => (
            <li key={f.uid} className={styles.uploadListItem}>
              <span className={styles.uploadListItemName}>{f.name}</span>
              {f.status === "uploading" && <span className={styles.uploadListItemPercent}>{f.percent ?? 0}%</span>}
              {f.status === "done" && <span className={styles.uploadListItemDone}>✓</span>}
              {f.status === "error" && <span className={styles.uploadListItemError}>✕</span>}
              <button className={styles.uploadListItemRemove} onClick={() => handleRemove(f)}>✕</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

Upload.Dragger = Upload;
