import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronRightIcon,
  ExternalLinkIcon,
  FileIcon,
  FolderIcon,
  FolderOpenIcon,
  FolderSearchIcon,
  ImageIcon,
  Loader2Icon,
  SaveIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { usePiContextMenu } from "@components/pi-menu";
import { useAgentStore } from "@stores/agent";
import { useT } from "@stores/ui-lang";
import { isProductArtifact } from "../../../shared/artifacts";
import {
  ARTIFACT_KIND_LABEL,
  artifactIcon,
  formatSize,
  kindFromName,
  WEB_KINDS,
} from "./artifact-meta";
import type { ArtifactItem, WorkspaceTreeNode } from "../../../bun/agent-artifacts";

/** 「网页」标记：这一类产出物点开是当页面渲染的，值得单独标出来。 */
function WebBadge() {
  const t = useT();
  return (
    <span
      className="pi-menu-badge"
      style={{
        background: "color-mix(in oklab, var(--ds-warning) 14%, transparent)",
        color: "var(--ds-warning)",
      }}
    >
      {t("agent.panel.webBadge")}
    </span>
  );
}

/** 绝对路径判定：盘符、UNC 或 POSIX 根开头的路径不给次要行，工作区根目录前缀是噪音。 */
const ABSOLUTE_PATH = /^([a-zA-Z]:[\\/]|\\\\|\/)/;

/** 产出物单行：主行只显示文件名（完整路径收进 hover 提示），双击用默认程序打开，右键可定位到资源管理器。 */
function ArtifactRow({ artifact, active }: { artifact: ArtifactItem; active: boolean }) {
  const t = useT();
  const runError = (e: unknown) => useAgentStore.getState().setRunError(String(e));
  const menu = usePiContextMenu([
    {
      type: "item",
      key: "reveal",
      label: t("agent.artifact.reveal"),
      icon: <FolderSearchIcon size={13} aria-hidden />,
      onSelect: () => rpcClient.revealAgentArtifact({ artifactId: artifact.id }).catch(runError),
    },
    {
      type: "item",
      key: "openExternal",
      label: t("agent.artifact.openExternal"),
      icon: <ExternalLinkIcon size={13} aria-hidden />,
      onSelect: () =>
        rpcClient.openAgentArtifactExternal({ artifactId: artifact.id }).catch(runError),
    },
    {
      type: "item",
      key: "saveAs",
      label: t("agent.artifact.saveAs"),
      // 语义是「保存/另存为」，不能用打开文件夹的图标（用户实测分不清）。
      icon: <SaveIcon size={13} aria-hidden />,
      onSelect: () =>
        rpcClient.saveAgentArtifactToFolder({ artifactId: artifact.id }).catch(runError),
    },
  ]);

  const relative = ABSOLUTE_PATH.test(artifact.path) ? "" : artifact.path;
  const lastSep = Math.max(relative.lastIndexOf("/"), relative.lastIndexOf("\\"));
  const subdir = lastSep > 0 ? relative.slice(0, lastSep) : "";

  return (
    <button
      type="button"
      title={artifact.path}
      onClick={() =>
        useAgentStore.getState().setPreview({ source: "artifact", artifactId: artifact.id })
      }
      onDoubleClick={() =>
        rpcClient.openAgentArtifactExternal({ artifactId: artifact.id }).catch(runError)
      }
      onContextMenu={menu.onContextMenu}
      className={`artifact-row${active ? " active" : ""}`}
    >
      <span style={{ flex: "none", color: "var(--ds-text-muted)" }}>
        {artifactIcon(artifact.kind)}
      </span>
      <span style={{ minWidth: 0, flex: 1 }}>
        <span className="artifact-card-name" style={{ display: "block" }}>
          {artifact.title}
        </span>
        <span className="artifact-card-kind">
          {t(ARTIFACT_KIND_LABEL[artifact.kind] ?? artifact.kind)}
          {formatSize(artifact.size) ? ` · ${formatSize(artifact.size)}` : ""}
          {subdir && !subdir.startsWith("..") ? ` · ${subdir}` : ""}
        </span>
      </span>
      {WEB_KINDS.has(artifact.kind) ? <WebBadge /> : null}
      {menu.node}
    </button>
  );
}

/** 产出物列表：本次会话 agent 写出的文件 / 生成的媒体，点开进预览页签。 */
export function ArtifactsTab() {
  const t = useT();
  const artifacts = useAgentStore((s) => s.artifacts);
  const activeTabKey = useAgentStore((s) => {
    const tab = s.panelTabs[s.activeTabIndex];
    return tab?.kind === "artifact" ? `artifact:${tab.artifactId}` : "";
  });
  // 成品（pptx / pdf / 图片…）排前面，agent 写的中间脚本排后面 —— 用户要的是
  // 那份 PPT，不是生成它的 .py；组内保持原顺序（稳定排序，新写的仍在上面附近）。
  const sorted = useMemo(() => {
    return [...artifacts].sort(
      (a, b) => (isProductArtifact(a.title) ? 0 : 1) - (isProductArtifact(b.title) ? 0 : 1),
    );
  }, [artifacts]);

  if (artifacts.length === 0) {
    return (
      <div className="wp-empty">
        <span className="wp-empty-mark">
          <ImageIcon size={18} aria-hidden />
        </span>
        <p className="wp-empty-title">{t("agent.panel.emptyArtifacts")}</p>
      </div>
    );
  }

  return (
    <div className="wp-scroll">
      <div className="artifact-list">
        {sorted.map((artifact) => (
          <ArtifactRow
            key={artifact.id}
            artifact={artifact}
            active={activeTabKey === `artifact:${artifact.id}`}
          />
        ))}
      </div>
    </div>
  );
}

/** 工作区文件树（「文件」页签）。点文件进预览页签；HTML 会当网页打开。 */
function FileTreeNode({
  node,
  depth,
  onPreview,
}: {
  node: WorkspaceTreeNode;
  depth: number;
  onPreview: (node: WorkspaceTreeNode) => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(depth < 1);
  const web = WEB_KINDS.has(kindFromName(node.name));
  // 缩进走 padding-left：每层 12px，叶子节点再多让出一个箭头位，图标才对得齐。
  const indent = 8 + depth * 12;

  if (node.type === "dir") {
    return (
      <div>
        <button
          type="button"
          className="file-row"
          style={{ paddingLeft: `calc(${indent}px * var(--ui-scale))` }}
          onClick={() => setOpen((v) => !v)}
        >
          <ChevronRightIcon size={12} className={`pi-caret${open ? " open" : ""}`} aria-hidden />
          {open ? (
            <FolderOpenIcon
              size={13}
              aria-hidden
              style={{ flex: "none", color: "var(--ds-warning)" }}
            />
          ) : (
            <FolderIcon
              size={13}
              aria-hidden
              style={{ flex: "none", color: "var(--ds-warning)" }}
            />
          )}
          <span className="file-row-name">{node.name}</span>
        </button>
        {open
          ? (node.children ?? []).map((child) => (
              <FileTreeNode key={child.path} node={child} depth={depth + 1} onPreview={onPreview} />
            ))
          : null}
      </div>
    );
  }

  return (
    <button
      type="button"
      className="file-row"
      style={{ paddingLeft: `calc(${indent + 14}px * var(--ui-scale))` }}
      title={web ? t("agent.panel.openAsPage") : node.path}
      onClick={() => onPreview(node)}
    >
      <FileIcon size={12} aria-hidden style={{ flex: "none", color: "var(--ds-text-muted)" }} />
      <span className="file-row-name">{node.name}</span>
      {web ? <WebBadge /> : null}
      <span className="file-row-meta">{formatSize(node.size)}</span>
    </button>
  );
}

export function FilesTab() {
  const t = useT();
  const workspace = useAgentStore((s) => s.workspace);
  const filesQuery = useQuery({
    queryKey: ["agent-workspace-files", workspace],
    queryFn: () => rpcClient.listWorkspaceFiles({ workspace: workspace || undefined }),
  });

  if (filesQuery.isLoading) {
    return (
      <div className="wp-empty">
        <Loader2Icon size={16} className="animate-spin" aria-hidden />
      </div>
    );
  }

  const nodes = filesQuery.data?.nodes ?? [];
  if (nodes.length === 0) {
    return (
      <div className="wp-empty">
        <span className="wp-empty-mark">
          <FolderIcon size={18} aria-hidden />
        </span>
        <p className="wp-empty-title">{t("agent.panel.emptyFiles")}</p>
      </div>
    );
  }

  return (
    <div className="wp-scroll">
      <div className="file-tree">
        {nodes.map((node) => (
          <FileTreeNode
            key={node.path}
            node={node}
            depth={0}
            onPreview={(file) =>
              useAgentStore.getState().setPreview({
                source: "workspace",
                path: file.path,
                name: file.name,
                rootId: filesQuery.data?.rootId ?? "",
              })
            }
          />
        ))}
      </div>
    </div>
  );
}
