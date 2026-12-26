/**
 * ChatFilePreviewModal — 聊天消息里「点击文件卡片」的就地预览弹窗。
 *
 * 背景：ChatPage 的 onFileCardClick 原本只做 openExternalLink（新窗口打开），
 * 用户查看 docx/xlsx/pdf/cad 等附件时必须跳走。这里接入 @/components/FilePreview
 * （OpenFileViewer 封装），点卡片即可在弹窗内预览，并保留「新窗口打开」作为回退。
 *
 * 性能：FilePreview 会拉入 pdfjs-dist 与 18 个格式插件，因此用 React.lazy 拆包，
 * 只在真正打开预览时才加载，不影响 Chat 页首屏体积。
 */
import { lazy, Suspense } from "react";
import { useTranslation } from "react-i18next";
import { Button, Modal } from "@/components/ui";
import { openExternalLink } from "../../../utils/openExternalLink";

const FilePreview = lazy(() =>
  import("@/components/FilePreview").then((m) => ({ default: m.FilePreview })),
);

export interface ChatFilePreviewModalProps {
  open: boolean;
  /** 文件名（用于按扩展名挑选插件） */
  name?: string;
  /** 文件地址；为空时不渲染预览区 */
  url?: string;
  onClose: () => void;
}

export function ChatFilePreviewModal({
  open,
  name,
  url,
  onClose,
}: ChatFilePreviewModalProps) {
  const { t } = useTranslation();

  const footer: React.ReactNode[] = [
    <Button key="close" onClick={onClose}>
      {t("common.close")}
    </Button>,
  ];
  if (url) {
    footer.push(
      <Button key="external" type="primary" onClick={() => openExternalLink(url)}>
        {t("filePreview.openExternal")}
      </Button>,
    );
  }

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={name || t("filePreview.title")}
      width="80vw"
      footer={footer}
      destroyOnClose
    >
      <div style={{ height: "70vh" }}>
        {url ? (
          <Suspense
            fallback={
              <div style={{ padding: 24 }}>{t("filePreview.loading")}</div>
            }
          >
            <FilePreview file={url} fileName={name} height="70vh" />
          </Suspense>
        ) : (
          <div style={{ padding: 24 }}>{t("filePreview.noUrl")}</div>
        )}
      </div>
    </Modal>
  );
}

export default ChatFilePreviewModal;
