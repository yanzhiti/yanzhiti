/**
 * FilePreviewCard — 基于 antd 的开箱即用文件预览卡片（console 专用）。
 * 提供一个「选择文件」按钮 + 本地预览，方便直接挂到页面/抽屉/弹窗里试用。
 *
 * 用法：
 *   import { FilePreviewCard } from "@/components/FilePreview";
 *   <FilePreviewCard title="附件预览" height="70vh" />
 */
import { useRef, useState, type ChangeEvent } from "react";
import { useTranslation } from "react-i18next";
import { Card, Button, Typography } from "antd";
import { UploadOutlined } from "@ant-design/icons";
import { FilePreview } from "./FilePreview";

export interface FilePreviewCardProps {
  title?: string;
  height?: string;
}

export function FilePreviewCard({ title, height = "70vh" }: FilePreviewCardProps) {
  const { t } = useTranslation();
  const [file, setFile] = useState<File | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const onPick = (e: ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (f) setFile(f);
    // 允许重复选择同一文件
    e.target.value = "";
  };

  return (
    <Card
      title={title ?? t("filePreview.title")}
      extra={
        <Button icon={<UploadOutlined />} onClick={() => inputRef.current?.click()}>
          {t("filePreview.pick")}
        </Button>
      }
    >
      <input ref={inputRef} type="file" style={{ display: "none" }} onChange={onPick} />
      {file ? (
        <FilePreview file={file} fileName={file.name} height={height} />
      ) : (
        <Typography.Paragraph type="secondary">{t("filePreview.hint")}</Typography.Paragraph>
      )}
    </Card>
  );
}

export default FilePreviewCard;
