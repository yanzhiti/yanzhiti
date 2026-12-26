/**
 * 挂载文件药丸组件。
 *
 * 在会话输入框上方展示灵动岛拖入的挂载文件，每个药丸带取消按钮可随时移除。
 * 最多显示 6 个药丸，超出折叠为 "+N" 下拉。
 */

import { useState } from "react";
import { XIcon, ChevronDownIcon } from "lucide-react";

import type { IslandMountInfo } from "../../shared/island";

const MAX_PILLS = 6;

const TYPE_ICONS: Record<string, string> = {
  pdf: "📄",
  doc: "📃",
  docx: "📃",
  txt: "📄",
  md: "📝",
  xlsx: "📊",
  xls: "📊",
  csv: "📊",
  png: "🖼",
  jpg: "🖼",
  jpeg: "🖼",
  gif: "🖼",
  webp: "🖼",
  svg: "🖼",
  json: "⚙",
  xml: "⚙",
  yaml: "⚙",
  yml: "⚙",
  ts: "📝",
  tsx: "📝",
  js: "📝",
  jsx: "📝",
  py: "📝",
  go: "📝",
  rs: "📝",
  zip: "📦",
  tar: "📦",
  gz: "📦",
};

function iconFor(type: string): string {
  return TYPE_ICONS[type] ?? "📄";
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes}B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)}KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
}

export type MountPillTagProps = {
  mount: IslandMountInfo;
  onRemove: (mountId: string) => void;
};

function MountPillTag({ mount, onRemove }: MountPillTagProps) {
  return (
    <div className="mount-pill-tag" title={mount.virtualPath}>
      <span className="mount-pill-icon" aria-hidden>
        {iconFor(mount.type)}
      </span>
      <span className="mount-pill-name">{mount.name}</span>
      <span className="mount-pill-size">{formatSize(mount.size)}</span>
      <button
        type="button"
        className="mount-pill-cancel"
        title="移除挂载"
        onClick={(e) => {
          e.stopPropagation();
          onRemove(mount.mountId);
        }}
      >
        <XIcon size={10} aria-hidden />
      </button>
    </div>
  );
}

export type MountPillsBarProps = {
  mounts: IslandMountInfo[];
  onRemove: (mountId: string) => void;
  onClear: () => void;
};

export function MountPillsBar({ mounts, onRemove, onClear }: MountPillsBarProps) {
  const [dropdownOpen, setDropdownOpen] = useState(false);

  if (mounts.length === 0) return null;

  const visible = mounts.slice(0, MAX_PILLS);
  const overflow = mounts.slice(MAX_PILLS);

  return (
    <div className="mount-pills-bar">
      {visible.map((m) => (
        <MountPillTag key={m.mountId} mount={m} onRemove={onRemove} />
      ))}

      {overflow.length > 0 && (
        <div className="mount-pill-overflow-wrap">
          <button
            type="button"
            className="mount-pill-overflow"
            onClick={(e) => {
              e.stopPropagation();
              setDropdownOpen((v) => !v);
            }}
          >
            +{overflow.length}
            <ChevronDownIcon size={10} aria-hidden />
          </button>
          {dropdownOpen && (
            <div className="mount-pill-dropdown">
              {overflow.map((m) => (
                <div key={m.mountId} className="mount-pill-dropdown-item">
                  <span aria-hidden>{iconFor(m.type)}</span>
                  <span className="mount-pill-dropdown-name">{m.name}</span>
                  <button
                    type="button"
                    className="mount-pill-dropdown-cancel"
                    onClick={(e) => {
                      e.stopPropagation();
                      onRemove(m.mountId);
                    }}
                  >
                    <XIcon size={9} aria-hidden />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {mounts.length > 0 && (
        <button
          type="button"
          className="mount-pill-clear-all"
          title="清空所有挂载"
          onClick={onClear}
        >
          清空
        </button>
      )}
    </div>
  );
}
