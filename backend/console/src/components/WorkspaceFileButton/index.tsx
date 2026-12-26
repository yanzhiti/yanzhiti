import { lazy, Suspense, useState } from "react";
import { Tooltip } from "@/components/ui";
import { FolderOpen } from "lucide-react";
import { useTranslation } from "react-i18next";
import styles from "./index.module.less";

// 按需加载：弹窗里的 FileEditor 会引入 remark-gfm → mdast / micromark 一整条
// markdown 渲染链（约 300KB）。静态 import 时它被 Header 一路拖进首屏，
// 而用户可能一整天都不点开这个按钮。
const WorkspaceFileModal = lazy(() => import("../WorkspaceFileModal"));

export default function WorkspaceFileButton() {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);

  return (
    <>
      <Tooltip title={t("workspaceFileModal.btnTooltip")} placement="bottom">
        <button
          type="button"
          className={styles.toggle}
          onClick={() => setOpen(true)}
          aria-label={t("workspaceFileModal.btnTooltip")}
        >
          <span className={styles.icon}>
            <FolderOpen size={14} />
          </span>
        </button>
      </Tooltip>

      {/* 必须是 open 条件渲染：lazy 组件一旦挂载就会发起请求，
          放在 Modal 的 open=false 里照样会把 chunk 拉下来。 */}
      {open ? (
        <Suspense fallback={null}>
          <WorkspaceFileModal open={open} onClose={() => setOpen(false)} />
        </Suspense>
      ) : null}
    </>
  );
}
