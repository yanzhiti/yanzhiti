// AI生成
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangleIcon,
  CheckIcon,
  ChevronUpIcon,
  FileTextIcon,
  FolderIcon,
  FolderOpenIcon,
  Loader2Icon,
  MessageSquareTextIcon,
  MicIcon,
  PlusIcon,
  SendHorizontalIcon,
  SquareIcon,
  WrenchIcon,
  XIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { findScrollParent, formatQuote, highlightQuotedText, quotePreview, type QuoteEntry } from "@lib/selection-quote";
import { useMicRecorder } from "@hooks/use-mic-recorder";
import { mergeDictationText } from "./dictation";
import {
  parseWorkspaceRecents,
  sameWorkspace,
  withRecentWorkspace,
  workspaceLabel,
} from "@lib/workspace";
import { useChatStore } from "@stores/chat";
import { useAgentStore } from "@stores/agent";
import { useVipStore } from "@stores/vip";
import { useT, useUILang } from "@stores/ui-lang";
import { PiTip } from "./pi-tip";
import { activateNewSession } from "./new-session";
import {
  ContextInspector,
  KnowledgeChip,
  ModeChip,
  ModelThinkingPicker,
  PermissionChip,
  ProGuideChip,
  RouterChip,
  useApprovalMode,
  useDismiss,
} from "./composer-controls";
import {
  ComposerSuggestions,
  SLASH_COMMANDS,
  type SlashCommandId,
  type MentionItem,
} from "./composer-suggestions";
import { AgentQueuePanel } from "./queue-panel";
import { AgentPlanCard } from "./plan-card";
import { AgentApprovalDock } from "./approval-dock";
import { AgentPlanTasksPanel } from "./plan-tasks-panel";
import { AgentGoalPanel } from "./goal-panel";
import { AgentTodoPanel } from "./todo-panel";
import { SessionStatusPanel } from "./session-status-panel";
import { MountPillsBar } from "@components/mount-pill-tag";
import type { AgentMode } from "../../../bun/agent";
import type { IslandMountInfo } from "../../../shared/island";

type Attachment = { ref: string; url: string };
type FileAttachment = { name: string; content: string };

const IMAGE_EXTS = ["png", "jpg", "jpeg", "webp", "gif", "bmp"];

const MIME_TO_EXT: Record<string, string> = {
  "image/png": "png",
  "image/jpeg": "jpg",
  "image/webp": "webp",
  "image/gif": "gif",
  "image/bmp": "bmp",
};

function imageExtFromFile(file: File): string {
  const nameExt = file.name.split(".").pop()?.toLowerCase();
  if (nameExt && IMAGE_EXTS.includes(nameExt)) return `.${nameExt}`;
  const mimeExt = MIME_TO_EXT[file.type];
  if (mimeExt) return `.${mimeExt}`;
  return "";
}

function fileExtFromName(name: string): string {
  return name.split(".").pop()?.toLowerCase() ?? "";
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = reader.result as string;
      resolve(result.split(",")[1] ?? "");
    };
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

/**
 * 撤掉乐观插入、但后端没有落库的用户气泡（发送被拒时调用）。
 * `mergeServerMessages` 有意"不丢本地独有的消息"（流式期间重取不能抹掉正在
 * 生成的正文），所以被拒收的假气泡不会被合并逻辑清走 —— 必须在失败分支里显式撤掉，
 * 否则用户以为发出去了，Agent 却从没读到，刷新后它又凭空消失。
 */
function discardOptimisticMessage(id: number) {
  const store = useChatStore.getState();
  store.setActiveMessages(store.activeMessages.filter((m) => m.id !== id));
}
const TEXT_EXTS =
  "txt,md,markdown,json,csv,tsv,log,xml,yml,yaml,html,htm,js,jsx,ts,tsx,mjs,cjs,css,scss,less,py,rb,rs,go,java,kt,swift,c,h,cpp,hpp,cs,php,sh,bash,zsh,toml,ini,cfg,conf,sql,vue,svelte,graphql,proto";
const TEXT_EXTS_SET = new Set(TEXT_EXTS.split(","));
/** 文档类附件（粘贴/拖拽路径）：与「+」按钮的后端 stageChatFiles 支持范围保持一致。 */
const DOC_EXTS_SET = new Set(["pdf", "docx", "xlsx", "pptx"]);

/**
 * 工作区选择：输入框左上角外侧的 chip，点开向上弹面板（搜索 + 最近 + 打开文件夹）。
 *
 * **换工作区 = 换会话**：工作区是会话级属性（`conversations.workspace`），一条会话里
 * 前半程在 A 目录、后半程在 B 目录，历史里读过的文件与改过的路径会串起来，模型接着
 * 那些内容干活就会乱。所以这里不"改挂"当前会话，而是在目标目录里开一条新会话并切过去，
 * 原会话留在原来的工作区；只有当前会话还是空白（一条消息都没有）时才就地改挂 ——
 * 那种情况下没有历史可串，也就没理由再攒下一条"新任务"。
 *
 * 打开文件夹的对话框也走同一条路：选完目录 = 在那里面开一条新会话。
 */
export function WorkspacePicker({ conversationId }: { conversationId: number }) {
  const t = useT();
  const queryClient = useQueryClient();
  const workspace = useAgentStore((s) => s.workspace);
  const isDefault = useAgentStore((s) => s.workspaceIsDefault);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [browsing, setBrowsing] = useState(false);

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const defaultWorkspaceQuery = useQuery({
    queryKey: ["agent-workspace"],
    queryFn: () => rpcClient.getAgentWorkspace(undefined),
  });
  const defaultWorkspace = defaultWorkspaceQuery.data?.workspace ?? "";

  // 当前会话聊过没有：与 AgentConversation 共用同一份查询（同 key，不会多打一次 RPC）。
  const convQuery = useQuery({
    queryKey: ["conversation", conversationId],
    queryFn: () => rpcClient.getConversation({ id: conversationId }),
  });
  // 没取回来时按"有内容"处理：宁可多开一条会话，也不要把可能是别人的历史搬过去。
  const currentEmpty = convQuery.data ? (convQuery.data.messages?.length ?? 0) === 0 : false;

  const recents = useMemo(
    () => parseWorkspaceRecents(settingsData?.settings?.AGENT_WORKSPACES),
    [settingsData],
  );

  const keyword = query.trim().toLowerCase();
  const visible = recents.filter(
    (p) =>
      !keyword ||
      workspaceLabel(p).toLowerCase().includes(keyword) ||
      p.toLowerCase().includes(keyword),
  );

  /** 记住最近工作区：与侧栏的「打开工作区」共用一份设置，两边互相看得见。 */
  const rememberWorkspace = async (path: string) => {
    const next = withRecentWorkspace(recents, path);
    await rpcClient.updateSettings({ settings: { AGENT_WORKSPACES: JSON.stringify(next) } });
  };

  const applyMutation = useMutation({
    mutationFn: async (path: string) => {
      // 选「默认工作区」= 跟随全局设置（写 null），而不是把当时的默认路径钉死：
      // 否则以后改全局默认，这个老会话不会跟着走。
      const followsGlobal = !path || path === defaultWorkspace;
      const target = followsGlobal ? null : path;
      // 已经在这个工作区里了：关掉菜单即可，既不新建也不改动。
      if (followsGlobal ? isDefault : sameWorkspace(path, workspace))
        return { kind: "unchanged" } as const;

      if (target) await rememberWorkspace(target);

      if (!currentEmpty) {
        const { session } = await rpcClient.createAgentSession(target ? { workspace: target } : {});
        return { kind: "new-session", session } as const;
      }
      const result = await rpcClient.setAgentSessionWorkspace({
        conversationId,
        workspace: target,
      });
      return { kind: "rebound", workspace: result.workspace, followsGlobal } as const;
    },
    onSuccess: (result) => {
      if (result.kind === "new-session") {
        activateNewSession(queryClient, result.session, defaultWorkspace);
      } else if (result.kind === "rebound") {
        useAgentStore.getState().setWorkspace(result.workspace);
        useAgentStore.getState().setWorkspaceIsDefault(result.followsGlobal);
        queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] });
        queryClient.invalidateQueries({ queryKey: ["agent-sessions"] });
      }
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      setOpen(false);
      setQuery("");
    },
  });

  const openFolder = async () => {
    setBrowsing(true);
    try {
      const { path } = await rpcClient.openDirectoryDialog(undefined);
      if (path) applyMutation.mutate(path);
    } finally {
      setBrowsing(false);
    }
  };

  return (
    <div className="composer-workspace" style={{ position: "relative" }}>
      <button
        type="button"
        className="composer-ws-chip"
        aria-haspopup="menu"
        aria-expanded={open}
        title={workspace}
        onClick={() => setOpen((v) => !v)}
      >
        <FolderIcon size={12} aria-hidden />
        <span className="composer-ws-name">
          {workspace ? workspaceLabel(workspace) : t("agent.noWorkspace")}
        </span>
        {isDefault ? <span className="composer-ws-badge">{t("agent.defaultBadge")}</span> : null}
        <ChevronUpIcon size={12} aria-hidden />
      </button>

      {open ? (
        <>
          <div className="fixed inset-0 z-40" onClick={() => setOpen(false)} />
          <div
            className="pi-menu"
            style={{
              left: 0,
              bottom: "calc(100% + 6px * var(--ui-scale))",
              width: "min(calc(320px * var(--ui-scale)), calc(100vw - 24px))",
            }}
          >
            <label className="pi-menu-search">
              <FolderIcon size={13} aria-hidden />
              <input
                autoFocus
                value={query}
                placeholder={t("agent.searchWorkspace")}
                aria-label={t("agent.searchWorkspace")}
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
            <div className="pi-menu-scroll" style={{ maxHeight: "calc(256px * var(--ui-scale))" }}>
              <button
                type="button"
                className={`pi-menu-item${isDefault ? " active" : ""}`}
                onClick={() => applyMutation.mutate(defaultWorkspace)}
              >
                <FolderIcon size={14} aria-hidden style={{ flex: "none" }} />
                <span
                  style={{
                    minWidth: 0,
                    flex: 1,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {defaultWorkspace
                    ? workspaceLabel(defaultWorkspace)
                    : t("agent.defaultWorkspace")}
                  <span
                    className="composer-ws-badge"
                    style={{ marginLeft: "calc(6px * var(--ui-scale))" }}
                  >
                    {t("agent.defaultBadge")}
                  </span>
                </span>
                {isDefault ? <CheckIcon size={13} className="pi-menu-check" /> : null}
              </button>

              {visible.map((p) => {
                const active = !isDefault && sameWorkspace(p, workspace);
                return (
                  <button
                    key={p}
                    type="button"
                    className={`pi-menu-item${active ? " active" : ""}`}
                    title={p}
                    onClick={() => applyMutation.mutate(p)}
                  >
                    <FolderIcon size={14} aria-hidden style={{ flex: "none" }} />
                    <span
                      style={{
                        minWidth: 0,
                        flex: 1,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {workspaceLabel(p)}
                    </span>
                    {active ? <CheckIcon size={13} className="pi-menu-check" /> : null}
                  </button>
                );
              })}

              {visible.length === 0 ? (
                <p className="pi-menu-empty">{t("agent.noRecentWorkspace")}</p>
              ) : null}
            </div>
            <div className="pi-menu-sep" />
            <button
              type="button"
              className="pi-menu-item"
              disabled={browsing}
              onClick={() => void openFolder()}
            >
              {browsing ? (
                <Loader2Icon
                  size={14}
                  className="animate-spin"
                  aria-hidden
                  style={{ flex: "none" }}
                />
              ) : (
                <FolderOpenIcon size={14} aria-hidden style={{ flex: "none" }} />
              )}
              {t("agent.openFolder")}
            </button>
            {/* 换目录 = 开新会话，这条不写出来就会被当成"把当前会话搬过去" */}
            <p className="pi-menu-heading">{t("agent.workspaceSwitchHint")}</p>
          </div>
        </>
      ) : null}
    </div>
  );
}

/** 工具中文名与一句话备注。en 语言直接用主进程返回的英文 label / description 原文；未收录的工具（MCP / 记忆等动态接入的）落进「扩展工具」组。 */
const TOOL_ZH: Record<string, { zh: string; note: string }> = {
  read_file: { zh: "读文件", note: "读取工作区文本文件，带行号返回" },
  list_dir: { zh: "列目录", note: "列出文件和目录，目录带 / 后缀" },
  glob: { zh: "找文件", note: "按 glob 模式（如 **/*.ts）匹配路径" },
  grep: { zh: "搜内容", note: "正则搜索文件内容，返回 文件:行号" },
  view_image: { zh: "看图片", note: "读取图片附加到对话（截图/图表/生成图）" },
  write_file: { zh: "写文件", note: "在工作区创建或覆盖文件，自动建父目录" },
  edit_file: { zh: "编辑文件", note: "精确替换文件内字符串，支持全部替换" },
  apply_patch: { zh: "应用补丁", note: "一次应用多文件补丁，原子生效" },
  delete_file: { zh: "删除文件", note: "移入可恢复回收站，可从设置还原" },
  ui_render: { zh: "生成界面", note: "写 HTML 注册为界面工件，展示在工件面板" },
  bash: { zh: "运行命令", note: "在工作区执行 shell 命令（构建/测试/git）" },
  verify: { zh: "项目验证", note: "自动检测技术栈，跑 lint/类型检查/测试" },
  request_permissions: { zh: "申请权限", note: "请求访问工作区之外的路径" },
  web_search: { zh: "网络搜索", note: "搜索网络获取最新信息，返回标题/链接/摘要" },
  web_fetch: { zh: "抓取网页", note: "抓取 URL 正文（去 HTML），常配合搜索" },
  knowledge_search: { zh: "知识库搜索", note: "搜索本地知识库（文档/笔记/网页）" },
  todo_write: { zh: "任务清单", note: "创建/更新任务列表，让用户看到进度" },
  ask_user: { zh: "询问用户", note: "有歧义时向用户提问，支持选项和自定义回答" },
  task: { zh: "委派子代理", note: "把子任务交给独立上下文的子代理执行" },
  goal: { zh: "目标管理", note: "Goal 模式：设定/查看/完成目标" },
  write_plan: { zh: "写计划", note: "把实施计划写入计划文件并展示给用户" },
  search_history: { zh: "搜对话历史", note: "搜索被压缩掉的早期对话内容" },
  checkpoint: { zh: "检查点", note: "大规模探索前打标记" },
  rewind: { zh: "回退压缩", note: "结束探索，丢弃中间读取、只保留结论报告" },
  get_context_remaining: { zh: "剩余上下文", note: "报告上下文窗口剩余可用空间" },
  think: { zh: "思考", note: "私有草稿，规划思路不污染可见回复" },
  read_skill: { zh: "读技能", note: "读取已安装 Skill 的指令文件" },
  write_skill: { zh: "写技能", note: "修正技能中的过时步骤（自动备份 .bak）" },
  create_skill: { zh: "创建技能", note: "从零新建技能，保存后立即可用" },
  skill_feedback: { zh: "技能反馈", note: "上报技能使用结果，累积质量分" },
  inspect_prompt: { zh: "查看系统提示", note: "查看自己当前生效的指令/约束/技能" },
  list_tools: { zh: "列出工具", note: "列出当前模式下可用的全部工具" },
  media_search: { zh: "搜素材库", note: "检索已生成的图片/语音/视频，拿到 ref 供复用" },
  media_export: { zh: "导出素材", note: "把素材库文件复制进工作区，供相对路径引用" },
  generate_image: { zh: "生成图片", note: "用已配置后端出图；缺配置时弹窗询问，取消后勿重试" },
  generate_speech: { zh: "合成语音", note: "文本转语音（本地引擎 → 三方 → Edge 按序尝试）" },
  generate_video: { zh: "生成视频", note: "MiniMax/Seedance 云端或本地 ComfyUI 生成" },
  image_edit: { zh: "编辑图片", note: "用图像后端修改或重绘已有图片" },
  memory_search: { zh: "搜记忆", note: "按关键词或语义检索跨会话共享的长期记忆" },
  memory_save: { zh: "存记忆", note: "记住稳定可复用的事实/偏好/经验，自动判重合并" },
  memory_forget: { zh: "忘掉记忆", note: "删除错误/过时/用户要求遗忘的记忆" },
  browser_control: { zh: "浏览器控制", note: "导航网页、点击、输入、上传、截图等页面操作" },
  desktop: { zh: "桌面操作", note: "控制系统桌面的自动化操作" },
  clipboard: { zh: "剪贴板", note: "读写系统剪贴板内容" },
  file_download: { zh: "下载文件", note: "从 URL 下载文件到本地" },
  file_compress: { zh: "压缩解压", note: "打包压缩或解压文件" },
};

/** 工具分组：组内顺序即展示顺序；某模式下不存在的工具自动跳过。MCP 等未收录工具落「扩展工具」兜底组。 */
const TOOL_GROUPS: { id: string; zh: string; en: string; tools: string[] }[] = [
  {
    id: "files",
    zh: "文件与代码",
    en: "Files & code",
    tools: ["read_file", "list_dir", "glob", "grep", "view_image"],
  },
  {
    id: "write",
    zh: "编辑与写入",
    en: "Edit & write",
    tools: ["write_file", "edit_file", "apply_patch", "delete_file", "ui_render"],
  },
  {
    id: "shell",
    zh: "命令与验证",
    en: "Shell & verify",
    tools: ["bash", "verify", "request_permissions"],
  },
  {
    id: "media",
    zh: "媒体生成",
    en: "Media",
    tools: [
      "media_search",
      "media_export",
      "generate_image",
      "generate_speech",
      "generate_video",
      "image_edit",
    ],
  },
  {
    id: "web",
    zh: "网络与知识",
    en: "Web & knowledge",
    tools: ["web_search", "web_fetch", "knowledge_search"],
  },
  {
    id: "memory",
    zh: "长期记忆",
    en: "Memory",
    tools: ["memory_search", "memory_save", "memory_forget"],
  },
  {
    id: "device",
    zh: "设备扩展",
    en: "Device",
    tools: ["browser_control", "desktop", "clipboard", "file_download", "file_compress"],
  },
  {
    id: "tasks",
    zh: "任务与协作",
    en: "Tasks & collab",
    tools: ["todo_write", "ask_user", "task", "goal", "write_plan"],
  },
  {
    id: "context",
    zh: "上下文管理",
    en: "Context",
    tools: ["search_history", "checkpoint", "rewind", "get_context_remaining", "think"],
  },
  {
    id: "skills",
    zh: "技能与自省",
    en: "Skills & introspect",
    tools: [
      "read_skill",
      "write_skill",
      "create_skill",
      "skill_feedback",
      "inspect_prompt",
      "list_tools",
    ],
  },
];

type ToolEntry = { name: string; label: string; description: string; gated: boolean };

/** 动态工具（MCP 等）的描述是整段英文文档，取第一句作备注，全文挂 title。 */
function firstSentence(text: string): string {
  const line = text.split("\n", 1)[0] ?? text;
  const cut = line.search(/(?<=\S)\.(?=\s|$)/);
  if (cut > 20) return line.slice(0, cut + 1).trim();
  return line.trim();
}

/** 可用工具清单：按功能分组展示在输入框上方，收起时不占地方。 */
function ToolsPanel({ panelRef }: { panelRef?: React.Ref<HTMLDivElement> }) {
  const t = useT();
  const isZh = useUILang((s) => s.lang === "zh");
  const mode = useAgentStore((s) => s.mode);
  const { data } = useQuery({
    queryKey: ["agent-tools", mode],
    queryFn: () => rpcClient.listAgentTools({ mode }),
  });
  const tools = (data?.tools ?? []) as ToolEntry[];
  const byName = new Map(tools.map((tool) => [tool.name, tool]));
  const groups = TOOL_GROUPS.map((group) => ({
    ...group,
    items: group.tools.flatMap((name) => {
      const tool = byName.get(name);
      return tool ? [tool] : [];
    }),
  })).filter((group) => group.items.length > 0);
  const shown = new Set<string>();
  for (const group of groups) for (const tool of group.items) shown.add(tool.name);
  const extra = tools.filter((tool) => !shown.has(tool.name));
  const gatedCount = tools.filter((tool) => tool.gated).length;

  const renderRow = (tool: ToolEntry) => {
    const zh = TOOL_ZH[tool.name];
    const name = isZh && zh ? zh.zh : tool.label;
    const note = isZh && zh ? zh.note : firstSentence(tool.description);
    const noteTitle = isZh && zh ? zh.note : tool.description;
    return (
      <div key={tool.name} className="composer-panel-row">
        <span className="composer-tool-name" title={name}>
          {name}
          {tool.gated ? (
            <span className="composer-tool-gated">{isZh ? "需授权" : "gated"}</span>
          ) : null}
        </span>
        <span className="composer-panel-desc" title={noteTitle}>
          {note}
        </span>
      </div>
    );
  };

  return (
    <div className="composer-panel" ref={panelRef}>
      <div className="composer-panel-title">
        <WrenchIcon size={13} aria-hidden />
        {t("agent.tools")}
        <span className="tool-group-count">{tools.length}</span>
        {gatedCount > 0 ? (
          <span className="composer-tool-gated-hint">
            {isZh ? `需授权 ${gatedCount}` : `${gatedCount} gated`}
          </span>
        ) : null}
      </div>
      <div className="composer-tool-body">
        {groups.map((group) => (
          <div key={group.id} className="composer-tool-group">
            <div className="composer-tool-group-title">{isZh ? group.zh : group.en}</div>
            {group.items.map(renderRow)}
          </div>
        ))}
        {extra.length > 0 ? (
          <div className="composer-tool-group">
            <div className="composer-tool-group-title">{isZh ? "扩展工具" : "Extra tools"}</div>
            {extra.map(renderRow)}
          </div>
        ) : null}
        {tools.length === 0 ? <p className="pi-menu-empty">{t("agent.noTools")}</p> : null}
      </div>
    </div>
  );
}

/**
 * 运行出错横幅：钉在输入区上方，直到用户点 × / 重发 / 切会话。
 * 不自动消失 —— 限流原因、连接失败这些线索要留给用户慢慢看。
 * 原先与「Agent 正在工作中」横幅挤在同一个组件里；横幅移除后单独保留错误提示，
 * 免得整块删掉把失败原因一起带走。
 */
function AgentErrorBanner() {
  const t = useT();
  const runError = useAgentStore((s) => s.runError);
  const setRunError = useAgentStore((s) => s.setRunError);
  if (!runError) return null;
  return (
    <div className="agent-error-banner" role="alert">
      <AlertTriangleIcon size={15} aria-hidden />
      <span className="agent-error-text">{runError}</span>
      <button
        type="button"
        className="agent-error-close"
        title={t("agent.dismiss")}
        onClick={() => setRunError(null)}
      >
        <XIcon size={13} aria-hidden />
      </button>
    </div>
  );
}

/**
 * chat 模式的升级建议条：后端规则检测到"这问题可能要检索 / 工具"时显示。
 *
 * 放在输入框上方、错误横幅之下：它不是错误（不该红），也不是进行时状态
 * （不该转圈 —— 运行中状态只在消息流里显示）。视觉上刻意做"明显但不刺眼"：warning tint 底 + 工具图标 +
 * 加粗标题 + 实心切换键 —— 用户在 chat 模式里说了句"运行测试脚本"这种智能体
 * 活儿时，这条建议必须一眼被看到（否则等于没提示）。仍保留 × 关闭：
 * 有些话就是想纯聊，检测错了很正常。切到 agent 模式后自动消失。
 */
function ChatUpgradeHintBar({ conversationId, mode }: { conversationId: number; mode: AgentMode }) {
  const t = useT();
  const queryClient = useQueryClient();
  const upgradeHint = useAgentStore((s) => s.upgradeHint);

  // 非 chat 模式（用户已手动切走）或别的会话的建议：清掉，不留残影。
  useEffect(() => {
    if (mode !== "chat" && upgradeHint) {
      useAgentStore.getState().setUpgradeHint(null);
    }
  }, [mode, upgradeHint]);

  if (mode !== "chat" || !upgradeHint || upgradeHint.conversationId !== conversationId) return null;

  const text =
    upgradeHint.hint === "kb_search" ? t("agent.upgradeHint.kb") : t("agent.upgradeHint.tools");
  return (
    <div
      className="composer-panel"
      role="status"
      style={{
        display: "flex",
        alignItems: "center",
        gap: "calc(10px * var(--ui-scale))",
        padding: "calc(8px * var(--ui-scale)) calc(12px * var(--ui-scale))",
        background: "color-mix(in oklab, var(--ds-warning) 9%, var(--ds-bg))",
        border: "1px solid color-mix(in oklab, var(--ds-warning) 45%, transparent)",
      }}
    >
      <span
        aria-hidden
        style={{
          flex: "none",
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          width: "calc(24px * var(--ui-scale))",
          height: "calc(24px * var(--ui-scale))",
          borderRadius: 999,
          background: "color-mix(in oklab, var(--ds-warning) 18%, transparent)",
          color: "var(--ds-warning)",
        }}
      >
        <WrenchIcon size={13} />
      </span>
      <span style={{ minWidth: 0, flex: 1, lineHeight: 1.45 }}>
        <span
          style={{ display: "block", fontWeight: 600, fontSize: "calc(12.5px * var(--ui-scale))" }}
        >
          {t("agent.upgradeHint.title")}
        </span>
        <span
          style={{
            display: "block",
            color: "var(--ds-text-muted)",
            fontSize: "calc(12px * var(--ui-scale))",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {text}
        </span>
      </span>
      <button
        type="button"
        className="composer-chip composer-chip-file"
        style={{
          flex: "none",
          cursor: "pointer",
          background: "var(--ds-warning)",
          color: "white",
          borderColor: "transparent",
          fontWeight: 600,
        }}
        onClick={() => {
          useAgentStore.getState().setMode("agent");
          void rpcClient
            .updateSettings({ settings: { AGENT_MODE: "agent" } })
            .then(() => {
              queryClient.invalidateQueries({ queryKey: ["settings"] });
              queryClient.invalidateQueries({ queryKey: ["agent-tools", "agent"] });
            })
            .catch(() => {
              useAgentStore.getState().setModelNotice(t("chat.modelSwitchFailed"));
            });
          useAgentStore.getState().setUpgradeHint(null);
        }}
      >
        {t("agent.upgradeHint.switch")}
      </button>
      <button
        type="button"
        className="composer-chip-x"
        title={t("agent.dismiss")}
        onClick={() => useAgentStore.getState().setUpgradeHint(null)}
      >
        <XIcon size={11} aria-hidden />
      </button>
    </div>
  );
}

/**
 * Agent 输入区。
 *
 * 结构对齐参考实现：一个圆角大面板（无描边、靠投影抬起），上半是输入框、下半是
 * 工具条；工具条左边是「加附件 / 目标模式 / 工具授权」，右边是「上下文占用 /
 * 模型与推理等级 / 发送」。所有会改「这一轮怎么跑」的开关都在这里，用户不必为了
 * 换授权模式去翻设置页。
 */
export function AgentComposer({
  conversationId,
  mode,
  scrollToOffset,
}: {
  conversationId: number;
  mode: AgentMode;
  /**
   * 会话滚动容器的守卫跳转（AgentConversation 的 useSmartFollow 提供，可选）。
   * 引用 chip 双击定位的最终平滑滚动走它：飞行注册进守卫窗口 + 显式松开跟随，
   * 流式输出不会把视口拽回底部（不走守卫的话，贴底 + 流式时 ResizeObserver
   * 会在飞行途中 pin 回底部）。不传（测试 / 其他挂载点）回退裸 scrollTo。
   */
  scrollToOffset?: (top: number) => void;
}) {
  const t = useT();
  const queryClient = useQueryClient();
  const activeMessages = useChatStore((s) => s.activeMessages);
  const streaming = useChatStore((s) => s.streaming);
  const running = useAgentStore((s) => s.running);
  const workspace = useAgentStore((s) => s.workspace);
  const compactNotice = useAgentStore((s) => s.compactNotice);
  const modelNotice = useAgentStore((s) => s.modelNotice);
  const { mode: approvalMode } = useApprovalMode();

  const mountsQuery = useQuery({
    queryKey: ["mounts"],
    queryFn: () => rpcClient.listMounts(undefined),
  });
  const mounts: IslandMountInfo[] = mountsQuery.data?.mounts ?? [];

  const [input, setInput] = useState(() => useChatStore.getState().getDraft(conversationId) ?? "");
  const latestInput = useRef(input);
  latestInput.current = input;
  const [showTools, setShowTools] = useState(false);
  // 工具面板打开后点外部 / 按 Esc 收起（与路由加速等下拉菜单同一套交互）。
  // 面板在卡片区、扳手按钮在工具条，两者分离：把按钮 ref 作为豁免传进去，
  // 否则点按钮会先被 useDismiss 关掉、再被 onClick 反向打开，按钮就点不动了。
  const toolsBtnRef = useRef<HTMLButtonElement>(null);
  const closeTools = useCallback(() => setShowTools(false), []);
  const toolsInsideRefs = useMemo(() => [toolsBtnRef], []);
  const toolsPanelRef = useDismiss(showTools, closeTools, toolsInsideRefs);
  const [showStatus, setShowStatus] = useState(false);
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [fileAttachments, setFileAttachments] = useState<FileAttachment[]>([]);
  // 划词引用 chips：pendingQuote 注入的引用在这里排成胶囊行，发送时才拼进正文。
  // 与 input / 草稿完全分离 —— 引用不写进输入框文字，也不进会话草稿。
  const [quotes, setQuotes] = useState<QuoteEntry[]>([]);
  const [inputFocused, setInputFocused] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  // 输入历史：本会话发过的非空消息（↑/↓ 召回，见 onKeyDown）。ref 不触发重渲染。
  const promptHistoryRef = useRef<string[]>([]);
  /** 历史游标：-1 = 回到空输入（当前草稿位），0..n-1 = 停在某条历史消息上。 */
  const histIdxRef = useRef(-1);
  /** 发送成功进入发送流程即记录（去重相邻重复），游标归位到最新。 */
  const recordPromptHistory = (content: string) => {
    const hist = promptHistoryRef.current;
    if (hist[hist.length - 1] !== content) hist.push(content);
    histIdxRef.current = -1;
  };

  // 进入会话就把输入焦点交给 textarea：原生插入符只在 focused 且窗口活动时闪烁，
  // 只靠用户"先点一下试试"会让人分不清是没聚焦还是 Agent 卡死。
  // 但不抢已有焦点：挂载瞬间若有弹窗/其他输入框在前台（activeElement 非 body），
  // 保持现状不打扰 —— 用户点输入框区域时 onPointerDown 仍会补聚焦。
  useEffect(() => {
    const active = document.activeElement;
    if (active && active !== document.body) return;
    textareaRef.current?.focus();
  }, []);

  // ---- 语音输入（听写）----
  // 交互参考 hex（anomalyco/hex，MIT）的「本地语音听写直接进输入框」，实现复用项目
  // 自带的 ASR 管线（useMicRecorder + transcribeAudio，source:auto = 本地
  // audiocpp/whisper 优先、云端兜底，语音不出本机）。点麦克风开始：边说边把增量文本
  // 并进输入框；再点一次收尾，把最后一个轮询周期没转到的尾巴补上。
  const [voiceLevel, setVoiceLevel] = useState(0);
  /** 当前听写已并入输入框的那段文本：下一轮全量转写回来时整段替换（模型会改写前面的词）。 */
  const voiceInsertedRef = useRef("");
  const voiceBusyRef = useRef(false);

  const mergeDictation = (text: string) => {
    const next = text.trim();
    if (!next || next === voiceInsertedRef.current) return;
    setInput((current) => mergeDictationText(current, voiceInsertedRef.current, next));
    voiceInsertedRef.current = next;
    requestAnimationFrame(() => {
      textareaRef.current?.focus();
      autoResize();
    });
  };

  const voiceTranscribe = useMutation({
    mutationFn: (wav: string) =>
      rpcClient.transcribeAudio({ wavBase64: wav, save: false, source: "auto" }),
    onSuccess: (r) => {
      if (r.error) {
        useAgentStore.getState().setRunError(`语音识别失败：${r.error}`);
        return;
      }
      mergeDictation(r.text);
    },
    onError: (e: unknown) => useAgentStore.getState().setRunError(String(e)),
  });

  const recorder = useMicRecorder(
    (wav) => {
      // 转写是「累计音频的全量结果」，跳过忙时这拍不亏 —— 下一拍会带上它。
      if (!voiceBusyRef.current) {
        voiceBusyRef.current = true;
        voiceTranscribe.mutate(wav);
      }
    },
    (level) => setVoiceLevel(level),
    2500,
  );
  useEffect(() => {
    voiceBusyRef.current = voiceTranscribe.isPending;
  }, [voiceTranscribe.isPending]);
  useEffect(() => {
    if (recorder.error) useAgentStore.getState().setRunError(`麦克风不可用：${recorder.error}`);
  }, [recorder.error]);

  const toggleVoice = () => {
    if (recorder.recording) {
      const wav = recorder.finish();
      if (wav) voiceTranscribe.mutate(wav);
      setVoiceLevel(0);
    } else {
      voiceInsertedRef.current = "";
      void recorder.start();
    }
  };

  const autoResize = () => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  };

  // 持有最新 autoResize 供 effect 调用，避免把它列入依赖导致 effect 每帧重跑。
  const autoResizeRef = useRef(autoResize);
  autoResizeRef.current = autoResize;

  const busy = running || streaming;

  // 提示词库「去试试」带过来的草稿：对话已并入 Agent，落到 Agent 输入框。
  const pendingPrompt = useChatStore((s) => s.pendingPrompt);
  useEffect(() => {
    if (!pendingPrompt) return;
    setInput(pendingPrompt);
    // 草稿缓存同步成 pendingPrompt：否则缓存里若留着旧值，切会话再切回会把旧草稿盖回来。
    useChatStore.getState().setDraft(conversationId, pendingPrompt);
    useChatStore.getState().setPendingPrompt(null);
    requestAnimationFrame(autoResizeRef.current);
    textareaRef.current?.focus();
  }, [pendingPrompt, conversationId]);

  // 会话输入草稿持久化（对齐 TRAE IDE）：每会话独立草稿，切换会话 / 重启软件都不丢。
  // 挂载时从内存缓存或 DB 恢复；onChange 防抖 400ms 写库；卸载时 flush 一次。
  // 注意必须排在下面的 pendingQuote 消费 effect 之前：挂载即注入引用时（「添加到
  // 新会话」路径），消费 effect 会先一步把 pendingQuote 清成 null，若恢复 effect
  // 后跑，守卫就读不到待消费的引用、DB 草稿会把刚注入的引用竞态覆盖掉。
  const scheduleDraftSave = useRef<(value: string) => void>(() => {});
  useEffect(() => {
    // pendingPrompt / pendingQuote 优先：从提示词库「去试试」或划词「添加到会话」
    // 带过来的值不被草稿加载覆盖（否则新会话挂载的草稿竞态会抹掉刚注入的内容）。
    if (useChatStore.getState().pendingPrompt || useChatStore.getState().pendingQuote) return;
    const cached = useChatStore.getState().getDraft(conversationId);
    if (cached !== undefined) {
      if (cached !== latestInput.current) {
        setInput(cached);
        requestAnimationFrame(autoResizeRef.current);
      }
      return;
    }
    let cancelled = false;
    rpcClient
      .getConversationDraft({ conversationId })
      .then((draft) => {
        if (cancelled) return;
        useChatStore.getState().setDraft(conversationId, draft.content);
        if (draft.content && draft.content !== latestInput.current) {
          setInput(draft.content);
          requestAnimationFrame(autoResizeRef.current);
        }
      })
      .catch((e) => console.warn("[draft] load failed", e));
    return () => {
      cancelled = true;
    };
  }, [conversationId]);

  // 划词引用不跨会话保留（与草稿不同）：草稿是用户敲的文字，切走再切回要恢复；
  // 引用是「来源会话上下文里的临时摘录」，换会话就没了对应关系，留在 chips 行只会
  // 误导（双击定位也找不到原文）。挂载 / 切会话都清一遍 —— effect 必须排在下面的
  // pendingQuote 消费 effect 之前，否则新会话挂载注入的第一颗 chip 会被这行清掉。
  useEffect(() => {
    setQuotes([]);
  }, [conversationId]);

  // 会话内划词引用「添加到会话」：引用收成 chip，输入框文字不动。
  // 与 pendingPrompt（整体替换输入框）互补：引用在发送时才拼进正文（见 handleSend）。
  const pendingQuote = useChatStore((s) => s.pendingQuote);
  useEffect(() => {
    if (!pendingQuote) return;
    setQuotes((list) => [
      ...list,
      {
        id: crypto.randomUUID(),
        text: pendingQuote.text,
        label: pendingQuote.label,
        messageId: pendingQuote.messageId,
      },
    ]);
    useChatStore.getState().setPendingQuote(null);
    textareaRef.current?.focus();
  }, [pendingQuote, conversationId]);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    let lastSaved = latestInput.current;
    const save = (value: string) => {
      if (value === lastSaved) return;
      lastSaved = value;
      rpcClient
        .saveConversationDraft({ conversationId, content: value })
        .catch((e) => console.warn("[draft] save failed", e));
    };
    scheduleDraftSave.current = (value: string) => {
      useChatStore.getState().setDraft(conversationId, value);
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => save(value), 400);
    };
    return () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      save(latestInput.current);
    };
  }, [conversationId]);

  // 程序性清空输入框（发送 / 排队 / 斜杠命令 / 切模型）必须连草稿一起清：
  // 只 setInput("") 的话，内存草稿缓存仍留着旧内容，切走再切回会被当成草稿「复活」。
  const clearInput = () => {
    setInput("");
    scheduleDraftSave.current("");
    requestAnimationFrame(autoResize);
  };

  // 双击引用 chip 定位回原文：先跳到消息行（行级描边高亮给出即时反馈），再用 CSS
  // Highlight API 点亮被引用的那段原文，并按文本真实坐标做第二次平滑校正 —— Agent
  // 回复常有几千像素高且含 content-visibility 的离屏工具组，一次滚动落不到引用段。
  // 只有来源消息就在当前会话里（messageId 存在且 DOM 里找得到 data-message-id 锚点）
  // 才可定位；来自旧会话 / 其他会话的 chip 双击无动作（DOM 里根本没有那条消息）。
  const quoteFlashTimers = useRef(new Set<ReturnType<typeof setTimeout>>());
  const quoteFlashRafs = useRef(new Set<number>());
  useEffect(
    () => () => {
      for (const timer of quoteFlashTimers.current) clearTimeout(timer);
      quoteFlashTimers.current.clear();
      for (const raf of quoteFlashRafs.current) cancelAnimationFrame(raf);
      quoteFlashRafs.current.clear();
    },
    [],
  );
  const locateQuoteSource = (quote: QuoteEntry) => {
    if (!quote.messageId) return;
    const el = document.querySelector(`[data-message-id="${quote.messageId}"]`);
    if (!el) return;
    // 先跳到消息行顶部：给出即时反馈，同时把 content-visibility:auto 的离屏
    // 工具组渲染成真实高度（首跳落点基于估算高度，必然偏）。
    el.scrollIntoView({ behavior: "auto", block: "start" });
    el.classList.add("quote-flash");
    const range = highlightQuotedText(el, quote.text);
    // 行内 content-visibility:auto 的工具组在视口外仍是估算占位，Range 几何量
    // 不出来；先强制它们渲染，等两帧拿到引用文本的真实坐标后把那段文字平滑滚到
    // 视口中央 —— Agent 回复动辄几千像素高，行级定位只落在消息开头，引用段还在
    // 视口外，用户看到的就是"双击没反应"。渲染是瞬时的，清理计时器里还原。
    const groups: HTMLElement[] = range ? [...el.querySelectorAll<HTMLElement>(".tool-group")] : [];
    for (const g of groups) g.style.contentVisibility = "visible";
    const raf = requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        quoteFlashRafs.current.delete(raf);
        if (!el.isConnected) return;
        const sc = findScrollParent(el);
        const rect = range?.getBoundingClientRect();
        if (sc && rect && rect.height > 0) {
          const top = sc.scrollTop + rect.top + rect.height / 2 - sc.clientHeight / 2;
          // 优先走守卫跳转：显式松开跟随 + 飞行进守卫窗口，流式 token / 内容增高
          // 不会把飞行中的视口 pin 回底部（裸 scrollTo 在贴底 + 流式时会被拽回）。
          if (scrollToOffset) scrollToOffset(top);
          else sc.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
        } else {
          el.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }),
    );
    quoteFlashRafs.current.add(raf);
    const timer = setTimeout(() => {
      el.classList.remove("quote-flash");
      for (const g of groups) g.style.contentVisibility = "";
      // happy-dom / 旧内核没有 CSS.highlights，摘高亮前先探一下（点亮侧已有同款守卫）。
      (globalThis as { CSS?: { highlights?: Map<string, unknown> } }).CSS?.highlights?.delete("quote-flash-hl");
      quoteFlashTimers.current.delete(timer);
    }, 1600);
    quoteFlashTimers.current.add(timer);
  };

  const canSend =
    (input.trim().length > 0 ||
      attachments.length > 0 ||
      fileAttachments.length > 0 ||
      quotes.length > 0) &&
    !busy;

  const compactMutation = useMutation({
    mutationFn: () => rpcClient.compactAgentConversation({ conversationId }),
    onSuccess: (data) => {
      useAgentStore.getState().setCompactNotice(
        data.dropped > 0
          ? t("agent.compact.done", {
              dropped: String(data.dropped),
              before: String(data.tokensBefore),
              after: String(data.tokensAfter),
            })
          : (data.reason ?? t("agent.compact.none")),
      );
      queryClient.invalidateQueries({ queryKey: ["agent-context-usage", conversationId] });
      queryClient.invalidateQueries({ queryKey: ["agent-events", conversationId] });
    },
    onError: (error: unknown) => useAgentStore.getState().setCompactNotice(String(error)),
  });

  /**
   * `/model` 选中后的切换：与工具条上的模型选择器走**同一条** RPC，
   * 所以「本地 / 云端 + 厂商」的解析规则完全一致。
   */
  const switchModelMutation = useMutation({
    mutationFn: (option: {
      type: "local" | "api";
      value: string;
      providerId?: string;
      label?: string;
    }) => rpcClient.selectChatModel(option),
    onSuccess: (data, option) => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["chat-models"] });
      if (data?.ok && option.label) {
        rpcClient
          .updateConversationModel({ conversationId, modelId: option.label })
          .catch(() => {});
        queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] });
      }
      useAgentStore
        .getState()
        .setModelNotice(data && !data.ok ? (data.error ?? t("chat.modelSwitchFailed")) : null);
    },
    onError: (error: unknown) => useAgentStore.getState().setModelNotice(String(error)),
  });

  const modeMutation = useMutation({
    mutationFn: async (next: AgentMode) => {
      const previous = useAgentStore.getState().mode;
      useAgentStore.getState().setMode(next);
      const result = await rpcClient.updateSettings({ settings: { AGENT_MODE: next } });
      if (result && result.ok === false) {
        // DB 写入失败是 resolve({ok:false})，不是 reject —— 不检查就会把没落盘的
        // 模式当成成功，界面显示新模式但重启后回退。回填旧值并走 onError 提示。
        useAgentStore.getState().setMode(previous);
        throw new Error(result.error || t("chat.modelSwitchFailed"));
      }
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["agent-tools", next] });
    },
    onError: (e: unknown) => useAgentStore.getState().setModelNotice(String(e)),
  });

  const sendMutation = useMutation({
    mutationFn: ({
      content,
      files,
      imagePaths,
    }: {
      content: string;
      files?: FileAttachment[];
      imagePaths?: string[];
      /** handleSend 乐观插入的用户气泡 id：发送被拒时把它撤掉（消息没落库）。 */
      optimisticId: number;
    }) =>
      rpcClient.sendAgentMessage({
        conversationId,
        content,
        mode,
        // 不传 workspace：后端 runAgentTurn 会用 workspaceForConversation(conversationId)
        // 查数据库里的权威值。前端 store 的 workspace 只用于显示，传它反而会在
        // store 被覆盖时把错误目录带进运行（表现为「选了项目但跑在默认目录里」）。
        files,
        imagePaths,
      }),
    onSuccess: (data, { optimisticId }) => {
      queryClient.invalidateQueries({ queryKey: ["conversations"] });
      queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] });
      // 本轮的开工快照是刚建的：取回来，「撤销本轮」才会出现在这条消息上。
      queryClient.invalidateQueries({ queryKey: ["agent-snapshots", conversationId] });
      // sendAgentMessage 是 fire-and-forget：后端只做运行守卫预检就返回 ok:true，
      // 回合收尾走 agentRunState / chatDone 推送（lib/rpc.ts 的 chatDone 里统一
      // 失效快照 / 会话 / 工作区查询）。走到 !ok 的只剩同步预检失败（运行中被
      // 运行守卫拒收）—— 这时消息没落库，需要自己收尾并把乐观插入的那条用户
      // 气泡撤掉：mergeServerMessages 又"不丢本地独有的消息"，不撤的话它会一直
      // 留在界面上（刷新后凭空消失）。
      if (data && !data.ok) {
        discardOptimisticMessage(optimisticId);
        useChatStore.getState().setStreaming(false);
        useAgentStore.getState().setRunning(false);
        useAgentStore.getState().setRunError(data.error ?? t("agent.failed"));
        useChatStore
          .getState()
          .finalizeMessage(conversationId, Date.now(), `⚠️ ${data.error ?? t("agent.failed")}`);
      }
    },
    onError: (error: unknown, { optimisticId }) => {
      discardOptimisticMessage(optimisticId);
      useChatStore.getState().setStreaming(false);
      useAgentStore.getState().setRunning(false);
      const msg = error instanceof Error ? error.message : String(error);
      useAgentStore.getState().setRunError(msg);
      useChatStore.getState().finalizeMessage(conversationId, Date.now(), `⚠️ ${msg}`);
    },
  });

  const stopMutation = useMutation({
    // 停止前先抓排队消息：后端 stopAgentRun 会连同队列一起清掉，用户精心写的
    // 排队内容不该跟着蒸发 —— 回填到输入框（对齐 pi 的「中止后排队消息退回编辑器」）。
    mutationFn: async () => {
      const queued = await rpcClient
        .listQueuedAgentMessages({ conversationId })
        .catch(() => ({ messages: [] }));
      const result = await rpcClient.stopAgentRun({ conversationId });
      return {
        ok: result.ok,
        queuedTexts: (queued.messages ?? [])
          .map((m) => m.content?.trim() ?? "")
          .filter((c) => c.length > 0),
      };
    },
    onSuccess: ({ queuedTexts }) => {
      // 运行态以后端为准，这里**不做**乐观翻转：停止只是发出 abort 请求，后端要等
      // in-flight 工具（web_fetch 最长 30s / bash 的子进程）退出才真正收尾。之前在
      // 这里立刻置 idle，输入框切回直发路径，用户紧接着发的新消息会被后端运行守卫
      // 拒收（"Agent 正在运行中"）且不落库 —— 看起来就是"停了但 Agent 不理新消息"。
      // 真正收尾时后端会推 agentRunState(running=false) 和 chatDone（清 streaming），
      // 这里只主动刷一次 run-state，把当前真实状态马上取回来。
      queryClient.invalidateQueries({ queryKey: ["agent-run-state", conversationId] });
      // 排队消息回填输入框：输入框非空（用户正在打字）时不覆盖，只落草稿兜底。
      if (queuedTexts.length > 0) {
        const restored = queuedTexts.join("\n\n");
        if (input === "") {
          setInput(restored);
          useChatStore.getState().setDraft(conversationId, restored);
          requestAnimationFrame(() => {
            textareaRef.current?.focus();
            textareaRef.current?.setSelectionRange(restored.length, restored.length);
            autoResize();
          });
        } else {
          const merged = `${input}\n\n${restored}`;
          setInput(merged);
          useChatStore.getState().setDraft(conversationId, merged);
        }
      }
    },
  });

  /** 「+」上传：按扩展名拆成图片与文本文件，分别走已有的暂存接口。 */
  const attachMutation = useMutation({
    mutationFn: async () => {
      const { paths, error } = await rpcClient.openFileDialog({
        allowedFileTypes: [
          ...IMAGE_EXTS,
          ...TEXT_EXTS.split(","),
          // 附件不只是代码/文本：常见文档也放开，后端 stageChatFiles 会抽文本层。
          "pdf", "docx", "xlsx", "pptx",
        ].join(","),
      });
      if (error) throw new Error(error);
      if (paths.length === 0) return;
      const imagePaths = paths.filter((p) =>
        IMAGE_EXTS.includes(p.split(".").pop()?.toLowerCase() ?? ""),
      );
      const otherPaths = paths.filter((p) => !imagePaths.includes(p));

      if (imagePaths.length > 0) {
        const { images } = await rpcClient.stageChatImages({ conversationId, paths: imagePaths });
        setAttachments((prev) => [...prev, ...images]);
      }
      if (otherPaths.length > 0) {
        const { files } = await rpcClient.stageChatFiles({ conversationId, paths: otherPaths });
        setFileAttachments((prev) => {
          const known = new Set(prev.map((f) => f.name));
          return [...prev, ...files.filter((f) => !known.has(f.name))];
        });
      }
    },
    // 复用 composer 顶部那条错误提示（modelNotice 就是红色告警条）：
    // 附件选不上 / 暂存失败时不能只让按钮转一下就恢复原样，用户会以为点了没反应。
    onError: (error: unknown) => useAgentStore.getState().setModelNotice(String(error)),
  });

  const removeAttachment = async (attachment: Attachment) => {
    setAttachments((prev) => prev.filter((a) => a.ref !== attachment.ref));
    try {
      await rpcClient.discardChatImage({ ref: attachment.ref });
    } catch {
      // 清理失败不影响发送：图已经不在待发列表里了。
    }
  };

  /** 运行中继续发消息：默认排队，Cmd/Ctrl+Enter 立即插话。内容（含引用块拼装）由 handleSend 传入。 */
  const queueMutation = useMutation({
    mutationFn: ({ queueMode, content }: { queueMode: "steer" | "queue"; content: string }) =>
      rpcClient.followUpAgentMessage({ conversationId, content, mode: queueMode }),
    onSuccess: (data, { queueMode }) => {
      // 排队被后端拒收（运行守卫 / 会话失效等）：不清空输入框 / 引用 chips，用户可改后重发。
      if (data && !data.ok) {
        useAgentStore.getState().setRunError(data.error ?? t("agent.failed"));
        return;
      }
      clearInput();
      setQuotes([]);
      queryClient.invalidateQueries({ queryKey: ["agent-queue", conversationId] });
      if (queueMode === "steer") {
        queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] });
      }
    },
    onError: (error: unknown) => {
      useAgentStore.getState().setRunError(error instanceof Error ? error.message : String(error));
    },
  });

  /** `override` 给斜杠命令用（例如 /init 直接把预置提示词发出去，不经过输入框）。 */
  const handleSend = (sendMode: "send" | "queue" | "steer" = "send", override?: string) => {
    // 引用块拼装在输入文字前面：formatQuote 末尾自带 \n，join("\n") 后块与块之间、
    // 引用与正文之间都恰好空一行。斜杠命令（override）是预置提示词，不掺引用。
    const quoteBlock = override == null ? quotes.map((q) => formatQuote(q.text)).join("\n") : "";
    const content = override ?? (quoteBlock ? `${quoteBlock}\n${input}` : input).trim();
    const images = attachments.map((a) => a.ref);
    const files = fileAttachments;
    if (!content && images.length === 0 && files.length === 0) return;
    if (content) recordPromptHistory(content);

    // 运行中：不打断当前回合，按选择排队或插话。
    if (busy) {
      if (!content) return;
      // 排队 / 插话通道只传文本：附件在这里发不进去，静默丢弃会让用户以为图已经
      // 发出了。挡下来给出明确提示，附件留在暂存区，等本轮结束再发。
      if (images.length > 0 || files.length > 0) {
        useAgentStore.getState().setModelNotice(t("agent.queue.attachmentsUnsupported"));
        return;
      }
      queueMutation.mutate({ queueMode: sendMode === "steer" ? "steer" : "queue", content });
      return;
    }

    // 新一轮开跑：上轮的错误提示随之清掉（错误横幅不该跨轮残留）。
    useAgentStore.getState().setRunError(null);
    // 发新消息 = 开新任务：上一轮的待办清单一并清掉。数据库也得清 —— 运行中的
    // 兜底追平（agent-screen 的 catchUp）每几秒按会话整份拉回，只清 store 会被
    // 旧数据盖回来。Agent 写入新的 todo_write 时面板再亮出来。
    useAgentStore.getState().setTodos([]);
    rpcClient.clearAgentTodos({ conversationId }).catch(() => {});
    // 乐观清空输入框（立即反馈）。不能等 sendMutation.onSuccess 才清：
    // runAgentTurn 要等整轮生成完才 resolve，那样输入框会一直留着文本直到生成结束。
    // 失败时在 per-call 回调里回填文本 + 附件 + 引用 chips，用户可改后重发。
    // sentText 记的是输入框原文字（不带引用）—— 引用恢复走 sentQuotes。
    const sentText = override ?? input;
    const sentAttachments = attachments;
    const sentFileAttachments = fileAttachments;
    const sentQuotes = quotes;
    clearInput();
    setAttachments([]);
    setFileAttachments([]);
    setQuotes([]);
    const now = Date.now();
    useChatStore
      .getState()
      .setActiveMessages([
        ...activeMessages,
        { id: now, conversationId, role: "user", content, images, createdAt: now },
      ]);
    useChatStore.getState().setStreaming(true);
    // 拉当前模型的 token 校准系数：生成中的实时速度 = 字符估算 × ratio。
    // fire-and-forget —— 拉不到就维持 1（原估算），不能挡住消息发送。
    rpcClient.getTokenCalibration({}).then(
      (r) => useChatStore.getState().setTokenCalibration(r.ratio),
      () => {},
    );
    useAgentStore.getState().setRunning(true);
    const restoreSent = () => {
      setInput(sentText);
      scheduleDraftSave.current(sentText);
      requestAnimationFrame(autoResize);
      setAttachments(sentAttachments);
      setFileAttachments(sentFileAttachments);
      setQuotes(sentQuotes);
    };
    sendMutation.mutate(
      { content, files, imagePaths: images, optimisticId: now },
      {
        onSuccess: (data) => {
          if (data && !data.ok) restoreSent();
        },
        onError: () => restoreSent(),
      },
    );
  };

  /** 选中 @ 提及的候选项：把 @fragment 换成对应格式的引用（OW-09）。 */
  const insertMention = (item: MentionItem) => {
    const replacement =
      item.type === "file"
        ? `@"${item.value}" `
        : item.type === "app"
          ? `@app:${item.value} `
          : `@connector:${item.value} `;
    setInput((prev) => prev.replace(/@([^\s@]*)$/, replacement));
    requestAnimationFrame(autoResize);
  };

  /** 执行输入框里的斜杠命令（选完就清空输入，命令本身不发给模型）。 */
  const runSlashCommand = (id: SlashCommandId, args?: string) => {
    clearInput();
    if (id === "new") {
      useChatStore.getState().setActiveConversation(null);
      return;
    }
    if (id === "tools") {
      setShowTools((v) => !v);
      return;
    }
    if (id === "init") {
      // 对齐 Codex 的 /init：让它先摸清项目，再落一份 AGENTS.md（下一轮起自动注入系统提示）。
      handleSend("send", t("agent.slash.init.prompt"));
      return;
    }
    if (id === "doctor") {
      // 排障技能的入口：技能正文由模型自己 read_skill 取（渐进披露），这里只给任务书；
      // 命令后面的那段话是用户描述的现象，原样带下去，别让他再打一遍。
      const prompt = t("agent.slash.doctor.prompt");
      handleSend("send", args ? `${prompt}\n\n${t("agent.slash.doctor.symptom")}${args}` : prompt);
      return;
    }
    if (id === "compact") {
      compactMutation.mutate();
      return;
    }
    if (id === "status") {
      setShowStatus((v) => !v);
      return;
    }
    if (id === "model") {
      // 走到这里说明补全面板已经关掉了（手敲命令后按了 Esc）：把输入补成 `/model ` 再弹一次。
      setInput("/model ");
      scheduleDraftSave.current("/model ");
      requestAnimationFrame(autoResize);
      return;
    }
    if (id === "clear") {
      useAgentStore.getState().clear();
      return;
    }
    if (id === "help") {
      setShowTools(true);
      return;
    }
    if (id === "vip") {
      // 执行侧兜底（补全列表过滤只是 UI）：未解锁（非 VIP 且未激活）手敲 /vip 时
      // 当普通消息发给模型，不回显「无此命令」。
      if (!useVipStore.getState().isVip && !useVipStore.getState().activated) {
        handleSend("send", "/vip");
        return;
      }
      runVipCheck();
      return;
    }
    modeMutation.mutate(id);
  };

  /** `/vip`：触发本机授权校验，把结果回显成一条助手消息（不发给模型）。 */
  const runVipCheck = () => {
    clearInput();
    const reply = (text: string) =>
      useChatStore.getState().finalizeMessage(conversationId, Date.now(), text);
    useVipStore
      .getState()
      .refresh(true)
      .then((status) => {
        if (!status) {
          reply(t("vip.checkError"));
          return;
        }
        const tierLabel =
          status.tier === "owner"
            ? t("vip.tier.owner")
            : status.tier === "vip"
              ? t("vip.tier.vip")
              : t("vip.tier.trial");
        const lines = [
          status.isVip ? t("vip.active", { tier: tierLabel }) : t("vip.inactive"),
          t("vip.machine", { name: status.machineName }),
          status.expiresAt
            ? t("vip.expires", { date: new Date(status.expiresAt).toLocaleDateString() })
            : t("vip.permanent"),
          status.source === "server"
            ? t("vip.source.server")
            : status.source === "cache"
              ? t("vip.source.cache")
              : t("vip.source.offline"),
          status.error ? t("vip.error", { error: status.error }) : "",
        ].filter(Boolean);
        reply(lines.join("\n"));
      })
      .catch((e: unknown) =>
        reply(t("vip.checkError") + (e instanceof Error ? `: ${e.message}` : "")),
      );
  };

  /**
   * 输入正好是一条斜杠命令时执行它，返回是否命中。
   *
   * 回车与发送按钮**共用**这一条判定：只给回车接斜杠分支的话，敲完 `/goal` 去点发送
   * 按钮就变成把 "/goal" 当消息发给模型了 —— 用户看到的就是"命令执行了但没生效"。
   *
   * 命令名允许连字符（`/yanzhiti-desk-doctor`）；带参数的形式只有声明了 `takesArgs` 的命令才吃，
   * 其余（如 `/goal 开始干活`）仍然按普通消息发出去，不静默吞话。
   */
  const runSlashIfExact = (text: string): boolean => {
    const parsed = /^\/([a-z0-9-]+)(?:\s+(.*))?$/i.exec(text.trim());
    if (!parsed) return false;
    const match = SLASH_COMMANDS.find((command) => command.command === parsed[1]!.toLowerCase());
    if (!match) return false;
    const args = parsed[2]?.trim();
    if (args && !match.takesArgs) return false;
    runSlashCommand(match.id, args || undefined);
    return true;
  };

  // 补全面板打开时回车归它用，这里只处理「输入正好是纯命令」的情况。
  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // 输入历史（对齐 pi 的 historyPrevious/historyNext）：输入框为空时 ↑/↓ 在
    // 本会话发过的消息间游走。只在空输入时接管 —— 非空时 ↑/↓ 是移动光标的正常操作。
    // 历史与游标都是组件实例级的 ref：跨会话不共享（会话上下文不同），也不落库。
    if (input === "" && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
      const dir = event.key === "ArrowUp" ? -1 : 1;
      const hist = promptHistoryRef.current;
      if (hist.length === 0) return;
      const next = histIdxRef.current + dir;
      // 越界即留在原地：↓ 到最新一条后清空回空输入，↑ 到最旧一条后停在开头。
      if (next < -1 || next >= hist.length) return;
      event.preventDefault();
      promptHistoryRef.current = hist;
      histIdxRef.current = next;
      setInput(next === -1 ? "" : hist[next] ?? "");
      return;
    }
    if (event.key !== "Enter" || event.shiftKey) return;
    event.preventDefault();
    if (busy) {
      handleSend(event.metaKey || event.ctrlKey ? "steer" : "queue");
      return;
    }
    if (runSlashIfExact(input)) return;
    handleSend();
  };

  const stageFiles = async (files: File[]) => {
    const imageItems: { file: File; ext: string }[] = [];
    const textFileItems: File[] = [];
    const docFileItems: File[] = [];
    const unsupportedImageNames: string[] = [];
    const oversizedNames: string[] = [];
    // 文本 / 文档附件的体积上限：超大文件会把上下文塞爆，暂不支持。
    const TEXT_DOC_SIZE_LIMIT = 512 * 1024;

    for (const file of files) {
      if (file.type.startsWith("image/")) {
        const ext = imageExtFromFile(file);
        // 无法确定合规扩展名的图片（tiff / heic / svg 等）后端会拒绝落盘，直接跳过并提示
        if (!ext) {
          unsupportedImageNames.push(file.name);
          continue;
        }
        imageItems.push({ file, ext });
      } else {
        const ext = fileExtFromName(file.name);
        if (TEXT_EXTS_SET.has(ext)) {
          // 超限不静默丢弃：跟不支持的图片一样弹提示，否则用户看到的是"粘贴没反应"。
          if (file.size > TEXT_DOC_SIZE_LIMIT) {
            oversizedNames.push(file.name);
            continue;
          }
          textFileItems.push(file);
        } else if (DOC_EXTS_SET.has(ext)) {
          if (file.size > TEXT_DOC_SIZE_LIMIT) {
            oversizedNames.push(file.name);
            continue;
          }
          docFileItems.push(file);
        }
      }
    }

    const notices = [
      unsupportedImageNames.length > 0
        ? t("agent.composer.unsupportedImages", {
            names: unsupportedImageNames.join("、"),
          })
        : null,
      oversizedNames.length > 0
        ? t("agent.composer.oversizedFiles", { names: oversizedNames.join("、") })
        : null,
    ].filter(Boolean);
    if (notices.length > 0) {
      const notice = notices.join("\n");
      useAgentStore.getState().setModelNotice(notice);
      // 提示只停留 5 秒：期间被其它错误顶走就不抢（只在还是这条时清除）。
      setTimeout(() => {
        if (useAgentStore.getState().modelNotice === notice) {
          useAgentStore.getState().setModelNotice(null);
        }
      }, 5000);
    }

    if (imageItems.length > 0) {
      try {
        const items = await Promise.all(
          imageItems.map(async ({ file, ext }) => ({
            dataBase64: await fileToBase64(file),
            ext,
          })),
        );
        const { images } = await rpcClient.stageChatImageFromData({ conversationId, items });
        setAttachments((prev) => [...prev, ...images]);
      } catch (error) {
        useAgentStore.getState().setModelNotice(String(error));
      }
    }

    if (docFileItems.length > 0) {
      try {
        const docFilesToAdd: FileAttachment[] = [];
        for (const file of docFileItems) {
          if (file.size > 512 * 1024) continue;
          // 文档（pdf/docx/xlsx/pptx）抽文本层：复用后端已有的翻译文档提取，
          // 抽不出可读文本（旧格式/扫描件）时跳过，不往上下文里塞占位噪声。
          const result = await rpcClient.extractTranslationDocumentText({
            data: await fileToBase64(file),
            name: file.name,
          });
          if ("text" in result && result.text && result.text.trim()) {
            docFilesToAdd.push({
              name: file.name,
              content: `[文档 ${file.name} 文本层]\n${result.text}`,
            });
          }
        }
        setFileAttachments((prev) => {
          const known = new Set(prev.map((f) => f.name));
          return [...prev, ...docFilesToAdd.filter((f) => !known.has(f.name))];
        });
      } catch (error) {
        useAgentStore.getState().setModelNotice(String(error));
      }
    }

    if (textFileItems.length > 0) {
      try {
        const filesToAdd: FileAttachment[] = [];
        for (const file of textFileItems) {
          if (file.size > 512 * 1024) continue;
          const content = await file.text();
          filesToAdd.push({ name: file.name, content });
        }
        setFileAttachments((prev) => {
          const known = new Set(prev.map((f) => f.name));
          return [...prev, ...filesToAdd.filter((f) => !known.has(f.name))];
        });
      } catch (error) {
        useAgentStore.getState().setModelNotice(String(error));
      }
    }
  };

  const handlePaste = (event: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const clipboard = event.clipboardData;
    const files: File[] = [];
    for (const item of Array.from(clipboard?.items ?? [])) {
      if (item.kind !== "file") continue;
      const file = item.getAsFile();
      if (file) files.push(file);
    }

    // 纯文本交给 webview 默认行为：保留原生撤销栈、光标和选区替换。
    if (files.length === 0) return;

    // 含附件时默认粘贴没用（file item 插不进 textarea），整件事自己来：
    // 文字补回光标处，文件暂存成附件 —— 不能因为要存图就把说明文字吞掉。
    event.preventDefault();

    const text = clipboard?.getData("text/plain") ?? "";
    if (text) {
      const el = event.currentTarget;
      const start = el.selectionStart ?? input.length;
      const end = el.selectionEnd ?? start;
      const next = input.slice(0, start) + text + input.slice(end);
      setInput(next);
      scheduleDraftSave.current(next);
      const caret = start + text.length;
      // 受控 textarea 重渲染会把插入符甩到末尾，等 DOM 写完再放回粘贴后的位置。
      requestAnimationFrame(() => el.setSelectionRange(caret, caret));
    }

    void stageFiles(files);
  };

  useEffect(() => {
    autoResizeRef.current();
  }, [input]);

  /**
   * 把输入区（含它上面的待办 / 方案 / 审批等全部卡片）的实测高度写回 `--pi-dock-h`。
   *
   * 输入区现在是正常 flex 子项、不再盖消息流，但"回到底部"按钮仍 absolute 钉在
   * .pi-main 上，需要按这个高度浮到输入区上方。高度是变的：待办面板一出现就能
   * 多出近百像素，卡片全平铺后变化更大 —— 用常量顶替必然在某种组合下露馅。
   */
  const stackRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = stackRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const publish = () => {
      const host = el.closest(".pi-main");
      if (!host) return;
      (host as HTMLElement).style.setProperty("--pi-dock-h", `${Math.round(el.offsetHeight)}px`);
    };
    publish();
    const observer = new ResizeObserver(publish);
    observer.observe(el);
    return () => {
      observer.disconnect();
      (el.closest(".pi-main") as HTMLElement | null)?.style.removeProperty("--pi-dock-h");
    };
  }, []);

  return (
    <div className="composer-dock">
      <div className="composer-stack" ref={stackRef}>
        {/* 卡片区是唯一允许裁切的容器：只包决策区 + 进度区。
            下方的工作区选择器和输入框 / 工具条绝不能进来 —— 它们的菜单全部用
            position:absolute + bottom:100% 向上弹，一旦共用一个 overflow 容器，
            就会被裁成一条（实测权限菜单只剩半截、workspace 菜单整块看不见）。
            卡片全平铺、不封顶不内滚；整屏真放不下时才由本容器整体滚兜底，
            输入框与工具条始终在外面、不受裁切。 */}
        <div className="composer-cards">
          {/* 需用户拍板的卡片（方案批准 + 工具授权 / ask_user 提问）独立分区，恒在最上。
              早先它们与待办清单共用一个封顶 45vh 的滚动区，滚到底看清单就把审批卡
              顶出视野（实测 76px），Agent 在等一个用户看不到的决定。分区后与进度卡
              互不挤占。应答后卡片消失，消息流只留一行记录。 */}
          <div className="composer-decision-dock">
            <AgentPlanCard conversationId={conversationId} />
            <AgentApprovalDock conversationId={conversationId} />
          </div>

          {/* 进度展示卡片（队列 / 派生任务 / 目标 / 待办 / 工具 / 状态）全平铺。 */}
          <div className="composer-stack-panels">
            <AgentQueuePanel conversationId={conversationId} />
            {/* SDD 派生任务（规格批准后出现）：并行执行进度总览。 */}
            <AgentPlanTasksPanel conversationId={conversationId} />
            <AgentGoalPanel conversationId={conversationId} />
            <AgentTodoPanel />
            {showTools ? <ToolsPanel panelRef={toolsPanelRef} /> : null}
            {showStatus ? (
              <div className="composer-panel">
                <SessionStatusPanel conversationId={conversationId} />
              </div>
            ) : null}

            {(compactNotice || modelNotice) && (
              <div
                className="composer-panel"
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "calc(6px * var(--ui-scale))",
                }}
              >
                {modelNotice ? (
                  <>
                    <AlertTriangleIcon
                      size={13}
                      aria-hidden
                      style={{ color: "var(--ds-error)", flex: "none" }}
                    />
                    <span
                      style={{
                        color: "var(--ds-error)",
                        minWidth: 0,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {modelNotice}
                    </span>
                  </>
                ) : (
                  <span
                    style={{
                      color: "var(--ds-text-muted)",
                      minWidth: 0,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                  >
                    {compactNotice}
                  </span>
                )}
              </div>
            )}

            <ChatUpgradeHintBar conversationId={conversationId} mode={mode} />

            <AgentErrorBanner />
          </div>
        </div>

        {/* 工作区选择器与下方输入框 / 工具条都在卡片裁切容器之外，
            它们的向上弹层不会被卡片溢出兜底切掉。 */}
        <WorkspacePicker conversationId={conversationId} />

        <div
          className="composer-shell"
          onDragOver={(e) => {
            if (e.dataTransfer?.types?.includes("Files")) {
              e.preventDefault();
            }
          }}
          onDrop={async (e) => {
            const files = e.dataTransfer?.files;
            if (!files || files.length === 0) return;
            e.preventDefault();
            await stageFiles(Array.from(files));
          }}
        >
          {mounts.length > 0 && (
            <MountPillsBar
              mounts={mounts}
              onRemove={(mountId) => {
                void rpcClient.unmountFile({ mountId }).then(() => {
                  queryClient.invalidateQueries({ queryKey: ["mounts"] });
                });
              }}
              onClear={() => {
                void rpcClient.clearMounts(undefined).then(() => {
                  queryClient.invalidateQueries({ queryKey: ["mounts"] });
                });
              }}
            />
          )}

          {attachments.length > 0 || fileAttachments.length > 0 ? (
            <div className="composer-chips">
              {attachments.map((attachment) => (
                <div key={attachment.ref} className="composer-chip composer-chip-img">
                  <img src={attachment.url} alt="" />
                  <button
                    type="button"
                    className="composer-chip-x"
                    title={t("chat.removeAttachment")}
                    onClick={() => void removeAttachment(attachment)}
                  >
                    <XIcon size={11} aria-hidden />
                  </button>
                </div>
              ))}
              {fileAttachments.map((file) => (
                <div key={file.name} className="composer-chip">
                  <FileTextIcon
                    size={13}
                    aria-hidden
                    style={{ flex: "none", color: "var(--ds-text-muted)" }}
                  />
                  <span className="composer-chip-name">{file.name}</span>
                  <button
                    type="button"
                    className="composer-chip-x"
                    title={t("chat.removeAttachment")}
                    onClick={() =>
                      setFileAttachments((prev) => prev.filter((x) => x.name !== file.name))
                    }
                  >
                    <XIcon size={11} aria-hidden />
                  </button>
                </div>
              ))}
            </div>
          ) : null}

          {/* 划词引用 chips：紧凑胶囊（图标 + 序号 + 单行预览），hover 显关闭 ×，
              双击定位回来源消息。与附件行同一容器风格，都悬在输入框上方。 */}
          {quotes.length > 0 ? (
            <div className="composer-chips">
              {quotes.map((quote, index) => (
                <button
                  key={quote.id}
                  type="button"
                  className="quote-chip"
                  title={
                    quote.messageId
                      ? `${quote.text} · ${t("agent.quote.locateHint")}`
                      : quote.text
                  }
                  onDoubleClick={() => locateQuoteSource(quote)}
                >
                  <MessageSquareTextIcon size={12} aria-hidden style={{ flex: "none", color: "var(--ds-text-muted)" }} />
                  <span className="quote-chip-index">{index + 1}.</span>
                  <span className="quote-chip-preview">
                    {quote.label ?? quotePreview(quote.text)}
                  </span>
                  <span
                    role="button"
                    className="quote-chip-x"
                    onClick={(e) => {
                      e.stopPropagation();
                      setQuotes((list) => list.filter((x) => x.id !== quote.id));
                    }}
                  >
                    <XIcon size={11} aria-hidden />
                  </span>
                </button>
              ))}
            </div>
          ) : null}

          <div
            className={`composer-input-wrap${inputFocused && !input ? " composer-caret-visible" : ""}`}
            onPointerDown={() => textareaRef.current?.focus()}
            onMouseDown={() => textareaRef.current?.focus()}
          >
            <ComposerSuggestions
              input={input}
              workspace={workspace}
              onPickCommand={runSlashCommand}
              onPickModel={(option) => {
                clearInput();
                if (option.isActive) return; // 已经是当前模型：回车 = 不换
                switchModelMutation.mutate({
                  type: option.type,
                  value: option.value,
                  providerId: option.providerId,
                  label: option.label,
                });
              }}
              onPickMention={insertMention}
            />
            <textarea
              ref={textareaRef}
              rows={2}
              className="composer-input"
              value={input}
              placeholder={
                inputFocused && !input
                  ? ""
                  : busy
                    ? t("agent.queue.placeholder")
                    : t("agent.inputPlaceholder")
              }
              onChange={(event) => {
                const value = event.target.value;
                setInput(value);
                scheduleDraftSave.current(value);
              }}
              onFocus={() => setInputFocused(true)}
              onBlur={() => setInputFocused(false)}
              onKeyDown={onKeyDown}
              onPaste={handlePaste}
            />
          </div>

          <div className="composer-toolbar">
            <div className="composer-left">
              <PiTip label={t("agent.attach")}>
                <button
                  type="button"
                  className="pi-icon-btn"
                  disabled={busy || attachMutation.isPending}
                  onClick={() => attachMutation.mutate()}
                >
                  {attachMutation.isPending ? (
                    <Loader2Icon size={15} className="animate-spin" aria-hidden />
                  ) : (
                    <PlusIcon size={15} aria-hidden />
                  )}
                </button>
              </PiTip>

              {/* 策略组：三个带文字的下拉胶囊。与右侧纯图标组拉开一档间距，
                  避免「文字胶囊 / 裸图标」在等距排列下混成一串认不出边界。 */}
              <div className="composer-group">
                <ModeChip mode={mode} disabled={busy} />

                <PermissionChip mode={approvalMode} disabled={busy} />

                <RouterChip disabled={busy} />
              </div>

              <div className="composer-group">
                <KnowledgeChip disabled={busy} />

                <ProGuideChip disabled={busy} />

                <PiTip label={t("agent.tools")}>
                  <button
                    ref={toolsBtnRef}
                    type="button"
                    className={`pi-icon-btn${showTools ? " active" : ""}`}
                    aria-pressed={showTools}
                    onClick={() => setShowTools((v) => !v)}
                  >
                    <WrenchIcon size={14} aria-hidden />
                  </button>
                </PiTip>
              </div>
            </div>

            <div className="composer-right">
              <PiTip label={recorder.recording ? t("agent.voice.stop") : t("agent.voice.start")}>
                <button
                  type="button"
                  className={`pi-icon-btn${recorder.recording ? " active" : ""}`}
                  aria-pressed={recorder.recording}
                  onClick={toggleVoice}
                >
                  {recorder.recording ? (
                    // 音量越大点越大：一眼看出"在听"，也顺手当电平表用。
                    <span
                      className="voice-rec-dot"
                      style={{ transform: `scale(${(1 + voiceLevel * 0.7).toFixed(2)})` }}
                      aria-hidden
                    />
                  ) : (
                    <MicIcon size={15} aria-hidden />
                  )}
                </button>
              </PiTip>
              <ContextInspector conversationId={conversationId} />
              <ModelThinkingPicker disabled={busy} />
              {busy ? (
                <PiTip label={t("agent.stop")}>
                  <button
                    type="button"
                    className="stop-btn"
                    disabled={stopMutation.isPending}
                    onClick={() => stopMutation.mutate()}
                  >
                    <SquareIcon size={13} aria-hidden />
                  </button>
                </PiTip>
              ) : (
                <PiTip label={t("agent.send")}>
                  <button
                    type="button"
                    className="send-btn"
                    disabled={!canSend || sendMutation.isPending}
                    onClick={() => {
                      if (runSlashIfExact(input)) return;
                      handleSend();
                    }}
                  >
                    {sendMutation.isPending ? (
                      <Loader2Icon size={14} className="animate-spin" aria-hidden />
                    ) : (
                      <SendHorizontalIcon size={14} aria-hidden />
                    )}
                  </button>
                </PiTip>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
