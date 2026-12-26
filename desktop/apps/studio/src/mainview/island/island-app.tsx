import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  BellIcon,
  BookOpenIcon,
  BotIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ClipboardCheckIcon,
  DownloadIcon,
  FileIcon,
  ListChecksIcon,
  MailIcon,
  ServerIcon,
  ShieldAlertIcon,
  Trash2Icon,
} from "lucide-react";

import {
  ISLAND_BAR,
  deriveAlbum,
  deriveIslandWorld,
  islandShapeParams,
  type IslandDock,
  type IslandIssue,
  type IslandLayout,
  type IslandMountInfo,
  type IslandSnapshot,
  type IslandTaskInfo,
  type IslandWidgetKey,
} from "../../shared/island";
import { resolveUILang, translate, type UILang } from "../../shared/i18n";
import { solarDaylight } from "../../shared/solar";
import {
  islandRequest,
  loadIslandTheme,
  subscribeIslandLayout,
  subscribeIslandMountDragEnd,
  subscribeIslandPetSpeech,
  subscribeIslandState,
} from "./rpc";
import { PET_TTS, normalizePetKind, type PetSpeech } from "../../shared/pet";
import {
  IslandHeaderScene,
  IslandWorldScenery,
  PetHeadMini,
  type IslandWorldActions,
} from "./island-world";

/**
 * 岛上的文案跟随主 UI 的语言设置。跟随系统时必须在本 webview 里解析 ——
 * 主进程（Bun）没有 navigator.language，那里算出来的结果和主 UI 不一致。
 */
function makeT(lang: UILang) {
  return (key: string, params?: Record<string, string>) => translate(lang, key, params);
}

function formatBytes(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 100 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

function formatDuration(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m`;
}

function serverDotClass(status: IslandSnapshot["server"]["status"]): string {
  switch (status) {
    case "running":
      return "dot green";
    case "starting":
    case "downloading":
      return "dot amber pulse";
    case "error":
      return "dot red";
    default:
      return "dot dim";
  }
}

function serverStatusLabel(
  t: (key: string) => string,
  status: IslandSnapshot["server"]["status"],
): string {
  switch (status) {
    case "running":
      return t("island.server.running");
    case "starting":
      return t("island.server.starting");
    case "downloading":
      return t("island.server.downloading");
    case "error":
      return t("island.server.error");
    default:
      return t("island.server.stopped");
  }
}

/** 没有快照时的稳定兜底：避免每次渲染新建对象，把 useMemo 依赖打散。 */
const EMPTY_WIDGETS: IslandSnapshot["widgets"] = {
  agent: false,
  permission: false,
  mail: false,
  hitl: false,
  server: false,
  downloads: false,
  tasks: false,
  notifications: false,
};

/** 空快照字段的稳定兜底（同 EMPTY_WIDGETS，避免每帧新数组）。 */
const EMPTY_ISSUES: IslandIssue[] = [];
const EMPTY_TASKS: IslandSnapshot["tasks"] = [];
const EMPTY_MAILS: IslandSnapshot["mails"] = [];
const EMPTY_HITL: IslandSnapshot["hitl"] = [];

/** 首帧（还没有快照）时收起态剪影的稳定兜底：全空世界 = 只有海线。 */
const FALLBACK_WORLD = deriveIslandWorld({
  agent: { running: false },
  turnCompleted: null,
  permission: null,
  server: { status: "stopped" },
  downloads: [],
  tasks: [],
  issues: [],
  kbDocCount: null,
  idleUnloadAt: null,
  petAway: false,
});

const INITIAL_LAYOUT: IslandLayout = {
  bodyWidth: ISLAND_BAR.width,
  bodyHeight: ISLAND_BAR.height,
  progress: 0,
  open: false,
  dock: "top",
  reveal: 0,
};

/**
 * 展开后的 9 页：任务 / 授权 / 邮件 / HITL 审核 / 服务 / 下载 / 长任务 / 通知 / 图鉴。
 *
 * 翻页机制：滚轮累计 ≥8 才翻、反向 200ms 防抖、左右方向键、底部页码点。
 */
type IslandPageKey =
  | "agent"
  | "permission"
  | "mail"
  | "hitl"
  | "server"
  | "downloads"
  | "tasks"
  | "notifications"
  | "mounts"
  | "album";

const PAGE_KEYS: IslandPageKey[] = [
  "agent",
  "permission",
  "mail",
  "hitl",
  "server",
  "downloads",
  "tasks",
  "notifications",
  "mounts",
  "album",
];

const PAGE_META: Record<
  IslandPageKey,
  { icon: typeof BotIcon; labelKey: string; emptyKey: string; hintKey?: string }
> = {
  agent: { icon: BotIcon, labelKey: "island.page.agent", emptyKey: "island.agent.title" },
  permission: {
    icon: ShieldAlertIcon,
    labelKey: "island.page.permission",
    emptyKey: "island.permission.none",
    hintKey: "island.permission.noneHint",
  },
  mail: {
    icon: MailIcon,
    labelKey: "island.page.mail",
    emptyKey: "island.mail.none",
    hintKey: "island.mail.noneHint",
  },
  hitl: {
    icon: ClipboardCheckIcon,
    labelKey: "island.page.hitl",
    emptyKey: "island.hitl.none",
    hintKey: "island.hitl.noneHint",
  },
  server: { icon: ServerIcon, labelKey: "island.page.server", emptyKey: "island.server.title" },
  downloads: {
    icon: DownloadIcon,
    labelKey: "island.page.downloads",
    emptyKey: "island.downloads.none",
    hintKey: "island.downloads.noneHint",
  },
  tasks: {
    icon: ListChecksIcon,
    labelKey: "island.page.tasks",
    emptyKey: "island.tasks.none",
    hintKey: "island.tasks.noneHint",
  },
  notifications: {
    icon: BellIcon,
    labelKey: "island.page.notifications",
    emptyKey: "island.notifications.none",
    hintKey: "island.notifications.noneHint",
  },
  mounts: {
    icon: FileIcon,
    labelKey: "island.page.mounts",
    emptyKey: "island.mounts.none",
    hintKey: "island.mounts.noneHint",
  },
  // B19b 灵宠选择移到主窗设置页（用户要求不在岛上选）；岛上只读快照渲染住民。
  // 白泽图图鉴（B7 §1.C）：本尊页永远解锁，页面永不为空 —— emptyKey 只是兜底。
  album: {
    icon: BookOpenIcon,
    labelKey: "island.page.album",
    emptyKey: "island.album.none",
  },
};

/** 空态：图标定调 + 一句说明 + 一句「去哪才能有内容」。 */
function EmptyState({
  icon: Icon,
  title,
  hint,
}: {
  icon: typeof BotIcon;
  title: string;
  hint?: string;
}) {
  return (
    <div className="empty">
      <Icon className="empty-icon" size={18} strokeWidth={1.6} />
      <span className="empty-title">{title}</span>
      {hint && <span className="empty-hint">{hint}</span>}
    </div>
  );
}

/**
 * 灵动岛的全部 UI。
 *
 * 窗口尺寸 / 岛形轮廓 / 弹簧动效全部在主进程（`island-window.ts`），这里只按
 * `islandLayout` 推送摆放内容，并在指针进入 / 离开时把意图回报给主进程
 * （展开 = 0.20s 意图缓冲 + 弹簧；收起 = 0.12s 离开延迟 + 临界阻尼）。
 */
export function IslandApp() {
  const [snapshot, setSnapshot] = useState<IslandSnapshot | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  /**
   * A1 渲染丝滑：layout 拆成「每帧值」与「低频值」两条通道。bodyWidth/height、
   * progress、reveal 每帧都在变（弹簧 60fps 推送），走 ref + 直接写 DOM style；
   * 只有 dock / open / 详情可见性这些离散值才 setState。旧实现整个 layout 进
   * state，展开一次 ≈18 帧全量重渲染（clip-path + SVG 世界层全部重算），是
   * 岛动画掉帧的主来源之一。
   */
  const layoutRef = useRef<IslandLayout>(INITIAL_LAYOUT);
  const [dock, setDock] = useState<IslandDock>(INITIAL_LAYOUT.dock);
  const [open, setOpen] = useState(INITIAL_LAYOUT.open);
  const [detailVisible, setDetailVisible] = useState(INITIAL_LAYOUT.reveal > 0.02);

  const stageRef = useRef<HTMLDivElement | null>(null);
  const islandRef = useRef<HTMLDivElement | null>(null);
  const islandBodyRef = useRef<HTMLDivElement | null>(null);
  const detailRef = useRef<HTMLDivElement | null>(null);

  /**
   * 每帧几何直写 DOM（A1）：不经过 React。渲染层只在 dock / open / 详情可见性
   * 变化的离散边缘重渲染，渲染时也会用 layoutRef 的最新值兜底一次（保证重渲染
   * 后的 DOM 与命令式写入一致）。
   */
  const applyLayoutDom = useCallback((l: IslandLayout) => {
    // B30d：不再用任何 CSS clip（也不需要每帧写裁剪）。WebView2 背景是白，
    // 页面半透明像素（CSS clip 的 AA 边缘）会被渲成纯白（白线/白环根因）；
    // 造型完全交给 SetWindowRgn 硬裁——region 外是桌面、region 内 stage
    // 背景不透明铺满，页面不存在 0<alpha<255 的边界像素，白边物理消失。
    const island = islandRef.current;
    if (island) {
      const rotated = l.dock === "left" || l.dock === "right";
      if (rotated) {
        island.style.left = "50%";
        island.style.top = "50%";
        island.style.width = `${l.bodyWidth}px`;
        island.style.height = `${l.bodyHeight}px`;
        island.style.transform = `translate(-50%, -50%) rotate(${l.dock === "left" ? 90 : -90}deg)`;
      } else {
        const flare = islandShapeParams(l.bodyWidth, l.progress).flare;
        island.style.left = `${flare}px`;
        island.style.top = "0px";
        island.style.width = `${l.bodyWidth}px`;
        island.style.height = `${l.bodyHeight}px`;
        island.style.transform = "";
      }
    }
    const islandBody = islandBodyRef.current;
    if (islandBody) {
      // 世界层（左厢）透明度跟随 reveal：走 CSS 变量，不经 React。
      islandBody.style.setProperty("--reveal", String(l.reveal));
      islandBody.style.display = l.reveal > 0.02 ? "" : "none";
    }
    const detail = detailRef.current;
    if (detail) {
      detail.style.opacity = String(l.reveal);
      detail.style.transform = `translateY(${(1 - l.reveal) * 6}px)`;
    }
  }, []);

  /** layout 推送入口：每帧直写 DOM，只有离散值变化才触发重渲染。 */
  const onLayoutFrame = useCallback(
    (next: IslandLayout) => {
      const prev = layoutRef.current;
      layoutRef.current = next;
      applyLayoutDom(next);
      if (prev.dock !== next.dock) setDock(next.dock);
      if (prev.open !== next.open) setOpen(next.open);
      const vis = next.reveal > 0.02;
      // 同值 functional update 会被 React bail out，不产生重渲染。
      setDetailVisible((v) => (v === vis ? v : vis));
    },
    [applyLayoutDom],
  );

  useEffect(() => subscribeIslandState(setSnapshot), []);
  useEffect(() => subscribeIslandLayout(onLayoutFrame), [onLayoutFrame]);
  // 冷启动拉一次权威主题，之后由 themeChanged 广播增量同步。
  useEffect(() => {
    void loadIslandTheme();
  }, []);
  // 输入链路心跳（正式门禁）：原生 capture 层上报指针事件 —— 与 React
  // 合成事件无关，能直接回答「鼠标事件到底有没有进 webview」。
  useEffect(() => {
    const report = (e: Event) => {
      const t = e.target as HTMLElement | null;
      const tag = t?.tagName?.toLowerCase() ?? "?";
      const cls =
        t && typeof t.className === "string" && t.className ? `.${t.className.split(" ")[0]}` : "";
      void islandRequest.diagWebEvent({ kind: e.type, target: tag + cls }).catch(() => {});
    };
    const kinds = ["pointerdown", "mousedown", "mouseup", "click"] as const;
    for (const k of kinds) window.addEventListener(k, report, true);
    return () => {
      for (const k of kinds) window.removeEventListener(k, report, true);
    };
  }, []);

  /**
   * 输入视口对账（fail-closed 门禁）：把页面视口与舞台命中矩形上报主进程，
   * 与窗口客户区比对。原生几何（HWND rect / GetWindowRgn / PtInRegion）全对
   * 也不代表 WebView2 的输入面跟上了窗口放大 —— 只有页面自己测到的视口可信。
   * 只在值变化时发 RPC（展开/收起各一次，静止时零开销）。
   */
  useEffect(() => {
    let lastKey = "";
    const report = () => {
      const stage = stageRef.current?.getBoundingClientRect();
      const innerW = window.innerWidth;
      const innerH = window.innerHeight;
      const stageW = Math.round(stage?.width ?? 0);
      const stageH = Math.round(stage?.height ?? 0);
      const key = `${innerW}:${innerH}:${stageW}:${stageH}`;
      if (key === lastKey) return;
      lastKey = key;
      void islandRequest
        .islandViewport({ innerW, innerH, stageW, stageH, dpr: window.devicePixelRatio || 1 })
        .catch(() => {});
    };
    report();
    const timer = window.setInterval(report, 300);
    return () => window.clearInterval(timer);
  }, []);

  // 离散边缘（dock/open/详情可见性）重渲染后，用 layoutRef 最新值兜底直写一次，
  // 保证命令式写入与 React 输出一致（尤其 detail 分支刚挂载时 opacity/transform）。
  useEffect(() => {
    applyLayoutDom(layoutRef.current);
  });

  // B8：白泽在家开口（回合完成）。气泡停留 PET_TTS.islandBubbleMs 后自己消失；
  // 收起态不渲染气泡（岛收起时剪影区没有说话的空间，音频照常可响）。
  const [speech, setSpeech] = useState<PetSpeech | null>(null);
  const speechTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    return subscribeIslandPetSpeech((next) => {
      setSpeech(next);
      if (speechTimer.current) clearTimeout(speechTimer.current);
      speechTimer.current = setTimeout(() => setSpeech(null), PET_TTS.islandBubbleMs);
    });
  }, []);
  useEffect(() => {
    return () => {
      if (speechTimer.current) clearTimeout(speechTimer.current);
    };
  }, []);

  useEffect(() => {
    // 首帧可能早于主进程推送（窗口刚创建）；主动取一次兜底。
    void islandRequest
      .getIslandState()
      .then(setSnapshot)
      .catch(() => {
        // 主进程还没就绪，后续推送会补上。
      });
  }, []);

  // 只有 Agent 在跑时才需要每秒刷新运行时长。
  useEffect(() => {
    if (!snapshot?.agent.running) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [snapshot?.agent.running]);

  // 拖入文件 → 挂载到 mounts 目录。WebView2 不暴露本地路径，只能读取文件内容
  // 以 base64 传给主进程写入。50MB 以上文件跳过（base64 传输太慢）。
  // 挂载成功后自动跳转到 mounts 页。
  const [pendingMountsNav, setPendingMountsNav] = useState(false);
  useEffect(() => {
    const MAX_MOUNT_SIZE = 50 * 1024 * 1024;
    // 诊断埋点：macOS 上用户报过「文件拖进去挂载不了」，但 app.log 里没有任何
    // island.file_mount —— 说明 drop 事件没到 webview 或 files 为空。这里把
    // 投递链（dragenter 类型 / drop 文件数）写进 app.log，事后能定位断在哪层。
    const onDragEnter = (e: DragEvent) => {
      const kinds = e.dataTransfer ? Array.from(e.dataTransfer.types).join(",") : "null";
      void islandRequest
        .diagWebEvent({ kind: "react.islandDragEnter", target: kinds })
        .catch(() => {});
    };
    const onDragOver = (e: DragEvent) => {
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    };
    const onDrop = async (e: DragEvent) => {
      e.preventDefault();
      const files = Array.from(e.dataTransfer?.files ?? []);
      const kinds = e.dataTransfer ? Array.from(e.dataTransfer.types).join(",") : "null";
      void islandRequest
        .diagWebEvent({ kind: "react.islandDrop", target: `files=${files.length} types=${kinds}` })
        .catch(() => {});
      if (files.length === 0) return;
      let anyMounted = false;
      for (const file of files) {
        if (file.size > MAX_MOUNT_SIZE) continue;
        try {
          // 用原生 FileReader.readAsDataURL 编码：无 JS 分块循环，大文件明显更快
          // （webview 没有 Buffer，btoa 分块是之前 50MB 限制的原因）。
          const contentBase64 = await new Promise<string>((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => {
              const dataUrl = String(reader.result);
              const comma = dataUrl.indexOf(",");
              resolve(comma >= 0 ? dataUrl.slice(comma + 1) : "");
            };
            reader.onerror = () => reject(reader.error ?? new Error("readAsDataURL failed"));
            reader.readAsDataURL(file);
          });
          const result = await islandRequest
            .islandFileMount({ fileName: file.name, contentBase64 })
            .catch(() => null);
          if (result?.ok) anyMounted = true;
        } catch {
          // 读取失败跳过，不阻断其余文件
        }
      }
      if (anyMounted) {
        setPendingMountsNav(true);
      }
    };
    window.addEventListener("dragenter", onDragEnter);
    window.addEventListener("dragover", onDragOver);
    window.addEventListener("drop", onDrop);
    return () => {
      window.removeEventListener("dragenter", onDragEnter);
      window.removeEventListener("dragover", onDragOver);
      window.removeEventListener("drop", onDrop);
    };
  }, []);

  /**
   * B15 拖岛换位：按住头带拖动。按下时不立即进拖拽态 —— 越过 4px 死区才算拖
   * （防手抖微动把岛挪位并持久化），松手时没越死区仍是「点岛回主窗」。
   * setPointerCapture 保证按住期间即便光标短暂冲出窗口，move/up 也持续投递；
   * 拖拽中的几何决策全在主进程（islandDragStart 交给它，前端不再报坐标）。
   */
  const openMain = useCallback(() => {
    void islandRequest.showMainWindow().catch(() => {});
  }, []);

  /**
   * 收起态药丸轻点拦截：有待审批时轻点头带 = 展开岛并落到授权页（而非回主窗）；
   * null = 无待审批，走常规「轻点回主窗」。openPermissionPage / permission 定义
   * 在本回调之后，用 ref 在点击时取最新值，避免整条按下链路随快照重建。
   */
  const pillClickRef = useRef<(() => void) | null>(null);
  const islandOpenRef = useRef(open);
  islandOpenRef.current = open;

  const headerPressRef = useRef<{ cleanup: () => void } | null>(null);

  /**
   * 拖拽按下的公共实现。allowClickOpen：头带（含整条收起横条）保持「轻点回
   * 主窗」；条身 / 空景只做拖拽把手，松手不触发任何动作（防误触卡片语义）。
   */
  const beginIslandPress = useCallback(
    (e: React.PointerEvent<HTMLElement>, allowClickOpen: boolean) => {
      if (e.button !== 0 || headerPressRef.current) return;
      const el = e.currentTarget;
      const root = el.closest(".island");
      const startX = e.screenX;
      const startY = e.screenY;
      let started = false;
      // 压臂：按下瞬间就让主进程冻结光标基线（不能等越过 4px 死区再发
      // islandDragStart —— RPC 往返期间光标已走远，岛会永久落后抓取点一步）。
      void islandRequest.islandDragArm().catch(() => {});
      const setDragging = (on: boolean) => {
        // 拖拽反馈：光标全局 grabbing + 岛体轻微提亮（类名挂在根节点）。
        document.body.style.cursor = on ? "grabbing" : "";
        root?.classList.toggle("dragging", on);
      };
      try {
        el.setPointerCapture(e.pointerId);
      } catch {
        // 捕获失败不致命：光标大多留在窗口内，主进程守卫兜底。
      }
      const cleanup = () => {
        headerPressRef.current = null;
        setDragging(false);
        el.removeEventListener("pointermove", onMove);
        el.removeEventListener("pointerup", onUp);
        el.removeEventListener("pointercancel", onUp);
      };
      const onMove = (ev: PointerEvent) => {
        if (!started) {
          if (Math.abs(ev.screenX - startX) < 4 && Math.abs(ev.screenY - startY) < 4) return;
          started = true;
          setDragging(true);
          void islandRequest.islandDragStart().catch(() => {});
        }
      };
      const onUp = () => {
        cleanup();
        if (started) void islandRequest.islandDragEnd().catch(() => {});
        else if (allowClickOpen) {
          // 仅收起态拦截（展开态头带仍是「轻点回主窗」）；拦截动作自带展开。
          const intercept = islandOpenRef.current ? null : pillClickRef.current;
          if (intercept) intercept();
          else openMain();
        }
      };
      headerPressRef.current = { cleanup };
      el.addEventListener("pointermove", onMove);
      el.addEventListener("pointerup", onUp);
      el.addEventListener("pointercancel", onUp);
    },
    [openMain],
  );

  /** 头带（收起态 = 整条横条）：拖拽 + 轻点回主窗。 */
  const onHeaderPointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => beginIslandPress(e, true),
    [beginIslandPress],
  );

  /**
   * 岛身兜底把手：竖条停靠（左右侧）时条身远比 32px 头带宽，捏条身也要能拖。
   * 交互元素（按钮 / 卡片 / 页码点 / 白泽 / 热区）各管各的，一律不劫持；
   * 头带自己有处理器（冒泡先触发并占用 headerPressRef），这里直接让位。
   */
  const onIslandPointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      const t = e.target as HTMLElement;
      if (t.closest(".header")) return;
      if (
        t.closest(
          "button, a, input, textarea, select, .page-dots, .detail, .world-hot, [data-nodrag]",
        )
      ) {
        return;
      }
      beginIslandPress(e, false);
    },
    [beginIslandPress],
  );

  // 悬停状态由主进程按系统光标位置判定；这里有事件就无条件上报（主进程幂等）。
  // 不维护「已在岛内」的本地标记：NOACTIVATE 窗口上 mouseleave 可能丢投递，
  // 本地标记一旦卡在 true，再次移入就不会上报，岛再也展不开（实机复现过）。
  const onMouseEnter = useCallback(() => {
    if (headerPressRef.current) return;
    void islandRequest.setIslandExpanded({ expanded: true }).catch(() => {});
  }, []);

  const onMouseLeave = useCallback(() => {
    // B15 拖岛中：快速甩动瞬间光标可能冲出窗口，这不是「离开」，不许收起。
    if (headerPressRef.current) return;
    void islandRequest.setIslandExpanded({ expanded: false }).catch(() => {});
  }, []);

  // B4（P1-5）：操作失败不再静默。主进程 handler 失败会返回 {ok:false, reason}
  // 或抛异常——记 warn（留渲染层痕迹）+ 岛上轻提示（2.6s 自动消失，不弹窗、
  // 不打断；快照仍由下一个事件纠正）。
  const [actFailed, setActFailed] = useState(false);
  const actFailTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const actFail = useCallback((key: string, err?: unknown) => {
    console.warn("[island] act failed:", key, err ?? "(rpc returned ok=false)");
    setActFailed(true);
    if (actFailTimer.current) clearTimeout(actFailTimer.current);
    actFailTimer.current = setTimeout(() => setActFailed(false), 2600);
  }, []);
  useEffect(() => {
    return () => {
      if (actFailTimer.current) clearTimeout(actFailTimer.current);
    };
  }, []);

  const act = useCallback(
    async (key: string, fn: () => Promise<unknown>) => {
      if (busy) return;
      setBusy(key);
      try {
        const result = await fn();
        if (
          typeof result === "object" &&
          result !== null &&
          "ok" in result &&
          (result as { ok: unknown }).ok === false
        ) {
          actFail(key);
        }
      } catch (e) {
        actFail(key, e);
      } finally {
        setBusy(null);
      }
    },
    [busy, actFail],
  );

  // 挂载文件长按拖出销毁：500ms 长按后调 islandMountDragStart —— 判定域在主
  // 进程（原生 16ms tick 让覆盖窗 ghost 跟随光标、出岛武装变红、岛外松手原地
  // 爆炸并卸载）。光标出岛后本 webview 收不到任何指针事件，窗口内的 pointer
  // 逻辑结构性做不到「出岛松手销毁」，所以 native 启动成功就不再装本地监听，
  // 结束由 islandMountDragEnd 推送通知。RPC 失败（非 Windows / FFI 不可用 /
  // busy）才回落窗口内的本地逻辑：拖到窗口边缘 10px 内松手销毁（旧行为，
  // 能销毁但 ghost 拖不出窗口）。
  const [draggingMountId, setDraggingMountId] = useState<string | null>(null);
  const [nearEdgeMountId, setNearEdgeMountId] = useState<string | null>(null);
  const dragOutRef = useRef<{
    mountId: string;
    timer: ReturnType<typeof setTimeout> | null;
    /** pending = 长按未到点；native = 主进程接管；legacy = 窗口内回落。 */
    mode: "pending" | "native" | "legacy";
    dragging: boolean;
    nearEdge: boolean;
    onMove: (e: PointerEvent) => void;
    onUp: (e: PointerEvent) => void;
  } | null>(null);

  const EDGE_THRESHOLD = 10;
  const LONG_PRESS_MS = 500;

  useEffect(() => {
    // native 拖拽结束（主进程推送）：清挂载行暗化态。destroyed=true 时挂载行
    // 会随 islandState 快照刷新自然消失。
    return subscribeIslandMountDragEnd((msg) => {
      setDraggingMountId((cur) => (cur === msg.mountId ? null : cur));
      setNearEdgeMountId(null);
    });
  }, []);

  const onMountPointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>, mount: IslandMountInfo) => {
      if (e.button !== 0) return;
      if (dragOutRef.current) return;

      const onMove = (ev: PointerEvent) => {
        const state = dragOutRef.current;
        if (!state || state.mode !== "legacy" || !state.dragging) return;
        const nearEdge =
          ev.clientX <= EDGE_THRESHOLD ||
          ev.clientY <= EDGE_THRESHOLD ||
          ev.clientX >= window.innerWidth - EDGE_THRESHOLD ||
          ev.clientY >= window.innerHeight - EDGE_THRESHOLD;
        if (nearEdge !== state.nearEdge) {
          state.nearEdge = nearEdge;
          setNearEdgeMountId(nearEdge ? state.mountId : null);
        }
      };

      const onUp = () => {
        const state = dragOutRef.current;
        if (!state) return;
        window.removeEventListener("pointermove", state.onMove);
        window.removeEventListener("pointerup", state.onUp);
        window.removeEventListener("pointercancel", state.onUp);
        if (state.timer) {
          clearTimeout(state.timer);
          state.timer = null;
        }
        if (state.mode === "legacy") {
          // 回落路径：结束窗口内拖拽态；贴近边缘 = 销毁（旧行为语义）。
          if (state.dragging) {
            setDraggingMountId((cur) => (cur === state.mountId ? null : cur));
            setNearEdgeMountId(null);
            document.body.style.cursor = "";
            if (state.nearEdge) {
              void islandRequest.islandFileUnmount({ mountId: state.mountId }).catch(() => {});
            }
          }
        }
        // native 模式：不在这里清态 —— 主进程松手判定 + islandMountDragEnd
        // 推送是权威（光标可能已在岛外，本 webview 的 up 事件只是碰巧收到）。
        dragOutRef.current = null;
      };

      const timer = setTimeout(() => {
        const state = dragOutRef.current;
        if (!state || state.timer === null || state.mountId !== mount.mountId) return;
        state.timer = null;
        void (async () => {
          let native = false;
          try {
            const result = await islandRequest.islandMountDragStart({
              mountId: mount.mountId,
              name: mount.name,
              size: mount.size,
            });
            native = !!result?.ok;
          } catch {
            native = false;
          }
          const cur = dragOutRef.current;
          if (!cur || cur.mountId !== mount.mountId) return; // 已松手/清理
          if (native) {
            cur.mode = "native";
          } else {
            cur.mode = "legacy";
            cur.dragging = true;
          }
          setDraggingMountId(mount.mountId);
          if (!native) document.body.style.cursor = "grabbing";
        })();
      }, LONG_PRESS_MS);

      dragOutRef.current = {
        mountId: mount.mountId,
        timer,
        mode: "pending",
        dragging: false,
        nearEdge: false,
        onMove,
        onUp,
      };

      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
      window.addEventListener("pointercancel", onUp);
    },
    [],
  );

  // 组件卸载时清理可能残留的 window 事件监听器 + 长按计时器。
  useEffect(() => {
    return () => {
      const state = dragOutRef.current;
      if (!state) return;
      window.removeEventListener("pointermove", state.onMove);
      window.removeEventListener("pointerup", state.onUp);
      window.removeEventListener("pointercancel", state.onUp);
      if (state.timer) clearTimeout(state.timer);
      document.body.style.cursor = "";
    };
  }, []);

  const clearAllMounts = useCallback(async () => {
    void islandRequest.islandClearMounts().catch(() => {});
  }, []);

  const lang: UILang = resolveUILang(snapshot?.langSetting);
  const t = makeT(lang);
  const widgets = snapshot?.widgets ?? EMPTY_WIDGETS;

  const agent = snapshot?.agent ?? {
    running: false,
    conversationId: null,
    title: "",
    since: null,
  };
  const agents = snapshot?.agents ?? [];
  const permission = snapshot?.permission ?? null;
  const server = snapshot?.server ?? { status: "stopped" as const, modelLabel: null, port: null };
  const downloads = snapshot?.downloads ?? [];
  const tasks = snapshot?.tasks ?? EMPTY_TASKS;
  const turnCompleted = snapshot?.turnCompleted ?? null;
  const notifications = snapshot?.notifications ?? [];
  const unread = snapshot?.unreadNotifications ?? 0;
  const mails = snapshot?.mails ?? EMPTY_MAILS;
  const unreadMail = snapshot?.unreadMail ?? 0;
  const hitlItems = snapshot?.hitl ?? EMPTY_HITL;
  const issues = snapshot?.issues ?? EMPTY_ISSUES;
  const suggestion = snapshot?.suggestion ?? null;
  const mounts = snapshot?.mounts ?? [];

  const elapsed = agent.running && agent.since != null ? formatDuration(now - agent.since) : "";

  const firstDownloadPercent = downloads.find((d) => d.percent != null)?.percent ?? null;
  const firstTaskPercent =
    tasks.find((task) => task.status === "running" && task.percent != null)?.percent ?? null;
  const taskRunning = tasks.some((task) => task.status === "running");
  const taskFailed = tasks.some((task) => task.status === "failed");
  const hasIndicator =
    (widgets.agent && agent.running) ||
    (widgets.permission && permission != null) ||
    (widgets.mail && unreadMail > 0) ||
    (widgets.hitl && hitlItems.length > 0) ||
    (widgets.server && server.status !== "stopped") ||
    (widgets.downloads && downloads.length > 0) ||
    (widgets.tasks && tasks.length > 0) ||
    (widgets.notifications && (unread > 0 || issues.length > 0)) ||
    mounts.length > 0;

  // 只有被勾选的类别才成为一页；图鉴不属 widget（本尊页永远解锁，常驻最后一页）。
  const pageKeys = useMemo(
    () =>
      PAGE_KEYS.filter(
        (key) => key === "album" || key === "mounts" || widgets[key as IslandWidgetKey],
      ),
    [widgets],
  );

  const [page, setPage] = useState(0);
  const [slideDir, setSlideDir] = useState(1);
  const [slideToken, setSlideToken] = useState(0);
  const wheel = useRef({ delta: 0, at: 0, pageAt: 0 });
  const bodyRef = useRef<HTMLDivElement | null>(null);

  /**
   * 列表超出一屏且还能往下滚时，给底部渐隐；滚到底就摘掉。
   * 直接改 classList（滚动事件不触发 React 渲染，避免每滚一帧重排一次状态）。
   */
  const syncOverflowHint = useCallback(() => {
    const el = bodyRef.current;
    if (!el) return;
    el.classList.toggle("more", el.scrollHeight - el.scrollTop - el.clientHeight > 1);
  }, []);
  // 勾选变化可能让当前页越界；不写回 state（避免 effect 里 setState 引起二次渲染），
  // 只在渲染时夹取，重新勾选后仍回到原来的页。
  const safePage = Math.min(page, Math.max(0, pageKeys.length - 1));

  // 换页 / 行数变化后重新量一次溢出提示（页面 body 随 slideToken 重挂载）。
  // ⚠️ 依赖数组是"触发器"而非"引用值"（依赖即触发器模式）：syncOverflowHint 是
  // 空依赖的稳定 useCallback（内部直接改 classList，不走 React 状态），列表行数
  // 变化全靠下列 length 驱动本 effect —— 精简它们会让渐隐提示在行数变化后不刷新
  // （lint 的 extra-dependencies 警告在此处是误报，保留不改）。
  useEffect(() => {
    syncOverflowHint();
  }, [
    syncOverflowHint,
    slideToken,
    downloads.length,
    tasks.length,
    notifications.length,
    mails.length,
    hitlItems.length,
    issues.length,
    turnCompleted,
  ]);

  const goPage = useCallback(
    (target: number, dir: number) => {
      void islandRequest
        .diagWebEvent({ kind: "react.goPage", target: `${target} dir=${dir}` })
        .catch(() => {});
      if (target < 0 || target >= pageKeys.length || target === safePage) return;
      setSlideDir(dir);
      setPage(target);
      setSlideToken((token) => token + 1);
    },
    [safePage, pageKeys.length],
  );

  // 拖入文件挂载成功后，等 mounts 页可用时自动跳转过去。
  useEffect(() => {
    if (!pendingMountsNav) return;
    const idx = pageKeys.indexOf("mounts");
    if (idx >= 0) {
      goPage(idx, 1);
      setPendingMountsNav(false);
    }
  }, [pendingMountsNav, pageKeys, goPage]);

  /**
   * 岛民世界（B5）：快照 → 世界状态的纯推导在 shared/island.ts，这里只接线动作。
   * 世界元素全部对应真实事件（无事件不渲染）；点击走既有深链 / 页内翻页。
   * B11：昼夜是自然天色，30s tick 里按 solarLocation 现算当天日出/日落 ——
   * 不用等主进程推快照，跨零点自动换日，季节变化 / 夏令时也自动跟随。
   */
  const [dayTick, setDayTick] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setDayTick((t) => t + 1), 30_000);
    return () => clearInterval(timer);
  }, []);
  const world = useMemo(() => {
    void dayTick; // 只为跨过日出/日落（以及跨零点换日）时重算。
    if (!snapshot) return null;
    const now = Date.now();
    const loc = snapshot.solarLocation;
    const daylight = loc ? solarDaylight(now, loc.lat, loc.lon) : null;
    return deriveIslandWorld(
      {
        agent: snapshot.agent,
        turnCompleted: snapshot.turnCompleted,
        permission: snapshot.permission,
        server: snapshot.server,
        downloads: snapshot.downloads,
        tasks: snapshot.tasks,
        issues: snapshot.issues,
        kbDocCount: snapshot.kbDocCount,
        idleUnloadAt: snapshot.idleUnloadAt,
        petAway: snapshot.petAway,
        activity: snapshot.activity,
        daylight,
        weather: snapshot.weather ?? null,
      },
      now,
    );
  }, [snapshot, dayTick]);

  // B19 灵宠：岛上住民种类（快照带 ISLAND_PET_KIND 原值，这里归一化）。
  const petKind = normalizePetKind(snapshot?.petKind);

  // 白泽图图鉴（B7 §1.C）：固定页序，解锁只随真实成果变化。
  const album = useMemo(
    () =>
      deriveAlbum(snapshot?.growth ?? { kbDocs: null, successTurns: null, serverIgnited: false }),
    [snapshot],
  );

  const openPermissionPage = useCallback(() => {
    // 授权卡片本来就长在岛上：纸飞机点击优先翻到授权页（卡片保持严肃样式，宠物不插话）。
    const idx = pageKeys.indexOf("permission");
    if (idx >= 0) {
      goPage(idx, 1);
      return;
    }
    void islandRequest
      .openAppAt({ app: "agent", conversationId: permission?.conversationId ?? undefined })
      .catch(() => {});
  }, [pageKeys, goPage, permission]);

  // 有待审批时装填药丸轻点拦截（见 pillClickRef 注）：展开 + 落到授权页。
  pillClickRef.current =
    permission != null
      ? () => {
          openPermissionPage();
          void islandRequest.setIslandExpanded({ expanded: true }).catch(() => {});
        }
      : null;

  // 审批上岛：新的待处理授权到达时自动翻到授权页（主进程负责展开岛，这里只
  // 负责让展开体第一眼就是那张卡片，不用再手动翻页）。按 id 判新，批复完成
  // 不会误翻；同一条授权重复推送也不翻。
  const seenPermissionId = useRef<string | null>(null);
  useEffect(() => {
    const id = permission?.id ?? null;
    const prev = seenPermissionId.current;
    seenPermissionId.current = id;
    if (id && id !== prev) {
      const idx = pageKeys.indexOf("permission");
      if (idx >= 0) goPage(idx, 1);
    }
  }, [permission?.id, pageKeys, goPage]);

  const worldActions = useMemo<IslandWorldActions>(
    () => ({
      openAgent: () => {
        void islandRequest
          .openAppAt({ app: "agent", conversationId: agent.conversationId ?? undefined })
          .catch(() => {});
      },
      openModels: () => {
        void islandRequest.openAppAt({ app: "models" }).catch(() => {});
      },
      openServer: () => {
        void islandRequest.openAppAt({ app: "server" }).catch(() => {});
      },
      openKb: () => {
        void islandRequest.openAppAt({ app: "kb" }).catch(() => {});
      },
      openPermissionPage,
      dragOutPet: () => {
        // B27：长按住民拖出岛 → 复用预热宠物窗（同一只 3D 宠已就绪）。
        // 失败（无光标/窗口没建成）时快照里 petAway 仍为 false，住民留在原地。
        void islandRequest.diagWebEvent({ kind: "react.dragOutPet", target: "-" }).catch(() => {});
        void islandRequest.petGrab().catch(() => {});
      },
    }),
    [agent.conversationId, openPermissionPage],
  );

  // 滚轮阈值：累计 8 才翻页，反向 200ms 防抖。方向键不接：NOACTIVATE 窗口拿不到
  // 键盘焦点（见 docs/dynamic-island-tradeoff-plan.md 第 7 节）。
  //
  // 实机结论：WM_MOUSEWHEEL 由系统发给**焦点窗口**，NOACTIVATE 的岛拿不到
  // （除非用户开了「悬停非活动窗口时滚动」）。所以主力翻页是点击箭头 + 横向拖拽，
  // 滚轮只作为兜底保留。
  const onWheel = useCallback(
    (event: React.WheelEvent) => {
      if (!open || pageKeys.length < 2) return;
      // 列表本身超出一屏时，滚轮先滚列表：否则永远只翻页，被切掉的那几行永远看不到。
      const body = bodyRef.current;
      if (body && body.scrollHeight > body.clientHeight + 1) return;
      const now = performance.now();
      const state = wheel.current;
      if (state.delta * event.deltaY < 0) state.delta = 0;
      state.at = now;
      state.delta += event.deltaY;
      if (Math.abs(state.delta) >= 8 && now - state.pageAt >= 200) {
        const next = state.delta < 0;
        state.delta = 0;
        state.pageAt = now;
        goPage(next ? safePage + 1 : safePage - 1, next ? 1 : -1);
      }
    },
    [open, safePage, pageKeys.length, goPage],
  );

  /** 横向拖拽翻页：按下 → 抬起位移 ≥24px 且横向占优才认，避免误触。 */
  const swipe = useRef<{ x: number; y: number } | null>(null);
  const onPointerDown = useCallback((event: React.PointerEvent) => {
    swipe.current = { x: event.clientX, y: event.clientY };
  }, []);
  const onPointerUp = useCallback(
    (event: React.PointerEvent) => {
      const start = swipe.current;
      swipe.current = null;
      if (!start || pageKeys.length < 2) return;
      const dx = event.clientX - start.x;
      const dy = event.clientY - start.y;
      if (Math.abs(dx) < 24 || Math.abs(dx) <= Math.abs(dy)) return;
      goPage(dx < 0 ? safePage + 1 : safePage - 1, dx < 0 ? 1 : -1);
    },
    [goPage, pageKeys.length, safePage],
  );
  const onPointerCancel = useCallback(() => {
    swipe.current = null;
  }, []);

  const activeKey = pageKeys[safePage] ?? null;
  const activeMeta = activeKey ? PAGE_META[activeKey] : null;
  const PageIcon = activeMeta?.icon ?? BotIcon;
  const pageCount = (key: IslandPageKey | null): number | null => {
    if (key === "permission") return widgets.permission && permission != null ? 1 : null;
    if (key === "mail") return widgets.mail && unreadMail > 0 ? unreadMail : null;
    if (key === "hitl") return widgets.hitl && hitlItems.length > 0 ? hitlItems.length : null;
    if (key === "downloads") return downloads.length > 0 ? downloads.length : null;
    if (key === "tasks") return tasks.length > 0 ? tasks.length : null;
    if (key === "notifications") return unread > 0 ? unread : null;
    if (key === "mounts") return mounts.length > 0 ? mounts.length : null;
    if (key === "album") return album.filter((p) => p.unlocked).length;
    return null;
  };
  const count = pageCount(activeKey);

  /** 长任务的取消：任务 id 前缀决定调哪条 RPC（与 island-state 的写入一致）。 */
  const cancelTask = (task: IslandTaskInfo) => {
    const rest = task.id.slice(task.id.indexOf(":") + 1);
    if (task.kind === "translate") return islandRequest.cancelTranslationBatched({ batchId: rest });
    if (task.kind === "skill")
      return islandRequest.skillsCancelInstall({ ref: task.subject ?? rest });
    return islandRequest.backupCancel({ taskId: rest });
  };

  const runningOrStarting = server.status === "running" || server.status === "starting";

  return (
    <div
      ref={stageRef}
      className={`stage dock-${dock}`}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
    >
      <div
        ref={islandRef}
        className={`island${open ? " open" : ""}`}
        onPointerDown={onIslandPointerDown}
      >
        {/* 不加 title：系统 tooltip 是独立窗口，悬停超过 ~0.5s 会盖住点击，
            导致「点岛回主窗」在真实使用中时灵时不灵（参考实现也没有 tooltip）。
            B15：按住头带拖动换位置；不越死区的按下松开仍是点岛回主窗。 */}
        <div className="header" onPointerDown={onHeaderPointerDown}>
          <IslandHeaderScene world={world ?? FALLBACK_WORLD} open={open} />
          <span className="brand-mark">
            {/* 迷你白泽住进品牌位（收起态剪影 §1.A）；表情 = 状态机出口；离家时画空窝。 */}
            <PetHeadMini pet={(world ?? FALLBACK_WORLD).pet} kind={petKind} />
          </span>
          <span className="pill-text">
            {widgets.agent && agent.running
              ? agent.title || t("island.agent.title")
              : !hasIndicator
                ? t("island.idle")
                : widgets.permission && permission != null
                  ? permission.count > 1
                    ? t("island.permission.badgeCount", { count: String(permission.count) })
                    : t("island.permission.badge")
                  : widgets.hitl && hitlItems.length > 0
                    ? t("island.hitl.badge", { count: String(hitlItems.length) })
                    : widgets.mail && unreadMail > 0
                      ? t("island.mail.badge", { count: String(unreadMail) })
                      : widgets.notifications && issues.length > 0
                        ? t("island.issues.badge", { count: String(issues.length) })
                        : widgets.notifications && unread > 0
                          ? t("island.notifications.badge", { count: String(unread) })
                          : widgets.tasks && taskRunning
                            ? firstTaskPercent != null
                              ? `${Math.floor(firstTaskPercent)}%`
                              : t("island.tasks.running")
                            : widgets.downloads && firstDownloadPercent != null
                              ? `${Math.floor(firstDownloadPercent)}%`
                              : serverStatusLabel(t, server.status)}
          </span>
          <span className="pill-dots">
            {widgets.agent && agent.running && <i className="dot blue pulse" />}
            {widgets.mail && unreadMail > 0 && <i className="dot blue" />}
            {widgets.hitl && hitlItems.length > 0 && <i className="dot red" />}
            {widgets.server && <i className={serverDotClass(server.status)} />}
            {widgets.tasks && taskRunning && <i className="dot blue pulse" />}
            {widgets.tasks && taskFailed && <i className="dot red" />}
            {widgets.downloads && firstDownloadPercent != null && <i className="dot blue" />}
            {widgets.notifications && (unread > 0 || issues.length > 0) && (
              <i className="dot red" />
            )}
            {turnCompleted && !agent.running && <i className="dot green" />}
          </span>
        </div>

        {/* B4 操作失败轻提示：悬在岛底部，2.6s 自动消失，不抢焦点不吃点击。 */}
        {actFailed && (
          <div className="act-fail" role="status">
            {t("island.actionFailed")}
          </div>
        )}

        {detailVisible && (
          <div className="island-body" ref={islandBodyRef}>
            {/* 岛民世界（B17 左厢宠物）：展开体按行分厢——左厢 = 世界竖条
                （132px 宽、整高），右厢 = 内容区。两厢互不重叠，白泽/树/
                火山/气泡任何时刻完整可见；收起时卸载，透明度跟随 reveal
                （A1：跟随走 --reveal CSS 变量，由 applyLayoutDom 每帧直写）。 */}
            {open && world && (
              <IslandWorldScenery
                world={world}
                actions={worldActions}
                style={{ opacity: "var(--reveal)" }}
                speech={open ? speech : null}
                kind={petKind}
              />
            )}
            <div
              className="detail"
              ref={detailRef}
              onWheel={onWheel}
              onPointerDown={onPointerDown}
              onPointerUp={onPointerUp}
              onPointerCancel={onPointerCancel}
            >
              {activeMeta && (
                <div className="page-head">
                  <div
                    key={slideToken}
                    className={`page-title ${slideDir > 0 ? "anim-next" : "anim-prev"}`}
                  >
                    <PageIcon className="page-icon" size={13} strokeWidth={2} />
                    <span className="page-label">{t(activeMeta.labelKey)}</span>
                    {count != null && <span className="page-count">{count}</span>}
                  </div>
                  <div className="page-nav">
                    {activeKey === "notifications" && unread > 0 && (
                      <button
                        type="button"
                        className="ghost"
                        onClick={() =>
                          act("mark-all-read", () => islandRequest.markNotificationsRead())
                        }
                      >
                        {t("island.notifications.markAll")}
                      </button>
                    )}
                    {activeKey === "mounts" && mounts.length > 0 && (
                      <button
                        type="button"
                        className="ghost danger"
                        disabled={busy != null}
                        onClick={() => act("clear-mounts", clearAllMounts)}
                      >
                        <Trash2Icon size={11} aria-hidden />
                        {t("island.mounts.clear")}
                      </button>
                    )}
                    {pageKeys.length > 1 && (
                      <>
                        <button
                          type="button"
                          className="nav-btn"
                          aria-label={t("island.page.prev")}
                          disabled={safePage <= 0}
                          onClick={() => goPage(safePage - 1, -1)}
                        >
                          <ChevronLeftIcon size={12} strokeWidth={2.4} />
                        </button>
                        <button
                          type="button"
                          className="nav-btn"
                          aria-label={t("island.page.next")}
                          disabled={safePage >= pageKeys.length - 1}
                          onClick={() => goPage(safePage + 1, 1)}
                        >
                          <ChevronRightIcon size={12} strokeWidth={2.4} />
                        </button>
                      </>
                    )}
                  </div>
                </div>
              )}
              <div
                key={slideToken}
                ref={bodyRef}
                className={`page-body ${slideDir > 0 ? "anim-next" : "anim-prev"}`}
                onScroll={syncOverflowHint}
              >
                {activeKey === "permission" && widgets.permission && permission != null && (
                  <div className="row">
                    <i className="dot amber pulse" />
                    <div className="row-main">
                      <span className="row-title">
                        {t("island.permission.title")}
                        {permission.count > 1
                          ? ` · ${t("island.permission.queue", { total: String(permission.count) })}`
                          : ""}
                      </span>
                      <span className="row-sub">
                        {permission.tool}
                        {permission.title ? ` · ${permission.title}` : ""}
                      </span>
                    </div>
                    {permission.permission === "external_directory" ? (
                      <>
                        <button
                          type="button"
                          className="primary"
                          disabled={busy != null}
                          onClick={() =>
                            act("permission-session", () =>
                              islandRequest.respondAgentPermission({
                                id: permission.id,
                                reply: "session",
                              }),
                            )
                          }
                        >
                          {t("island.permission.allowSession")}
                        </button>
                        <button
                          type="button"
                          disabled={busy != null}
                          onClick={() =>
                            act("permission", () =>
                              islandRequest.respondAgentPermission({
                                id: permission.id,
                                reply: "once",
                              }),
                            )
                          }
                        >
                          {t("island.permission.allowOnce")}
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          className="primary"
                          disabled={busy != null}
                          onClick={() =>
                            act("permission", () =>
                              islandRequest.respondAgentPermission({
                                id: permission.id,
                                reply: "once",
                              }),
                            )
                          }
                        >
                          {t("island.permission.allowOnce")}
                        </button>
                        <button
                          type="button"
                          className="primary"
                          disabled={busy != null}
                          onClick={() =>
                            act("permission-session", () =>
                              islandRequest.respondAgentPermission({
                                id: permission.id,
                                reply: "session",
                              }),
                            )
                          }
                        >
                          {t("island.permission.allowSession")}
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      disabled={busy != null}
                      onClick={() =>
                        act("permission", () =>
                          islandRequest.respondAgentPermission({
                            id: permission.id,
                            reply: "deny",
                          }),
                        )
                      }
                    >
                      {t("island.permission.deny")}
                    </button>
                    {permission.conversationId != null && (
                      <button
                        type="button"
                        className="ghost"
                        onClick={() =>
                          void islandRequest.openAppAt({
                            app: "agent",
                            conversationId: permission.conversationId as number,
                          })
                        }
                      >
                        {t("island.permission.details")}
                      </button>
                    )}
                  </div>
                )}

                {activeKey === "agent" &&
                  widgets.agent &&
                  (agents.length > 1 ? (
                    agents.map((a) => (
                      <div className="row" key={a.conversationId ?? undefined}>
                        <i className="dot blue pulse" />
                        <div className="row-main">
                          <span className="row-title">
                            {t("island.agent.elapsed", {
                              time: a.since != null ? formatDuration(now - a.since) : "",
                            })}
                          </span>
                          <span className="row-sub">{a.title || `#${a.conversationId ?? ""}`}</span>
                        </div>
                        <button
                          type="button"
                          disabled={busy != null || a.conversationId == null}
                          onClick={() =>
                            act("stop-agent", () =>
                              islandRequest.stopAgentRun({
                                conversationId: a.conversationId as number,
                              }),
                            )
                          }
                        >
                          {t("island.agent.stop")}
                        </button>
                      </div>
                    ))
                  ) : (
                    <div className="row">
                      <i className={agent.running ? "dot blue pulse" : "dot dim"} />
                      <div className="row-main">
                        <span className="row-title">
                          {agent.running
                            ? t("island.agent.elapsed", { time: elapsed })
                            : t("island.agent.idle")}
                        </span>
                        <span className="row-sub">
                          {agent.running
                            ? agent.title || `#${agent.conversationId ?? ""}`
                            : suggestion === "start_server"
                              ? t("island.suggestion.startServer")
                              : t("island.agent.title")}
                        </span>
                      </div>
                      {agent.running && (
                        <button
                          type="button"
                          disabled={busy != null || agent.conversationId == null}
                          onClick={() =>
                            act("stop-agent", () =>
                              islandRequest.stopAgentRun({
                                conversationId: agent.conversationId as number,
                              }),
                            )
                          }
                        >
                          {t("island.agent.stop")}
                        </button>
                      )}
                      {!agent.running && suggestion === "start_server" && (
                        <button
                          type="button"
                          className="primary"
                          disabled={busy != null}
                          onClick={() => act("start-server", () => islandRequest.startServer())}
                        >
                          {busy ? "…" : t("island.server.start")}
                        </button>
                      )}
                    </div>
                  ))}

                {activeKey === "mail" &&
                  widgets.mail &&
                  mails.map((item) => (
                    <div
                      className="row clickable"
                      key={item.id}
                      onClick={() => void islandRequest.openAppAt({ app: "mail" })}
                    >
                      <i className={item.read ? "dot dim" : "dot blue"} />
                      <div className="row-main">
                        <span className="row-title">
                          {item.subject || t("island.mail.noSubject")}
                        </span>
                        <span className="row-sub">{item.from}</span>
                      </div>
                      {!item.read && <i className="dot blue" />}
                    </div>
                  ))}

                {activeKey === "hitl" &&
                  widgets.hitl &&
                  hitlItems.map((item) => (
                    <div
                      className="row clickable"
                      key={item.itemId}
                      onClick={() => void islandRequest.openAppAt({ app: "hitl" })}
                    >
                      <i
                        className={
                          item.risk === "high"
                            ? "dot red"
                            : item.risk === "medium"
                              ? "dot amber"
                              : "dot blue"
                        }
                      />
                      <div className="row-main">
                        <span className="row-title">
                          {t(`hitl.kind_${item.kind}`)}
                          <span className="row-risk">{t(`hitl.risk_${item.risk}`)}</span>
                        </span>
                        {item.timeout != null && item.timeout < Date.now() && (
                          <span className="row-sub">{t("hitl.overdue")}</span>
                        )}
                      </div>
                      <button
                        type="button"
                        className="primary"
                        disabled={busy != null}
                        onClick={(event) => {
                          // 行本身是「打开 HITL 页」的点击区，按钮必须自己截断冒泡。
                          event.stopPropagation();
                          act(`hitl-${item.itemId}`, () =>
                            islandRequest.respondHitlReview({
                              itemId: item.itemId,
                              action: "approve",
                            }),
                          );
                        }}
                      >
                        {t("hitl.approve")}
                      </button>
                      <button
                        type="button"
                        disabled={busy != null}
                        onClick={(event) => {
                          event.stopPropagation();
                          act(`hitl-${item.itemId}`, () =>
                            islandRequest.respondHitlReview({
                              itemId: item.itemId,
                              action: "reject",
                            }),
                          );
                        }}
                      >
                        {t("hitl.reject")}
                      </button>
                    </div>
                  ))}

                {/* 失败聚合：三类系统错误排在最前，点一条直接跳对应页面。 */}
                {activeKey === "notifications" &&
                  widgets.notifications &&
                  issues.map((issue) => (
                    <div
                      className="row clickable"
                      key={issue.id}
                      onClick={() => void islandRequest.openAppAt({ app: issue.app })}
                    >
                      <i className="dot red" />
                      <div className="row-main">
                        <span className="row-title">{t(`island.issues.${issue.kind}`)}</span>
                        {issue.detail && <span className="row-sub">{issue.detail}</span>}
                      </div>
                      <ChevronRightIcon size={12} className="row-arrow" />
                    </div>
                  ))}

                {activeKey === "notifications" && widgets.notifications && turnCompleted && (
                  <div className="row">
                    <i className="dot green" />
                    <div className="row-main">
                      <span className="row-title">{t("island.turnCompleted")}</span>
                      <span className="row-sub">{turnCompleted.title}</span>
                    </div>
                  </div>
                )}

                {activeKey === "notifications" &&
                  widgets.notifications &&
                  notifications.map((item) => (
                    <div
                      className="row clickable"
                      key={item.id}
                      onClick={() => {
                        void islandRequest.markNotificationsRead({ ids: [item.id] });
                        if (item.conversationId != null) {
                          void islandRequest.openAppAt({
                            app: "agent",
                            conversationId: item.conversationId,
                          });
                        } else {
                          openMain();
                        }
                      }}
                    >
                      <i
                        className={
                          item.kind === "error"
                            ? "dot red"
                            : item.kind === "permission"
                              ? "dot amber"
                              : item.kind === "run_finished"
                                ? "dot green"
                                :                               item.kind === "automation"
                                ? "dot blue"
                                : item.kind === "update"
                                  ? "dot blue"
                                  : "dot dim"
                        }
                      />
                      <div className="row-main">
                        <span className="row-title">{item.title}</span>
                        {item.body && <span className="row-sub">{item.body}</span>}
                      </div>
                      {!item.read && <i className="dot blue" />}
                    </div>
                  ))}

                {activeKey === "mounts" &&
                  mounts.length > 0 &&
                  mounts.map((m) => (
                    <div
                      className={
                        "row mount-row" +
                        (draggingMountId === m.mountId ? "being-dragged" : "") +
                        (nearEdgeMountId === m.mountId ? "near-edge" : "")
                      }
                      key={m.mountId}
                      onPointerDown={(e) => onMountPointerDown(e, m)}
                    >
                      <i className="dot blue" />
                      <div className="row-main">
                        <span className="row-title">{m.name}</span>
                        <span className="row-sub">
                          {formatBytes(m.size)} · /mounts/{m.mountId}/
                        </span>
                      </div>
                      <button
                        type="button"
                        className="ghost"
                        disabled={busy != null}
                        onPointerDown={(e) => e.stopPropagation()}
                        onClick={(e) => {
                          e.stopPropagation();
                          act(`unmount-${m.mountId}`, () =>
                            islandRequest.islandFileUnmount({ mountId: m.mountId }),
                          );
                        }}
                      >
                        {t("island.mounts.unmount")}
                      </button>
                    </div>
                  ))}

                {activeKey === "mounts" && mounts.length === 0 && (
                  <EmptyState
                    icon={FileIcon}
                    title={t("island.mounts.none")}
                    hint={t("island.mounts.noneHint")}
                  />
                )}

                {/* 白泽图图鉴（B7 §1.C）：一兽/一景一页，解锁只随真实成果变化。
                锁定页展示解锁条件（不展示灰色假数据），本尊页永远解锁。 */}
                {activeKey === "album" &&
                  album.map((page) => (
                    <div className="row" key={page.id}>
                      <i className={page.unlocked ? "dot green" : "dot dim"} />
                      <div className="row-main">
                        <span className="row-title">{t(`island.album.${page.id}`)}</span>
                        <span className="row-sub">
                          {page.unlocked
                            ? t(`island.album.${page.id}Done`)
                            : t(`island.album.${page.id}Hint`)}
                        </span>
                      </div>
                    </div>
                  ))}

                {activeKey === "server" && widgets.server && (
                  <div className={`row${server.status === "error" ? " tone-error" : ""}`}>
                    <i className={serverDotClass(server.status)} />
                    <div className="row-main">
                      <span className="row-title">{serverStatusLabel(t, server.status)}</span>
                      <span className="row-sub">
                        {/* 端口放前面：模型名一长就会被截断，端口是能被操作的号码，不能被截掉。 */}
                        {server.port != null
                          ? `${t("island.server.port", { port: String(server.port) })} · `
                          : ""}
                        {server.modelLabel ?? t("island.server.noModel")}
                      </span>
                    </div>
                    <button
                      type="button"
                      className={runningOrStarting ? undefined : "primary"}
                      disabled={busy != null}
                      onClick={() =>
                        act("server", () =>
                          runningOrStarting
                            ? islandRequest.stopServer()
                            : islandRequest.startServer(),
                        )
                      }
                    >
                      {runningOrStarting ? t("island.server.stop") : t("island.server.start")}
                    </button>
                  </div>
                )}

                {activeKey === "downloads" &&
                  widgets.downloads &&
                  downloads.map((item) => {
                    const percent = item.percent;
                    // 状态点跟随真实状态：失败红、暂停黄、下载中蓝 —— 之前一律蓝色，
                    // 三个状态只能靠读文字区分。
                    const dot =
                      item.status === "failed"
                        ? "dot red"
                        : item.status === "paused"
                          ? "dot amber"
                          : item.status === "queued"
                            ? "dot dim"
                            : "dot blue";
                    return (
                      <div
                        className={`row download${item.status === "failed" ? " tone-error" : ""}`}
                        key={item.id}
                      >
                        <i className={dot} />
                        <div className="row-main">
                          {/* 不加 title：系统 tooltip 会盖住下面的暂停/取消按钮。 */}
                          <span className="row-title">{item.fileName || item.repo}</span>
                        </div>
                        <span className="download-status">
                          {item.status === "failed"
                            ? t("island.downloads.failed")
                            : item.status === "queued"
                              ? t("island.downloads.queued")
                              : percent != null
                                ? `${Math.floor(percent)}%`
                                : formatBytes(item.received)}
                        </span>
                        {item.status === "paused" || item.status === "failed" ? (
                          <button
                            type="button"
                            disabled={busy != null}
                            onClick={() =>
                              act("download-resume", () =>
                                islandRequest.resumeModelDownload({ id: item.id }),
                              )
                            }
                          >
                            {t("island.downloads.resume")}
                          </button>
                        ) : item.status === "downloading" ? (
                          <button
                            type="button"
                            disabled={busy != null}
                            onClick={() =>
                              act("download-pause", () =>
                                islandRequest.pauseModelDownload({ id: item.id }),
                              )
                            }
                          >
                            {t("island.downloads.pause")}
                          </button>
                        ) : null}
                        <button
                          type="button"
                          disabled={busy != null}
                          onClick={() =>
                            act("download-cancel", () =>
                              islandRequest.cancelModelDownload({ id: item.id }),
                            )
                          }
                        >
                          {t("island.downloads.cancel")}
                        </button>
                        {percent != null && (
                          <span className="track">
                            <i style={{ width: `${Math.max(0, Math.min(100, percent))}%` }} />
                          </span>
                        )}
                      </div>
                    );
                  })}

                {activeKey === "tasks" &&
                  widgets.tasks &&
                  tasks.map((task) => {
                    const dot =
                      task.status === "failed"
                        ? "dot red"
                        : task.status === "done"
                          ? "dot green"
                          : task.percent == null
                            ? "dot blue pulse"
                            : "dot blue";
                    const label = t(`island.tasks.kind.${task.kind}`);
                    const sub =
                      task.status === "failed"
                        ? (task.error ?? task.detail)
                        : (task.subject ?? task.detail);
                    const statusText =
                      task.status === "done"
                        ? t("island.tasks.done")
                        : task.status === "failed"
                          ? t("island.tasks.failed")
                          : task.percent != null
                            ? `${Math.floor(task.percent)}%`
                            : t("island.tasks.running");
                    return (
                      <div
                        className={`row download clickable${task.status === "failed" ? " tone-error" : ""}`}
                        key={task.id}
                        onClick={() => void islandRequest.openAppAt({ app: task.app })}
                      >
                        <i className={dot} />
                        <div className="row-main">
                          <span className="row-title">{label}</span>
                          {sub && <span className="row-sub">{sub}</span>}
                        </div>
                        <span className="download-status">{statusText}</span>
                        {task.status === "running" && task.cancelable && (
                          <button
                            type="button"
                            disabled={busy != null}
                            onClick={(event) => {
                              // 行本身是「打开对应页面」的点击区，按钮必须自己截断冒泡。
                              event.stopPropagation();
                              act(`cancel-task-${task.id}`, () => cancelTask(task));
                            }}
                          >
                            {t("island.downloads.cancel")}
                          </button>
                        )}
                        {task.percent != null ? (
                          <span className="track">
                            <i style={{ width: `${Math.max(0, Math.min(100, task.percent))}%` }} />
                          </span>
                        ) : task.status === "running" ? (
                          <span className="track indeterminate">
                            <i />
                          </span>
                        ) : null}
                      </div>
                    );
                  })}

                {activeKey === "permission" && widgets.permission && permission == null && (
                  <EmptyState
                    icon={ShieldAlertIcon}
                    title={t("island.permission.none")}
                    hint={t("island.permission.noneHint")}
                  />
                )}
                {activeKey === "mail" && widgets.mail && mails.length === 0 && (
                  <EmptyState
                    icon={MailIcon}
                    title={t("island.mail.none")}
                    hint={t("island.mail.noneHint")}
                  />
                )}
                {activeKey === "hitl" && widgets.hitl && hitlItems.length === 0 && (
                  <EmptyState
                    icon={ClipboardCheckIcon}
                    title={t("island.hitl.none")}
                    hint={t("island.hitl.noneHint")}
                  />
                )}
                {activeKey === "downloads" && widgets.downloads && downloads.length === 0 && (
                  <EmptyState
                    icon={DownloadIcon}
                    title={t("island.downloads.none")}
                    hint={t("island.downloads.noneHint")}
                  />
                )}
                {activeKey === "tasks" && widgets.tasks && tasks.length === 0 && (
                  <EmptyState
                    icon={ListChecksIcon}
                    title={t("island.tasks.none")}
                    hint={t("island.tasks.noneHint")}
                  />
                )}
                {activeKey === "notifications" &&
                  widgets.notifications &&
                  notifications.length === 0 &&
                  issues.length === 0 &&
                  !turnCompleted && (
                    <EmptyState
                      icon={BellIcon}
                      title={t("island.notifications.none")}
                      hint={t("island.notifications.noneHint")}
                    />
                  )}
                {pageKeys.length === 0 && (
                  <EmptyState
                    icon={BotIcon}
                    title={t("island.empty")}
                    hint={t("island.emptyHint")}
                  />
                )}
              </div>
              {pageKeys.length > 1 && (
                <div className="page-dots">
                  {pageKeys.map((key, index) => (
                    <button
                      key={key}
                      type="button"
                      className={`page-dot${index === safePage ? " active" : ""}`}
                      aria-label={t("island.page.goto", { page: String(index + 1) })}
                      aria-current={index === safePage}
                      onClick={() => goPage(index, index > safePage ? 1 : -1)}
                    />
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
