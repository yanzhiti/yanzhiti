/**
 * 灵动岛的数据聚合层。
 *
 * 岛自己不查库：主进程在这里订阅各子系统的既有回调（Agent 运行态、授权请求、
 * 推理服务状态、下载任务），聚合出一份完整快照推给岛窗口。这样岛只有「渲染 +
 * 发动作」两种职责，加一类新内容也只需要在这里补字段。
 *
 * 订阅只注册一次（模块级 started），与广播窗口数量无关。
 */

import * as Agent from "./agent";
import {
  listPendingPermissions,
  onPermissionRequest,
  onPermissionSettled,
} from "./agent-interactions";
import * as Served from "./model-servers";
import * as ServerManager from "./server-manager";
import * as Gateway from "./gateway";
import { downloadManager } from "./download-manager";
import { activeBackupTask, subscribeBackupEvents } from "./backup";
import {
  onTranslationBatchFinished,
  onTranslationBatchProgress,
  onTranslationBatchStarted,
} from "./translate";
import { onInstallProgress } from "./skills/installer";
import { getSetting, updateSettings } from "./db/settings";
import { islandSolarLocation, onIslandSolarLocationChange } from "./island-location";
import { islandWeather, onIslandWeatherChange } from "./island-weather";
import { listNotifications, onNotification, unreadNotificationCount } from "./notifications";
import { countUnreadMail, listMailMessages } from "./db/mail";
import { onMailReceived } from "./mail-poll";
import { listReviewItems, onReviewItemChanged } from "./agent-hitl-panel";
import { onKbDataChanged } from "./kb-ingest";
import { petSpeakTurnCompleted } from "./pet-speech";
import {
  isPetAway,
  petCheer,
  setPetAutoHomeChecker,
  setPetAwayChangedListener,
} from "./pet-window";
import { db } from "./db/index";
import { knowledgeDocs, usageTurns } from "./db/schema";
import { eq, sql } from "drizzle-orm";
import {
  DEFAULT_ISLAND_WIDGETS,
  categorizeTool,
  type IslandActivity,
  type IslandAgentInfo,
  type IslandDownloadInfo,
  type IslandGrowth,
  type IslandHitlInfo,
  type IslandIssue,
  type IslandMailInfo,
  type IslandMountInfo,
  type IslandNotificationInfo,
  type IslandPermissionInfo,
  type IslandServerInfo,
  type IslandSnapshot,
  type IslandSuggestion,
  type IslandTaskInfo,
  type IslandTurnCompleted,
  type IslandWidgets,
} from "../shared/island";
import { listMounts, onMountsChanged } from "./file-mount";

let sender: ((snapshot: IslandSnapshot) => void) | null = null;
let started = false;
let notifyTimer: ReturnType<typeof setTimeout> | null = null;
let turnTimer: ReturnType<typeof setTimeout> | null = null;

/** 最近一次推理服务器空闲自动卸载的时间戳（萤火虫的事件源）。 */
let idleUnloadAt: number | null = null;

/**
 * 皮影戏（B7 §1.B）：宠物正在表演的真实工作。
 *
 * 分镜脚本 = Agent 工具调用事件流（onAgentEvent）：tool_start 拿道具、
 * tool_end 收道具；认不出的工具不演（保持专注表情）。activeToolCallId
 * 用来配对收口——连续两个工具都结束时，不会把后一个的道具提前收掉。
 */
let activity: IslandActivity | null = null;
let activeToolCallId: string | null = null;

/** 正在跑的会话（标题 + 开始时间）。 */
const running = new Map<number, { title: string; since: number }>();
let lastActiveId: number | null = null;
let turnCompleted: IslandTurnCompleted = null;

/** 回合完成提示在快照里保留的最大时长：更久的不再展示（避免新开的岛看到旧完成）。 */
const TURN_COMPLETED_TTL_MS = 60_000;

export function isIslandEnabled(): boolean {
  return getSetting("ISLAND_ENABLED") === "1";
}

export function islandWidgets(): IslandWidgets {
  return {
    agent: getSetting("ISLAND_WIDGET_AGENT") !== "0",
    permission: getSetting("ISLAND_WIDGET_PERMISSION") !== "0",
    mail: getSetting("ISLAND_WIDGET_MAIL") !== "0",
    hitl: getSetting("ISLAND_WIDGET_HITL") !== "0",
    server: getSetting("ISLAND_WIDGET_SERVER") !== "0",
    downloads: getSetting("ISLAND_WIDGET_DOWNLOADS") !== "0",
    tasks: getSetting("ISLAND_WIDGET_TASKS") !== "0",
    notifications: getSetting("ISLAND_WIDGET_NOTIFICATIONS") !== "0",
  };
}

/** 岛窗口创建 / 销毁时注册 / 注销接收者；未注册时通知是空操作。 */
export function setIslandSender(fn: ((snapshot: IslandSnapshot) => void) | null): void {
  sender = fn;
  if (fn) notifyIsland(true);
}

function sessionTitle(conversationId: number): string {
  try {
    const hit = Agent.listAgentSessions({ includeArchived: true }).find(
      (s) => s.id === conversationId,
    );
    return hit?.title || `会话 #${conversationId}`;
  } catch {
    return `会话 #${conversationId}`;
  }
}

function seedRunning(): void {
  try {
    for (const s of Agent.listAgentSessions()) {
      if (!s.running) continue;
      running.set(s.id, { title: s.title, since: s.updatedAt });
      lastActiveId = s.id;
    }
  } catch {
    // 启动早期库可能还没准备好；后续运行态事件会补上。
  }
}

function agentInfo(): IslandAgentInfo {
  const id =
    lastActiveId != null && running.has(lastActiveId)
      ? lastActiveId
      : (running.keys().next().value ?? null);
  const entry = id != null ? running.get(id) : undefined;
  return {
    running: entry != null,
    conversationId: entry ? (id as number) : null,
    title: entry?.title ?? "",
    since: entry?.since ?? null,
  };
}

/** 所有正在运行的会话列表（多实例时岛上展示）。 */
function agentsInfo(): IslandAgentInfo[] {
  const list: IslandAgentInfo[] = [];
  for (const [id, entry] of running) {
    list.push({
      running: true,
      conversationId: id as number,
      title: entry.title,
      since: entry.since,
    });
  }
  return list;
}

function permissionInfo(): IslandPermissionInfo | null {
  try {
    const all = listPendingPermissions();
    const p = all[0];
    if (!p) return null;
    return {
      id: p.id,
      conversationId: p.conversationId,
      permission: p.permission,
      tool: p.toolName,
      title: p.title || p.pattern,
      // 全部挂起授权的总数：岛一次只展示最早一条，多请求并行时靠它提示还有没看见的。
      count: all.length,
      createdAt: p.createdAt,
      expiresAt: p.expiresAt,
    };
  } catch {
    return null;
  }
}

/**
 * 推理服务在岛上的视角。
 *
 * 引擎自动安装 / 模型下载这些「准备」阶段发生在 `startServedModel` 里，而
 * `SERVED_ACTIVE_ID` 要等 `start` 真正返回后才落定 —— 期间
 * `ServerManager.getStatus()` 一直是 `stopped`（它只看活动实例）。只看全局
 * 状态的话，岛上会长时间显示「未启动 / 未选择模型」，用户会以为点击没反应；
 * 这里回退到注册表里最相关的条目（运行中 → 启动中 → 下载中 → 失败）。
 */
function servedView(): {
  status: IslandServerInfo["status"];
  label: string | null;
  port: number | null;
  error: string | null;
} {
  try {
    const snapshot = Served.getServedModels();
    const entry =
      snapshot.models.find((m) => m.id === snapshot.activeId) ??
      snapshot.models.find((m) => m.status === "running") ??
      snapshot.models.find((m) => m.status === "starting") ??
      snapshot.models.find((m) => m.status === "downloading") ??
      snapshot.models.find((m) => m.status === "error");
    if (!entry) return { status: "stopped", label: null, port: null, error: null };
    return {
      status: entry.status,
      label: entry.label ?? null,
      port: entry.port ?? null,
      error: (entry.error ?? "").trim() || null,
    };
  } catch {
    return { status: "stopped", label: null, port: null, error: null };
  }
}

function serverInfo(): IslandServerInfo {
  const view = servedView();
  const manager = ServerManager.getStatus();
  return {
    status: manager !== "stopped" ? manager : view.status,
    modelLabel: view.label,
    port: view.port,
  };
}

/** 通知中心只取最近 4 条；收起态只看未读数。 */
function notificationInfo(): IslandNotificationInfo[] {
  try {
    return listNotifications(4).map((item) => ({
      id: item.id,
      kind: item.kind,
      title: item.title,
      body: item.body ?? null,
      conversationId: item.conversationId ?? null,
      read: item.readAt != null,
      createdAt: item.createdAt,
    }));
  } catch {
    return [];
  }
}

/**
 * 邮件在岛上的视角：未读总数 + 最近几封（未读排前，其余按时间倒序）。
 * 没配邮箱账号时 countUnreadMail 是 0、列表为空，岛自然不显示这一类。
 */
function mailInfo(): { mails: IslandMailInfo[]; unread: number } {
  try {
    const mails = listMailMessages(undefined, 50)
      .slice()
      .sort((a, b) => {
        if (a.read !== b.read) return a.read ? 1 : -1;
        return (b.date || b.createdAt) - (a.date || a.createdAt);
      })
      .slice(0, 4)
      .map((m) => ({
        id: m.id,
        accountId: m.accountId,
        from: m.from,
        subject: m.subject,
        date: m.date || m.createdAt,
        read: m.read,
      }));
    return { mails, unread: countUnreadMail() };
  } catch {
    return { mails: [], unread: 0 };
  }
}

/** HITL 待审核项：只取 pending，按创建时间倒序，面板一屏最多四条。 */
function hitlInfo(): IslandHitlInfo[] {
  try {
    return listReviewItems({ reviewStatus: "pending", limit: 4 }).map((r) => ({
      itemId: r.itemId,
      kind: r.kind,
      risk: r.risk,
      conversationId: r.conversationId ?? null,
      timeout: r.timeout ?? null,
      createdAt: r.createdAt ?? 0,
    }));
  } catch {
    return [];
  }
}

function downloadInfo(): IslandDownloadInfo[] {
  try {
    /**
     * 面板只有 4 行，必须先给「真正在动」的任务。
     * `downloadManager.list()` 按入队顺序倒序，直接 slice 时并发上限之外的
     * 排队任务会把正在下载的挤掉 —— 岛上只剩 4 行 0 B，看起来像卡死。
     */
    const priority: Record<string, number> = { downloading: 0, failed: 1, paused: 2, queued: 3 };
    return downloadManager
      .list()
      .filter((t) => t.status !== "completed" && t.status !== "canceled")
      .sort((a, b) => (priority[a.status] ?? 9) - (priority[b.status] ?? 9) || a.order - b.order)
      .slice(0, 4)
      .map((t) => ({
        id: t.id,
        repo: t.repo,
        fileName: t.fileName,
        status: t.status as IslandDownloadInfo["status"],
        percent: t.percent,
        received: t.received,
        total: t.total,
        speed: t.speed,
      }));
  } catch {
    return [];
  }
}

/**
 * 失败聚合。三条来源都是「有状态、可点进去处理」的：推理服务、下载任务、网关。
 * 30s 缓存避免下载失败这类状态每 400ms 就重算一遍；最多 3 条，同键去重。
 */
const ISSUE_TTL_MS = 30_000;
let issueCache: { at: number; issues: IslandIssue[] } | null = null;

function issueInfo(): IslandIssue[] {
  if (issueCache && Date.now() - issueCache.at < ISSUE_TTL_MS) return issueCache.issues;
  const at = Date.now();
  const issues: IslandIssue[] = [];
  try {
    const view = servedView();
    const status =
      ServerManager.getStatus() !== "stopped" ? ServerManager.getStatus() : view.status;
    if (status === "error") {
      // 失败条目在活动 id 落定前不属于「活动实例」，getLastError() 会是空的；
      // 用注册表里的错误文案兜底，岛上才能看到具体的降级原因。
      const detail = (ServerManager.getLastError().trim() || view.error || "").slice(0, 80) || null;
      issues.push({ id: "server:error", kind: "server", detail, at, app: "server" });
    }
  } catch {
    // 状态读取失败不影响其它条目。
  }
  try {
    for (const t of downloadManager.list()) {
      if (t.status !== "failed") continue;
      const id = `download:${t.repo}/${t.fileName}`;
      if (issues.some((item) => item.id === id)) continue;
      issues.push({ id, kind: "download", detail: t.fileName, at, app: "models" });
      if (issues.length >= 3) break;
    }
  } catch {
    // ignore
  }
  try {
    const gateway = Gateway.getGatewayStatus();
    if (issues.length < 3 && gateway.status === "error") {
      const detail = (gateway.error ?? "").trim().slice(0, 80) || null;
      issues.push({ id: "gateway:error", kind: "gateway", detail, at, app: "gateway" });
    }
  } catch {
    // ignore
  }
  issueCache = { at, issues: issues.slice(0, 3) };
  return issueCache.issues;
}

/** 上下文建议：本地模型已配置（LOCAL_MODEL_PATH）但推理服务没起。 */
/**
 * 长任务面板：备份/恢复、分批翻译、技能安装。
 *
 * 提交给岛的是事件源原样数据：没有百分比的（技能安装）就传 null，由 UI 画
 * 不确定进度条。完成态保留 1 分钟、失败态保留 5 分钟，让用户离开页面后
 * 回来仍能看到结果；运行态若数据源再没有后续事件（例如翻译进程异常退出），
 * 10 分钟后自动移除，避免岛一直显示一个假的「进行中」。
 */
const RUNNING_STALE_MS = 10 * 60_000;
const DONE_TTL_MS = 60_000;
const FAILED_TTL_MS = 5 * 60_000;
const tasks = new Map<string, IslandTaskInfo>();
const taskTimers = new Map<string, ReturnType<typeof setTimeout>>();

function clearTaskTimer(id: string): void {
  const timer = taskTimers.get(id);
  if (timer) clearTimeout(timer);
  taskTimers.delete(id);
}

function scheduleTaskExpiry(id: string, ttl: number): void {
  clearTaskTimer(id);
  taskTimers.set(
    id,
    setTimeout(() => {
      taskTimers.delete(id);
      tasks.delete(id);
      notifyIsland();
    }, ttl),
  );
}

function setTask(next: IslandTaskInfo): void {
  clearTaskTimer(next.id);
  tasks.set(next.id, next);
  // B1 假进行中根治：运行态主动挂 RUNNING_STALE_MS 过期定时器——数据源再没有
  // 后续事件（如翻译进程异常退出）到点移除并推送。旧实现只靠 taskInfo() 读快照
  // 时惰性清理，而快照只在岛展开 / 有事件时才被消费，收起的药丸会一直显示假的
  // 「进行中」。每次 progress 事件都会经这里清旧挂新（自动续期），正常长任务
  // 不会误杀。
  if (next.status === "running") scheduleTaskExpiry(next.id, RUNNING_STALE_MS);
  notifyIsland();
}

function finishTask(
  id: string,
  status: "done" | "failed",
  patch: Partial<IslandTaskInfo> = {},
): void {
  const prev = tasks.get(id);
  if (!prev) return;
  tasks.set(id, {
    ...prev,
    ...patch,
    status,
    cancelable: false,
    updatedAt: Date.now(),
  });
  scheduleTaskExpiry(id, status === "done" ? DONE_TTL_MS : FAILED_TTL_MS);
  notifyIsland();
}

function taskInfo(): IslandTaskInfo[] {
  const now = Date.now();
  const visible: IslandTaskInfo[] = [];
  for (const task of tasks.values()) {
    if (task.status === "running" && now - task.updatedAt > RUNNING_STALE_MS) {
      tasks.delete(task.id);
      continue;
    }
    visible.push(task);
  }
  // 运行中的排前面，其余按最近更新排序；面板一屏最多四条。
  return visible
    .sort((a, b) => {
      if ((a.status === "running") !== (b.status === "running")) {
        return a.status === "running" ? -1 : 1;
      }
      return b.updatedAt - a.updatedAt;
    })
    .slice(0, 4);
}

/** 备份进度里能直接展示的细节：优先消息，其次已处理项数，最后当前文件。 */
function backupDetail(p: {
  message?: string;
  processedItems?: number;
  totalItems?: number;
  current?: string;
}): string | null {
  if (p.message) return p.message;
  if (p.totalItems) return `${p.processedItems ?? 0}/${p.totalItems}`;
  return p.current ?? null;
}

/** 上下文建议：本地模型已配置（LOCAL_MODEL_PATH）但推理服务没起。 */
function suggestionInfo(): IslandSuggestion {
  try {
    if (ServerManager.getStatus() !== "stopped") return null;
    return getSetting("LOCAL_MODEL_PATH") ? "start_server" : null;
  } catch {
    return null;
  }
}

/**
 * 知识库文档总数（岛民世界「树开花」的数据源，每 10 篇一朵花）。
 * 单行 count 很便宜，跟快照一起算即可；库没就绪 / 查询失败返回 null，
 * 渲染层按 0 朵处理 —— 不为装饰性元素引入错误路径。
 */
function kbDocCount(): number | null {
  try {
    return (
      db
        .select({ n: sql<number>`count(*)` })
        .from(knowledgeDocs)
        .get()?.n ?? 0
    );
  } catch {
    return null;
  }
}

/**
 * 白泽图图鉴（B7 §1.C）：成功完成的回合数（usage_turns success=1 计数）。
 * count 无索引，快照又是高频路径 —— 用 30s 缓存挡住全表扫描；回合结束 /
 * onKbDataChanged 时主动失效。查询失败返回 null（图鉴页按 0 处理）。
 */
const SUCCESS_TURNS_TTL_MS = 30_000;
let successTurnsCache: { value: number | null; at: number } | null = null;

function successTurnsCount(): number | null {
  const now = Date.now();
  if (successTurnsCache && now - successTurnsCache.at < SUCCESS_TURNS_TTL_MS) {
    return successTurnsCache.value;
  }
  try {
    const value =
      db
        .select({ n: sql<number>`count(*)` })
        .from(usageTurns)
        .where(eq(usageTurns.success, 1))
        .get()?.n ?? 0;
    successTurnsCache = { value, at: now };
    return value;
  } catch {
    return null;
  }
}

function invalidateGrowthCache(): void {
  successTurnsCache = null;
}

export function getIslandSnapshot(): IslandSnapshot {
  const turn =
    turnCompleted && Date.now() - turnCompleted.at < TURN_COMPLETED_TTL_MS ? turnCompleted : null;
  const mail = mailInfo();
  return {
    enabled: isIslandEnabled(),
    langSetting: getSetting("UI_LANG") ?? "system",
    widgets: isIslandEnabled()
      ? islandWidgets()
      : {
          ...DEFAULT_ISLAND_WIDGETS,
          agent: false,
          permission: false,
          mail: false,
          hitl: false,
          server: false,
          downloads: false,
          tasks: false,
          notifications: false,
        },
    agent: agentInfo(),
    agents: agentsInfo(),
    permission: permissionInfo(),
    server: serverInfo(),
    downloads: downloadInfo(),
    tasks: taskInfo(),
    turnCompleted: turn,
    notifications: notificationInfo(),
    unreadNotifications: unreadNotificationCount(),
    mails: mail.mails,
    unreadMail: mail.unread,
    hitl: hitlInfo(),
    issues: issueInfo(),
    suggestion: suggestionInfo(),
    kbDocCount: kbDocCount(),
    idleUnloadAt,
    petAway: isPetAway(),
    petKind: getSetting("ISLAND_PET_KIND") ?? "baize",
    solarLocation: islandSolarLocation(),
    weather: islandWeather(),
    activity,
    growth: islandGrowth(),
    mounts: mountInfo(),
    updatedAt: Date.now(),
  };
}

/** 白泽图图鉴的真实成果统计（快照时点）。 */
function islandGrowth(): IslandGrowth {
  return {
    kbDocs: kbDocCount(),
    successTurns: successTurnsCount(),
    serverIgnited: getSetting("PET_FLAG_SERVER_IGNITED") === "1",
  };
}

/** 文件挂载列表（灵动岛拖入的文件）。 */
function mountInfo(): IslandMountInfo[] {
  try {
    return listMounts();
  } catch {
    return [];
  }
}

/**
 * 展开前强制重算并推送一次快照。
 *
 * 网关状态、`LOCAL_MODEL_PATH` 之类的来源没有推送事件，失败聚合又有 30s 缓存 ——
 * 岛在展开时必须主动刷新，否则用户在错误刚发生后打开岛只会看到“没有新通知”。
 */
export function refreshIslandSnapshot(): void {
  issueCache = null;
  notifyIsland(true);
}

/** 合并同一轮事件循环里的多次变化（下载进度 400ms 一条，没必要逐条跨窗口发送）。 */
export function notifyIsland(immediate = false): void {
  if (!sender) return;
  if (immediate) {
    if (notifyTimer) {
      clearTimeout(notifyTimer);
      notifyTimer = null;
    }
    try {
      sender(getIslandSnapshot());
    } catch {
      // 岛窗口正在关闭时发送失败，忽略。
    }
    return;
  }
  if (notifyTimer) return;
  notifyTimer = setTimeout(() => {
    notifyTimer = null;
    if (!sender) return;
    try {
      sender(getIslandSnapshot());
    } catch {
      // ignore
    }
  }, 50);
}

/** 只在主进程启动时调用一次；重复调用是空操作。 */
export function startIslandState(): void {
  if (started) return;
  started = true;
  seedRunning();
  // Windows 系统定位后台升级成功后重推快照：岛的昼夜不必等下一次业务事件。
  onIslandSolarLocationChange(() => notifyIsland());
  // 天气拉到新值（代码或温度变化 ≥0.5℃）后重推快照：岛上天空即时换天象。
  onIslandWeatherChange(() => notifyIsland());

  Agent.onAgentRunState((payload) => {
    if (payload.running) {
      running.set(payload.conversationId, {
        title: sessionTitle(payload.conversationId),
        since: Date.now(),
      });
      lastActiveId = payload.conversationId;
      if (turnCompleted && turnCompleted.conversationId === payload.conversationId)
        turnCompleted = null;
    } else {
      const prev = running.get(payload.conversationId);
      running.delete(payload.conversationId);
      if (prev) {
        turnCompleted = {
          conversationId: payload.conversationId,
          title: prev.title,
          at: Date.now(),
        };
        // B8 语音开口：唯一的触发点（低频事件），门控在 pet-speech 内部
        // （开关 / 深夜静音 / 全屏静音 / 单飞），这里只管「发生了」。
        petSpeakTurnCompleted({ title: prev.title });
        // B9.8 庆祝：宠物离家时桌面白泽为回合完成蹦一下（视觉表达，
        // 不跟随 TTS 开关——TTS 关着也该庆祝；窗口不存在时是空操作）。
        petCheer();
        // TTL 到点后主动推一次，让岛上的「回合完成」自己消失。
        if (turnTimer) clearTimeout(turnTimer);
        turnTimer = setTimeout(() => {
          turnTimer = null;
          if (!turnCompleted) return;
          if (Date.now() - turnCompleted.at < TURN_COMPLETED_TTL_MS) return;
          turnCompleted = null;
          notifyIsland();
        }, TURN_COMPLETED_TTL_MS + 500);
      }
      if (lastActiveId === payload.conversationId) lastActiveId = null;
      // 回合结束：皮影戏收摊（无事件不演），图鉴统计失效（下一份快照重算）。
      activity = null;
      activeToolCallId = null;
      invalidateGrowthCache();
    }
    notifyIsland();
  });

  // 皮影戏（B7 §1.B）：分镜脚本 = 工具调用事件流。tool_start 拿道具、tool_end
  // 收道具（按 toolCallId 配对）；子智能体 start/end 单独演「小纸船分出/归队」；
  // 认不出的工具不演（保持专注表情，绝不发明动作）。
  Agent.onAgentEvent((e) => {
    if (e.subagentId != null) {
      if (e.kind === "subagent_start") {
        activity = { category: "task", toolName: "task", startedAt: Date.now() };
        notifyIsland();
      } else if (e.kind === "subagent_end" && activity?.category === "task") {
        activity = null;
        notifyIsland();
      }
      return;
    }
    if (e.kind === "tool_start") {
      activeToolCallId = e.toolCallId;
      const category = e.toolName ? categorizeTool(e.toolName) : null;
      activity =
        category && e.toolName ? { category, toolName: e.toolName, startedAt: Date.now() } : null;
      notifyIsland();
    } else if (
      e.kind === "tool_end" &&
      activeToolCallId != null &&
      e.toolCallId === activeToolCallId
    ) {
      activeToolCallId = null;
      activity = null;
      notifyIsland();
    }
  });

  onPermissionRequest(() => notifyIsland());
  onPermissionSettled(() => notifyIsland());
  // 新邮件与 HITL 审核项变化都直接回流到快照（各自模块只管发事件）。
  onMailReceived(() => notifyIsland());
  onReviewItemChanged(() => notifyIsland());
  // 知识库文档增删 → 树开花数量变化，回流快照。
  onKbDataChanged(() => {
    invalidateGrowthCache();
    notifyIsland();
  });
  // 空闲自动卸载（PERF-01）→ 萤火虫 + 宠物睡着；TTL 由渲染层按 ISLAND_WORLD 控制。
  Served.setIdleUnloadListener(() => {
    idleUnloadAt = Date.now();
    notifyIsland();
  });
  // 岛宠一体 B6：Agent 运行态喂给宠物窗的自动奔回判定；离家状态变化回流岛快照
  // （空窝 ↔ 白泽）。pet-window 不 import 本模块（避免成环），全部走注入。
  setPetAutoHomeChecker(() => running.size > 0);
  setPetAwayChangedListener(() => notifyIsland());
  ServerManager.onStatusChange(() => {
    issueCache = null;
    // 毕方·火页旗标（B7 §1.C）：推理服务器真实点火（进入 running）过至少一次。
    // 真实事件置位、持久化到 device 设置——图鉴只随真实成果解锁。
    if (ServerManager.getStatus() === "running" && getSetting("PET_FLAG_SERVER_IGNITED") !== "1") {
      updateSettings({ PET_FLAG_SERVER_IGNITED: "1" });
    }
    notifyIsland();
  });
  downloadManager.onTasksChanged(() => {
    issueCache = null;
    notifyIsland();
  });
  downloadManager.onProgress(() => notifyIsland());
  onNotification(() => notifyIsland());
  // 文件挂载变化（拖入 / 卸载 / 清空）→ 岛上挂载列表 + 会话药丸同步刷新。
  onMountsChanged(() => notifyIsland());
  subscribeTaskSources();
}

/**
 * 长任务的订阅：备份 / 分批翻译 / 技能安装。
 *
 * 备份有完整生命周期（progress + finished），翻译额外补了终态事件，
 * 技能安装的 progress 事件本身带 done/error/canceled，可直接收尾。
 */
function subscribeTaskSources(): void {
  const seed = activeBackupTask();
  if (seed) {
    setTask({
      id: `backup:${seed.taskId}`,
      kind: seed.kind === "restore" ? "restore" : seed.kind === "download" ? "download" : "backup",
      subject: null,
      detail: backupDetail(seed),
      percent: seed.percent,
      status: "running",
      cancelable: true,
      app: "settings",
      error: null,
      updatedAt: Date.now(),
    });
  }

  subscribeBackupEvents((e) => {
    if (e.type === "progress") {
      const p = e.progress;
      setTask({
        id: `backup:${p.taskId}`,
        kind: p.kind === "restore" ? "restore" : p.kind === "download" ? "download" : "backup",
        subject: null,
        detail: backupDetail(p),
        percent: p.percent,
        status: "running",
        cancelable: true,
        app: "settings",
        error: null,
        updatedAt: Date.now(),
      });
      return;
    }
    const id = `backup:${e.taskId}`;
    if (e.canceled) {
      clearTaskTimer(id);
      tasks.delete(id);
      notifyIsland();
      return;
    }
    // 失败时可能没有收到任何 progress（例如归档还没开始就失败），补一条再收尾。
    if (!tasks.has(id)) {
      tasks.set(id, {
        id,
        kind: e.kind === "restore" ? "restore" : e.kind === "download" ? "download" : "backup",
        subject: null,
        detail: null,
        percent: null,
        status: "running",
        cancelable: false,
        app: "settings",
        error: null,
        updatedAt: Date.now(),
      });
    }
    finishTask(id, e.ok ? "done" : "failed", {
      error: e.ok ? null : (e.error ?? null),
      percent: e.ok ? 100 : null,
    });
  });

  onTranslationBatchStarted((p) => {
    setTask({
      id: `translate:${p.batchId}`,
      kind: "translate",
      subject: null,
      detail: `0/${p.total}`,
      percent: 0,
      status: "running",
      cancelable: true,
      app: "translate",
      error: null,
      updatedAt: Date.now(),
    });
  });

  onTranslationBatchProgress((p) => {
    setTask({
      id: `translate:${p.batchId}`,
      kind: "translate",
      subject: null,
      detail: `${p.done}/${p.total}`,
      percent: p.total > 0 ? Math.round((p.done / p.total) * 100) : null,
      status: "running",
      cancelable: true,
      app: "translate",
      error: null,
      updatedAt: Date.now(),
    });
  });
  onTranslationBatchFinished((p) => {
    const id = `translate:${p.batchId}`;
    if (!tasks.has(id)) {
      // 第一段就失败时没有任何 progress 事件：补一条再收尾，否则失败会完全静默。
      tasks.set(id, {
        id,
        kind: "translate",
        subject: null,
        detail: null,
        percent: null,
        status: "running",
        cancelable: false,
        app: "translate",
        error: null,
        updatedAt: Date.now(),
      });
    }
    if (p.canceled) {
      clearTaskTimer(id);
      tasks.delete(id);
      notifyIsland();
      return;
    }
    finishTask(id, p.error ? "failed" : "done", {
      error: p.error ?? null,
      percent: p.error ? null : 100,
    });
  });

  onInstallProgress((p) => {
    // Git 导入的「预览克隆」ref 是内部临时目录（preview:<tmp>），既不进中央库，
    // 后端也没有中断克隆的入口：上岛只会泄露临时路径 + 给一个按了没用的取消按钮。
    // 预览本身的进度留在技能页展示，岛不参与。
    if (p.ref.startsWith("preview:")) return;
    const id = `skill:${p.ref}`;
    if (p.phase === "canceled") {
      clearTaskTimer(id);
      tasks.delete(id);
      notifyIsland();
      return;
    }
    if (p.phase === "done" || p.phase === "error") {
      if (!tasks.has(id)) {
        tasks.set(id, {
          id,
          kind: "skill",
          subject: p.ref,
          detail: null,
          percent: null,
          status: "running",
          cancelable: false,
          app: "skills",
          error: null,
          updatedAt: Date.now(),
        });
      }
      finishTask(id, p.phase === "done" ? "done" : "failed", {
        detail: p.message ?? null,
        error: p.phase === "error" ? (p.message ?? null) : null,
        percent: p.phase === "done" ? 100 : null,
      });
      return;
    }
    setTask({
      id,
      kind: "skill",
      subject: p.ref,
      detail: p.message ?? null,
      percent: null,
      status: "running",
      cancelable: true,
      app: "skills",
      error: null,
      updatedAt: Date.now(),
    });
  });
}
