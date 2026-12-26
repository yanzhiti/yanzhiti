// Skills 页共享组件：工具徽章、技能卡、SKILL.md 查看器、工具选择弹层、安装进度。
import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  CheckIcon,
  ClockIcon,
  CopyIcon,
  ExternalLinkIcon,
  FolderOpenIcon,
  LinkIcon,
  Loader2Icon,
  BlocksIcon,
  MessageSquareIcon,
  RefreshCwIcon,
  SparklesIcon,
  Trash2Icon,
  XIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@ui/dialog";
import { Markdown } from "@components/markdown";
import { useSkillsStore } from "@stores/skills";
import { useT } from "@stores/ui-lang";
import {
  toolDisplayName,
  type ManagedSkill,
  type SyncStatus,
  type ToolInfo,
} from "@/shared/skills";
import { cn } from "@/mainview/lib/utils";

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "—";
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(2)} GB`;
  if (bytes >= 1e6) return `${(bytes / 1e6).toFixed(1)} MB`;
  return `${Math.round(bytes / 1e3)} KB`;
}

/** 与技能市场分类筛选一致的筛选 chip 样式。 */
export function chipClass(active: boolean): string {
  return cn(
    "shrink-0 rounded-lg px-2.5 py-1 text-[11px] font-medium transition-colors",
    active
      ? "bg-primary text-primary-foreground"
      : "border text-muted-foreground hover:border-muted-foreground/40 hover:text-foreground",
  );
}

const ICON_TONES = [
  "bg-sky-100 text-sky-700 dark:bg-sky-950/50 dark:text-sky-300",
  "bg-violet-100 text-violet-700 dark:bg-violet-950/50 dark:text-violet-300",
  "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300",
  "bg-amber-100 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300",
  "bg-rose-100 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300",
  "bg-indigo-100 text-indigo-700 dark:bg-indigo-950/50 dark:text-indigo-300",
];

/** 市场与我的技能共用：按名称确定性生成首字母图标，避免列表里全是相同的方块。 */
export function SkillIcon({ name }: { name: string }) {
  let hash = 0;
  for (const char of name) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  const tone = ICON_TONES[hash % ICON_TONES.length];
  return (
    <span
      aria-hidden
      className={cn(
        "grid size-9 shrink-0 place-items-center rounded-lg text-sm font-semibold",
        tone,
      )}
    >
      {name.slice(0, 1).toUpperCase()}
    </span>
  );
}

/**
 * 市场与我的技能共用的响应式卡片网格。
 * 最多 4 列：6 列时每张卡只剩约 170px，标题被图标/徽章/按钮挤成首字母。
 */
export function SkillGrid({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
      {children}
    </div>
  );
}

/** 各区顶部固定工具栏：左侧图标 + 标题 + 统计，右侧操作区。 */
export function Toolbar({
  icon,
  title,
  stats,
  children,
}: {
  icon: React.ReactNode;
  title: string;
  stats?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b px-4 py-2.5">
      <div className="flex min-w-0 items-center gap-1.5">
        {icon}
        <span className="truncate text-sm font-semibold">{title}</span>
        {stats && <span className="truncate text-xs text-muted-foreground">{stats}</span>}
      </div>
      <div className="ml-auto flex flex-wrap items-center gap-1.5">{children}</div>
    </div>
  );
}

/** 与 OCR 页 parts 相同样式的分段切换。 */
export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
}: {
  value: T;
  onChange: (v: T) => void;
  options: readonly { value: T; label: string; icon?: React.ReactNode }[];
}) {
  return (
    <div className="flex gap-0.5 rounded-lg border bg-background p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          onClick={() => onChange(o.value)}
          className={cn(
            "flex flex-1 items-center justify-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium transition-colors",
            value === o.value
              ? "bg-primary text-primary-foreground"
              : "text-muted-foreground hover:bg-muted hover:text-foreground",
          )}
        >
          {o.icon}
          <span className="truncate">{o.label}</span>
        </button>
      ))}
    </div>
  );
}

const SYNC_BADGE: Record<SyncStatus, { key: string; cls: string }> = {
  synced: {
    key: "skills.sync.synced",
    cls: "bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-success-strong",
  },
  copied: {
    key: "skills.sync.copied",
    cls: "bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-400",
  },
  outdated: {
    key: "skills.sync.outdated",
    cls: "bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-400",
  },
  missing: { key: "skills.sync.missing", cls: "bg-muted text-muted-foreground line-through" },
  conflict: {
    key: "skills.sync.conflict",
    cls: "bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-error-strong",
  },
  central: {
    key: "skills.sync.central",
    cls: "bg-purple-100 text-purple-700 dark:bg-purple-900/40 dark:text-purple-400",
  },
};

/** 工具 × 同步状态徽章；onClick 提供时整枚可点（切换同步）。 */
export function ToolBadge({
  tool,
  status,
  onClick,
}: {
  tool: string;
  status: SyncStatus;
  onClick?: () => void;
}) {
  const t = useT();
  const badge = SYNC_BADGE[status];
  const content = (
    <>
      <span className="max-w-28 truncate">{toolDisplayName(tool)}</span>
      {status === "synced" && <CheckIcon className="size-3" />}
      {status === "copied" && <CopyIcon className="size-3" />}
      {status === "outdated" && <RefreshCwIcon className="size-3" />}
      {status === "central" && <LinkIcon className="size-3" />}
    </>
  );
  const cls = cn(
    "inline-flex h-5 items-center gap-1 rounded-full px-1.5 text-[10px] font-medium",
    badge.cls,
    onClick && "cursor-pointer hover:opacity-80",
  );
  return onClick ? (
    <button type="button" className={cls} onClick={onClick} title={t(badge.key)}>
      {content}
    </button>
  ) : (
    <span className={cls} title={t(badge.key)}>
      {content}
    </span>
  );
}

/** 工具选择弹层（同步到… / 批量同步）。 */
export function ToolPickerDialog({
  open,
  onOpenChange,
  title,
  tools,
  onSelect,
  busy,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  tools: ToolInfo[];
  onSelect: (tool: string) => void;
  busy?: boolean;
}) {
  const t = useT();
  const [filter, setFilter] = useState("");
  const filtered = tools.filter(
    (x) => x.enabled && !x.isCentral && x.name.toLowerCase().includes(filter.toLowerCase()),
  );
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{t("skills.tools.pickerHint")}</DialogDescription>
        </DialogHeader>
        <input
          className="w-full rounded-md border bg-transparent px-3 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
          placeholder={t("common.search")}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <div className="grid max-h-72 grid-cols-2 gap-1 overflow-y-auto">
          {filtered.map((tool) => (
            <button
              key={tool.key}
              type="button"
              disabled={busy || !tool.installed}
              onClick={() => onSelect(tool.key)}
              className={cn(
                "flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 text-left text-xs transition-colors",
                tool.installed
                  ? "hover:border-muted-foreground/40"
                  : "cursor-not-allowed opacity-40",
              )}
            >
              <span className="min-w-0 flex-1 truncate">{tool.name}</span>
              {tool.installed && <CheckIcon className="size-3 text-muted-foreground/50" />}
            </button>
          ))}
          {filtered.length === 0 && (
            <p className="col-span-2 py-4 text-center text-xs text-muted-foreground">
              {t("common.noResults")}
            </p>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** 安装进度行（市场卡 / 更新按钮共用）。 */
export function InstallState({ ref: installRef }: { ref: string }) {
  const t = useT();
  const progress = useSkillsStore((s) => s.progress[installRef]);
  const cancel = useMutation({
    mutationFn: () => rpcClient.skillsCancelInstall({ ref: installRef }),
  });
  if (!progress) return null;
  if (progress.phase === "done") {
    return (
      <span className="inline-flex items-center gap-1 text-[11px] text-success-intense">
        <CheckIcon className="size-3" />
        {t("skills.install.done")}
      </span>
    );
  }
  if (progress.phase === "error") {
    return (
      <span
        className="inline-flex max-w-56 items-center gap-1 truncate text-[11px] text-destructive"
        title={progress.message}
      >
        <XIcon className="size-3 shrink-0" />
        {progress.message || t("skills.install.failed")}
      </span>
    );
  }
  if (progress.phase === "canceled") {
    return (
      <span className="text-[11px] text-muted-foreground">{t("skills.install.canceled")}</span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
      <Loader2Icon className="size-3 animate-spin" />
      {t(progress.phase === "cloning" ? "skills.install.cloning" : "skills.install.installing")}
      <button
        type="button"
        className="ml-1 inline-flex items-center gap-0.5 text-destructive hover:underline"
        onClick={() => cancel.mutate()}
      >
        <XIcon className="size-3" />
        {t("common.cancel")}
      </button>
    </span>
  );
}

function parseSkillFrontmatter(md: string): {
  frontmatter: Record<string, string>;
  body: string;
} {
  const m = md.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/);
  if (!m?.[1]) return { frontmatter: {}, body: md };
  const fm: Record<string, string> = {};
  for (const line of m[1].split(/\r?\n/)) {
    const idx = line.indexOf(":");
    if (idx > 0) {
      const key = line.slice(0, idx).trim();
      const val = line.slice(idx + 1).trim();
      if (key) fm[key] = val;
    }
  }
  return { frontmatter: fm, body: m[2] ?? "" };
}

function formatCreatedAt(iso: string): string {
  try {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return iso;
  }
}

/** SKILL.md 查看器弹窗（我的技能 / 项目技能共用）。 */
export function SkillDocDialog({
  open,
  onOpenChange,
  fetchDoc,
  title,
  footer,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  fetchDoc: () => Promise<{ markdown: string | null }>;
  title: string;
  footer?: React.ReactNode;
}) {
  const { data, isLoading } = useQuery({
    queryKey: ["skill-doc", title, open],
    queryFn: fetchDoc,
    enabled: open,
    staleTime: 5_000,
  });

  const { frontmatter, body } = useMemo(
    () => parseSkillFrontmatter(data?.markdown ?? ""),
    [data?.markdown],
  );

  const isAuto = frontmatter["auto-generated"] === "true";
  const description = frontmatter["description"];
  const sourceConv = frontmatter["source-conversation-id"];
  const createdAt = frontmatter["created-at"]
    ? formatCreatedAt(frontmatter["created-at"])
    : undefined;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] max-w-2xl overflow-hidden">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 pr-6">
            <span className="truncate">{title}</span>
            {isAuto && (
              <span className="inline-flex h-5 shrink-0 items-center gap-1 rounded-full bg-warning-muted px-2 text-[10px] font-semibold text-warning-emphasis">
                <SparklesIcon className="size-2.5" />
                自动生成
              </span>
            )}
          </DialogTitle>
        </DialogHeader>

        {(description || sourceConv || createdAt) && (
          <div className="flex flex-col gap-1 border-b px-6 pb-3">
            {description && <p className="text-xs text-muted-foreground">{description}</p>}
            <div className="flex flex-wrap gap-3">
              {sourceConv && (
                <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground/80">
                  <MessageSquareIcon className="size-3" />
                  来源会话 <b className="font-medium text-muted-foreground">#{sourceConv}</b>
                </span>
              )}
              {createdAt && (
                <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground/80">
                  <ClockIcon className="size-3" />
                  {createdAt}
                </span>
              )}
            </div>
          </div>
        )}

        <div className="min-h-0 flex-1 overflow-y-auto">
          {isLoading ? (
            <div className="flex justify-center py-10">
              <Loader2Icon className="size-5 animate-spin text-muted-foreground" />
            </div>
          ) : body ? (
            <div className={cn("skill-doc-body px-6 py-3", isAuto && "skill-doc-auto")}>
              <Markdown content={body} />
            </div>
          ) : (
            <p className="py-8 text-center text-xs text-muted-foreground">SKILL.md not found</p>
          )}
        </div>

        {footer && <DialogFooter>{footer}</DialogFooter>}
      </DialogContent>
    </Dialog>
  );
}

/**
 * 我的技能卡片：与市场卡片同一套视觉语言（首字母图标 / 两行简介 / 紧凑操作）。
 * 操作全部保留：多选、查看文档、更新、打开目录、删除、工具同步、标签。
 */
export function SkillCard({
  skill,
  installedToolKeys,
  onOpenDoc,
  onRemoveTool,
  onAddTool,
  onDelete,
  selected,
  onToggleSelect,
  onUpdate,
}: {
  skill: ManagedSkill;
  installedToolKeys: Set<string>;
  onOpenDoc: () => void;
  onRemoveTool: (tool: string) => void;
  onAddTool: () => void;
  onDelete: () => void;
  selected?: boolean;
  onToggleSelect?: () => void;
  onUpdate?: () => void;
}) {
  const t = useT();
  const hasUpdate =
    (skill as ManagedSkill & { availableUpdate?: boolean }).availableUpdate === true;
  const sourceLabel = skill.sourceType === "local" ? t("skills.source.local") : skill.sourceType;
  return (
    <article
      className={cn(
        "group flex min-h-[176px] flex-col rounded-xl border bg-card p-3 transition-colors",
        selected ? "border-primary/60 bg-primary/5" : "hover:border-primary/40",
      )}
    >
      <div className="flex items-start gap-2.5">
        {onToggleSelect && (
          <input
            type="checkbox"
            aria-label={skill.name}
            className="mt-2 size-3.5 shrink-0 accent-primary"
            checked={!!selected}
            onChange={onToggleSelect}
          />
        )}
        <SkillIcon name={skill.name} />
        <div className="min-w-0 flex-1">
          <div className="flex items-start gap-1.5">
            <button
              type="button"
              title={t("skills.my.openDoc")}
              onClick={onOpenDoc}
              className="min-w-0 flex-1 truncate text-left text-[13px] leading-5 font-semibold hover:text-primary"
            >
              {skill.name}
            </button>
            {hasUpdate && (
              <span
                title={t("skills.hasUpdate")}
                className="shrink-0 rounded-md bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:bg-amber-950/50 dark:text-amber-300"
              >
                {t("skills.hasUpdate")}
              </span>
            )}
          </div>
          <p className="mt-0.5 truncate text-[10px] text-muted-foreground" title={skill.id}>
            {sourceLabel} · {skill.id}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-0.5">
          {skill.sourceRef && onUpdate && (
            <button
              type="button"
              title={t("skills.update")}
              aria-label={t("skills.update")}
              onClick={onUpdate}
              className="rounded-md p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <RefreshCwIcon className="size-3.5" />
            </button>
          )}
          <button
            type="button"
            title={t("skills.openFolder")}
            aria-label={t("skills.openFolder")}
            onClick={() =>
              void rpcClient
                .skillsOpenFolder({ path: "central", skillId: skill.id })
                .catch(() => {})
            }
            className="rounded-md p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <FolderOpenIcon className="size-3.5" />
          </button>
          <button
            type="button"
            title={t("skills.delete")}
            aria-label={t("skills.delete")}
            onClick={onDelete}
            className="rounded-md p-1 text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
          >
            <Trash2Icon className="size-3.5" />
          </button>
        </div>
      </div>
      <button
        type="button"
        onClick={onOpenDoc}
        title={t("skills.my.openDoc")}
        className="mt-2 line-clamp-2 min-h-[34px] text-left text-[11px] leading-[1.6] text-muted-foreground transition-colors hover:text-foreground"
      >
        {skill.description || skill.id}
      </button>
      <div className="mt-auto flex flex-wrap items-center gap-1 pt-3">
        {skill.targets
          .filter((x) => installedToolKeys.has(x.tool))
          .map((x) => (
            <ToolBadge
              key={x.tool}
              tool={x.tool}
              status={x.status}
              onClick={x.status === "central" ? undefined : () => onRemoveTool(x.tool)}
            />
          ))}
        <button
          type="button"
          onClick={onAddTool}
          className="inline-flex h-5 items-center gap-0.5 rounded-full border border-dashed px-1.5 text-[10px] text-muted-foreground transition-colors hover:border-muted-foreground/50 hover:text-foreground"
        >
          <BlocksIcon className="size-2.5" />
          {t("skills.syncToMore")}
        </button>
        {skill.tags.map((tag) => (
          <span
            key={tag}
            className="inline-flex h-5 items-center rounded-full bg-muted px-1.5 text-[10px] text-muted-foreground"
          >
            #{tag}
          </span>
        ))}
      </div>
      <InstallState ref={`update:${skill.id}`} />
    </article>
  );
}

export { ExternalLinkIcon };
