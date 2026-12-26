import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronDownIcon,
  CircuitBoardIcon,
  Loader2Icon,
  MessageSquarePlusIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { useChatStore } from "@stores/chat";
import { useAgentStore } from "@stores/agent";
import { useAppStore } from "@stores/app";
import { useT } from "@stores/ui-lang";
import { useSmartFollow } from "../hooks/use-smart-follow";
import { AgentSessionSidebar } from "./agent/session-sidebar";
import { conversationQueryOptions } from "./agent/conversation-queries";
import { AgentComposer } from "./agent/composer";
import { activateNewSession, newTaskWorkspace } from "./agent/new-session";
import { AgentRightPanel } from "./agent/right-panel";
import { AgentAssistantMessage, AgentUserMessage } from "./agent/message";
import { CapabilityCard } from "./agent/capability-card";
import { AgentSearchDialog, AgentTopbar, WorkPanelToggle } from "./agent/topbar";
import { SelectionQuoteToolbar } from "./agent/selection-quote-toolbar";
import { MessageRail } from "./agent/message-rail";
import {
  AgentAutomationsView,
  AgentPluginsView,
  AgentSkillsView,
} from "./agent/agent-views";
import type { AgentEventRow, AgentMode } from "../../bun/agent";

const MODES: AgentMode[] = ["chat", "agent", "plan", "goal"];

/**
 * 没有轨迹的消息共用这一个空数组。
 * 原来写 `eventsByMessage.get(id) ?? []` —— 每次渲染都新建一个 `[]`，
 * 消息行上的 memo 永远命中不了，等于没加。
 */
const EMPTY_EVENTS: AgentEventRow[] = [];

/** 会话当前是否运行中（后端推来 / 查来的运行态，见下面的 runStateQuery）。 */
function useAgentRunning() {
  const running = useAgentStore((s) => s.running);
  const streaming = useChatStore((s) => s.streaming);
  return running || streaming;
}

/**
 * 消息流 + 输入区。
 *
 * 这一层只做「取数据 + 排版」：会话上下文（事件 / 待办 / 产出物 / 目标 / 方案 /
 * 快照）在这里一次性取回并写进 store，下面各组件从 store 读，避免每个子组件
 * 各自打一遍 RPC。
 */
function AgentConversation({
  conversationId,
  defaultWorkspace,
}: {
  conversationId: number;
  /** 全局默认工作区：会话没指定自己的目录时要跟到它。 */
  defaultWorkspace: string;
}) {
  const t = useT();
  const activeMessages = useChatStore((s) => s.activeMessages);
  const events = useAgentStore((s) => s.events);
  const mode = useAgentStore((s) => s.mode);
  const {
    scrollRef,
    contentRef,
    isAtBottom,
    unreadCount,
    scrollToBottom,
    scrollToOffset,
    stickToBottom,
    onNewContent,
  } = useSmartFollow();

  // 先登记当前会话，后到的 agentEvent 才会被 appendEvent 接收。
  useEffect(() => {
    useAgentStore.getState().setConversationId(conversationId);
  }, [conversationId]);

  // queryKey/queryFn 与侧栏 hover 预取共用一份定义，避免"预取了一个 key、
  // 打开会话却等另一个 key"的漂移（见 conversation-queries.ts）。
  const queryClient = useQueryClient();
  const q = conversationQueryOptions(conversationId);

  const convQuery = useQuery(q.conversation);

  const eventsQuery = useQuery(q.events);
  useEffect(() => {
    if (eventsQuery.data) useAgentStore.getState().setEvents(eventsQuery.data.events);
  }, [eventsQuery.data]);

  /**
   * 运行态以后端为准。
   *
   * 前端那个"发送时置 true"的标记只在**本窗口发的**那一轮上成立：刷新窗口、切走再
   * 切回来、自动化在后台起的运行都不经过它 —— 那些情况下界面会把一个正在干活的会话
   * 显示成已经结束（不转圈、按钮变回「发送」），看着就是"不知道它还在不在干活"。
   * 所以打开会话先取一次真实状态，之后靠 agentRunState 推送跟；再按 5 秒兜底重取
   * 一次防止某条推送没送到（很便宜：后端只是查一个 Set）。
   */
  const runStateQuery = useQuery({ ...q.runState, refetchInterval: 5000 });
  useEffect(() => {
    if (runStateQuery.data) {
      useAgentStore.getState().setRunningFor(conversationId, runStateQuery.data.running);
    }
    // dataUpdatedAt 必须进依赖：React Query 默认结构共享，后端一直报 false 时 data 引用
    // 不变，effect 不会重跑 —— 宽限窗口内被吞掉的那次 false 就再没有机会纠正了。
  }, [runStateQuery.data, runStateQuery.dataUpdatedAt, conversationId]);

  // 打开会话时恢复上下文：待办清单、产出物、以及还挂着等的授权 / 提问。
  const interactionsQuery = useQuery(q.interactions);
  const todosQuery = useQuery(q.todos);
  const artifactsQuery = useQuery(q.artifacts);
  // 目标（Goal 模式）与方案（Plan 模式）：都是"当前会话的一件事"，按会话取一次。
  const goalQuery = useQuery(q.goal);
  const planQuery = useQuery(q.plan);

  /**
   * 回合快照（对齐 Codex 的回合安全网）：每条助手消息对应一个开工快照，
   * 有快照的消息才会出现「撤销本轮」。关掉开关 / 没有 git 时列表为空，按钮自然不显示。
   */
  const snapshotsQuery = useQuery(q.snapshots);
  const snapshotsByMessage = useMemo(() => {
    const map = new Map<number, { id: string; label: string }>();
    for (const snapshot of snapshotsQuery.data?.snapshots ?? []) {
      if (snapshot.messageId != null)
        map.set(snapshot.messageId, { id: snapshot.id, label: snapshot.label });
    }
    return map;
  }, [snapshotsQuery.data]);

  useEffect(() => {
    const store = useAgentStore.getState();
    if (interactionsQuery.data) {
      store.setPermissions(interactionsQuery.data.permissions);
      store.setQuestions(interactionsQuery.data.questions);
    }
    // todos 的唯一 store 写入点：缓存是单一事实源（推送 rpc.ts / 追平下方 catchUp
    // 都只写缓存），这里从缓存水合。别在这里之外直接 setTodos —— 缓存里的挂载期
    // 快照一旦陈旧，兄弟 query 的 data 一变就会把旧清单盖回 store（回灌 bug）。
    if (todosQuery.data) store.setTodos(todosQuery.data.todos);
    if (artifactsQuery.data) store.setArtifacts(artifactsQuery.data.artifacts);
    // 目标 / 方案：拿到之前不要用 undefined 覆盖（推送可能已经先到了）。
    if (goalQuery.data) store.setGoal(goalQuery.data.goal);
    if (planQuery.data) {
      const plan = planQuery.data.plan;
      store.setPlan(plan ? { approvedAt: plan.approvedAt, chars: plan.content.length } : null);
    }
  }, [
    interactionsQuery.data,
    todosQuery.data,
    artifactsQuery.data,
    goalQuery.data,
    planQuery.data,
  ]);

  // 会话自己的工作区（没设过就跟随全局）。
  const conversationWorkspace = convQuery.data?.conversation?.workspace ?? "";
  useEffect(() => {
    // 还没取回来就先不动 store：这时分不清"跟随全局"和"还没读到"。
    if (!convQuery.data) return;
    if (conversationWorkspace) {
      useAgentStore.getState().setWorkspace(conversationWorkspace);
      useAgentStore.getState().setWorkspaceIsDefault(false);
    } else {
      // 跟随全局的会话：把 store 拨回全局默认。store 的工作区只用于 UI 显示
      //（chip 上的名字、@ 提及搜索范围），实际运行目录由后端 workspaceForConversation 查数据库。
      // 但留着上一个项目的路径会让 chip 显示错误，用户以为没切过来。
      useAgentStore.getState().setWorkspace(defaultWorkspace);
      useAgentStore.getState().setWorkspaceIsDefault(true);
    }
  }, [convQuery.data, conversationWorkspace, defaultWorkspace]);

  // 切换会话：清掉上一个会话的流式状态。运行态在 setConversationId 里一并清掉了 ——
  // 那次写入必须排在"按后端补齐运行态"之前，两个 effect 抢同一个字段就会互相盖。
  useEffect(() => {
    useChatStore.getState().setStreaming(false);
  }, [conversationId]);

  // 服务端消息合并（不是整体替换）：正在流式的正文不会被服务端那份空内容覆盖。
  useEffect(() => {
    if (convQuery.data) useChatStore.getState().mergeServerMessages(convQuery.data.messages);
  }, [convQuery.data]);

  // 新消息 / 新事件进来时由智能跟随 Hook 决定是否滚动：
  // 用户贴底 → 跟随；用户上翻 → 不滚，显示"回到底部"按钮。
  // ⚠️ 依赖数组是"触发器"而非"引用值"（依赖即触发器模式）：onNewContent 引用稳定，
  // 流式 content/reasoning 追加、新消息与新事件全靠下列依赖驱动本 effect。
  // 精简成 [onNewContent] 会让智能跟随在挂载后彻底失效（lint 的 extra-dependencies
  // 警告在此处是误报，保留不改）。
  const lastForScroll = activeMessages[activeMessages.length - 1];
  useEffect(() => {
    onNewContent();
  }, [
    activeMessages.length,
    lastForScroll?.content,
    lastForScroll?.reasoning,
    events.length,
    onNewContent,
  ]);

  /**
   * 用户发出新消息 = 明确意图：哪怕刚才在上翻看历史，也瞬间贴底跟上新一轮
   * （ChatGPT / Claude 同款行为）。助手消息的流式追加不走这里 —— 那由智能
   * 跟随 Hook 按"是否贴底"决定，用户上翻时不打断阅读。
   */
  const tailForJumpRef = useRef<{ id: number; role: string } | null>(null);
  useEffect(() => {
    const tail = activeMessages[activeMessages.length - 1];
    if (!tail) return;
    const prev = tailForJumpRef.current;
    tailForJumpRef.current = { id: tail.id, role: tail.role };
    if (tail.role === "user" && prev?.id !== tail.id) stickToBottom();
  }, [activeMessages, stickToBottom]);

  /** 事件按所属消息预分组：原来在 messages.map 里逐个 filter 事件，消息一多就是 O(n×m)。 */
  const eventsByMessage = useMemo(() => {
    const map = new Map<number, typeof events>();
    for (const event of events) {
      if (event.messageId == null) continue;
      const bucket = map.get(event.messageId);
      if (bucket) bucket.push(event);
      else map.set(event.messageId, [event]);
    }
    return map;
  }, [events]);

  /**
   * 产出物不再按消息分组挂进会话区：产物统一进右侧面板的产出物页签，
   * 新产物推送时由 rpc.ts 的 agentArtifact 自动打开该页签（当前会话才开）。
   */

  const hasMessages = activeMessages.length > 0;
  /**
   * 首屏还在取会话：store 里的消息要靠下面的 effect 从查询结果水合，拿到之前
   * `hasMessages` 是 false。若此时就渲染「hero + 能力总览」，数据一到整块被
   * 消息列表顶掉 —— 打开会话时最刺眼的一次跳动。这期间改为占位骨架。
   */
  const pendingThread =
    !hasMessages && (convQuery.isLoading || (convQuery.data?.messages.length ?? 0) > 0);
  const running = useAgentRunning();
  const conversationModel = convQuery.data?.conversation?.modelId ?? undefined;

  /**
   * 轨迹的兜底追平（`afterId` 增量）。
   *
   * 轨迹在界面上主要靠 `agentEvent` 推送一条条追加，而推送会丢：窗口被系统节流、
   * webview 刷新过、消息在信道里掉了 —— 库里照写不误，界面却停在丢消息的那一刻，
   * 看起来就是"执行到一半记录加不上"，而且不会再自己好（打开会话时的整份加载是唯一
   * 的补救）。所以跑动中每几秒按 id 只取新增的那几条并进列表，收尾（running 转 false）
   * 再补一次：正常情况下每次返回空数组，几乎不花钱。
   *
   * 待办清单（todos）同病同治：todo_write 的 `agentTodos` 推送一丢，输入框上方的
   * 待办面板就冻结在上一次收到的快照 —— 表现为"Agent 都跑完了，任务栏还停在中途
   * 状态，切一下会话才好"。DB 是账本，追平时整份拉回写进查询缓存（清单很小，
   * 便宜），store 从缓存水合；补拉时机与轨迹完全一致。
   */
  useEffect(() => {
    const catchUp = async () => {
      const known = useAgentStore.getState().events;
      const afterId = known.length > 0 ? known[known.length - 1]!.id : 0;
      try {
        const data = await rpcClient.listAgentEvents({ conversationId, afterId });
        // 请求在途时用户可能已经切到别的会话：过期的追平结果不能写进去。
        if (useAgentStore.getState().conversationId !== conversationId) return;
        if (data.events.length > 0) useAgentStore.getState().mergeEvents(data.events);
      } catch {
        // 追平失败不影响这一屏：下一次 tick / 下一次打开会话会再对齐。
      }
      try {
        const data = await rpcClient.listAgentTodos({ conversationId });
        // 同上：不设守卫的话，切会话前发出的旧清单会盖掉新会话的空清单。
        if (useAgentStore.getState().conversationId !== conversationId) return;
        // 写查询缓存而不是 store：store 只从缓存水合（见上方 effect）。推送与追平
        // 两条路都落缓存，才不会出现"缓存里的旧快照经水合 effect 回灌 store"的
        // 双写源打架（规则与 rpc.ts 的 agentTodos 推送一致）。
        queryClient.setQueryData(["agent-todos", conversationId], { todos: data.todos });
      } catch {
        // 同上：下一轮追平会再对齐。
      }
    };
    if (!running) {
      void catchUp();
      return;
    }
    // running 刚翻 true 也先补一拍：setInterval 的首拍在 +4s，若起点前有推送丢失，
    // 开跑头几秒面板会停在上一轮的旧清单上 —— "过了一会儿才同步"的观感源头之一。
    void catchUp();
    const timer = window.setInterval(() => void catchUp(), 4000);
    return () => window.clearInterval(timer);
  }, [running, conversationId, queryClient]);

  // 只有最后一条助手消息在流式时才转圈：前面的消息早就结束了。
  const lastMessage = activeMessages[activeMessages.length - 1];

  /**
   * 划词引用「添加到会话」：把选中内容塞进 pendingQuote，Composer 的 effect 会把它
   * 收成引用 chip 并聚焦输入框。用户本来就在当前会话，不需要任何导航；也不调 setMode
   * —— 划词引用是往现有上下文里补材料，不该改变用户当前的 Agent 模式。
   * sourceConversationId 记的是**来源会话**（当前的 conversationId）：引用落到别的
   * 会话（如「添加到新会话」）时，那边的 composer 靠它知道原文不在本会话、不可定位。
   */
  const addQuoteToConversation = (quote: { text: string; messageId: string | null }) => {
    useChatStore.getState().setPendingQuote({
      text: quote.text,
      sourceConversationId: conversationId,
      messageId: quote.messageId ?? undefined,
    });
  };

  /**
   * 划词引用「添加到新会话」：新建一条会话再把引用塞进 pendingQuote —— 新会话的
   * Composer 挂载后 effect 会把它收成 chip（草稿加载会为 pendingQuote 让路）。
   * 工作区传空串跟随全局默认（与 delegate-to-agent 先例一致）；不调 setMode（理由
   * 同上）；useAppStore / useRouter 不用动 —— 用户已在 agent 页会话视图，setSubView
   * 在 activateNewSession 里会一并切好。sourceConversationId 仍是**来源会话**（旧的
   * conversationId），即使即将切进新会话 —— 新会话里的 chip 因此知道原文不在本会话。
   */
  const addQuoteToNewSession = async (quote: { text: string; messageId: string | null }) => {
    try {
      const { session } = await rpcClient.createAgentSession({});
      activateNewSession(queryClient, session, "");
      useChatStore.getState().setPendingQuote({
        text: quote.text,
        sourceConversationId: conversationId,
        messageId: quote.messageId ?? undefined,
      });
      useAgentStore.getState().setSubView("chat");
    } catch (error) {
      // 新会话建不出来（RPC 抛错）：沿用输入框上方的运行错误条提示。
      useAgentStore.getState().setRunError(String(error));
    }
  };

  return (
    <>
      {/* thread-frame：thread-scroll 的 relative 包裹层，消息定位轨道挂在框内左缘
          （rail 放进滚动容器会随内容滚走）。「回到底部」浮钮不在这里 —— 它以
          .pi-main 为包含块、按输入区实测高定位，挪进来 bottom 就不对了。 */}
      <div className="thread-frame">
        <div ref={scrollRef} className="thread-scroll">
          <div ref={contentRef} className="thread-content">
            {!hasMessages ? (
              pendingThread ? (
                /* 会话消息还没水合进来：占位骨架撑住版式，避免先闪一屏 hero 再被消息顶掉 */
                <div className="thread-loading" aria-busy="true" aria-live="polite">
                  <div />
                  <div />
                  <div />
                </div>
              ) : (
                <>
                  <div className="thread-hero">
                    <span className="thread-hero-mark">
                      <CircuitBoardIcon size={22} aria-hidden />
                    </span>
                    <p className="thread-hero-title">{t("agent.transcript.hero")}</p>
                    <p className="thread-hero-hint">{t("agent.transcript.heroHint")}</p>
                  </div>
                  {/* 能力总览：新会话正是「不知道 Agent 能干什么」的时刻，3 秒看懂
                      五项能力 × 三态（本地/在线/未配置），未就绪行带「去配置」。 */}
                  <CapabilityCard />
                </>
              )
            ) : (
              activeMessages.map((message) => {
                const isLast = message.id === lastMessage?.id;
                const isStreamingMessage = running && isLast && message.role === "assistant";

                if (message.role === "user") {
                  return (
                    <AgentUserMessage
                      key={message.id}
                      message={message}
                      conversationId={conversationId}
                    />
                  );
                }

                return (
                  <AgentAssistantMessage
                    key={message.id}
                    message={message}
                    conversationId={conversationId}
                    conversationModel={conversationModel}
                    events={eventsByMessage.get(message.id) ?? EMPTY_EVENTS}
                    streaming={isStreamingMessage}
                    snapshot={snapshotsByMessage.get(message.id)}
                  />
                );
              })
            )}
          </div>
        </div>
        <MessageRail scrollRef={scrollRef} scrollToOffset={scrollToOffset} />
      </div>

      {/* 不在底部时显示"回到底部"按钮：absolute 相对于 pi-main（position: relative）。
          bottom 由 CSS 按输入区实测高（--pi-dock-h）算出，浮在输入区上方而不是压在它上面；
          面板展开时 CSS 再把 right 挪到避让量之外（.scroll-bottom-btn）。 */}
      {!isAtBottom && (
        <button
          type="button"
          onClick={scrollToBottom}
          className="scroll-bottom-btn absolute right-4 z-10 flex items-center gap-1 rounded-full bg-primary px-3 py-1.5 text-xs text-primary-foreground shadow-lg transition-opacity hover:opacity-90"
        >
          <ChevronDownIcon size={14} aria-hidden />
          {unreadCount > 0 && (
            <span className="ml-0.5 rounded-full bg-primary-foreground/20 px-1.5">
              {unreadCount}
            </span>
          )}
          {t("agent.scrollBottom")}
        </button>
      )}

      {/* 划词引用浮动工具条：选区落在消息正文里才显示（显示/隐藏与定位都在组件内），
          两个动作回调在上面接通。 */}
      <SelectionQuoteToolbar
        onAddToConversation={addQuoteToConversation}
        onAddToNewSession={addQuoteToNewSession}
      />

      {/* scrollToOffset：引用 chip 双击定位走守卫跳转，流式不被拽回（见 composer 的 locateQuoteSource） */}
      <AgentComposer
        conversationId={conversationId}
        mode={mode}
        scrollToOffset={scrollToOffset}
      />
    </>
  );
}

/** 会话为空时的占位（还没建出会话时显示）。 */
function EmptyAgent({ onCreate, pending }: { onCreate: () => void; pending: boolean }) {
  const t = useT();
  return (
    <div className="thread-scroll">
      <div className="thread-content">
        <div className="thread-hero">
          {pending ? (
            <Loader2Icon
              size={22}
              className="animate-spin"
              style={{ color: "var(--ds-text-muted)" }}
            />
          ) : (
            <>
              <span className="thread-hero-mark">
                <CircuitBoardIcon size={22} aria-hidden />
              </span>
              <p className="thread-hero-title">{t("agent.placeholder")}</p>
              <button type="button" className="composer-panel-btn primary" onClick={onCreate}>
                <MessageSquarePlusIcon size={13} aria-hidden />
                {t("agent.session.new")}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/**
 * Agent 工作台：侧栏 | 主区 | 右侧面板。
 *
 * 主区在「会话 / 子视图」之间切换（搜索、自动化、插件、技能都在主区里打开，
 * 不弹新窗口）。侧栏可收起 —— 收起后宽度归零并让主区的内容上限收紧，
 * 读长回答时能多出两百多像素。
 */
export function AgentWindow() {
  const activeConversationId = useChatStore((s) => s.activeConversationId);
  const activeApp = useAppStore((s) => s.activeApp);
  const subView = useAgentStore((s) => s.subView);
  const panelOpen = useAgentStore((s) => s.panelOpen);
  const panelWidth = useAgentStore((s) => s.panelWidth);
  const searchOpen = useAgentStore((s) => s.searchOpen);
  const queryClient = useQueryClient();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  void activeApp;

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });

  // 未指定工作区时向后端要默认的（~/.yanzhiti-desk/workspace，不存在会自动创建）。
  const defaultWorkspaceQuery = useQuery({
    queryKey: ["agent-workspace"],
    queryFn: () => rpcClient.getAgentWorkspace(undefined),
  });

  // 模式持久化在设置里，首次进入时同步到 store。
  // 注意：workspace 不在这里同步 —— 会话自己的工作区由 AgentConversation 的 effect 负责，
  // 跟随全局的会话也由那里把全局默认拨进去。如果在这里也写，settingsData 每次被
  // invalidate（选完工作区 / 改设置都会触发）就会把 store 里的 workspace 覆盖回全局默认，
  // 用户刚选的项目目录瞬间被冲掉 —— 表现为「点一次没用，要点两次」。
  // 首次进入时同步全局默认 workspace 到 store（仅一次）。
  // 后续不再覆盖 —— 会话级工作区由 AgentConversation 的 effect 独立管理。
  // 如果在这里反复写，settingsData 每次 invalidate（选完工作区 / 改设置都会触发）
  // 就会把 store 里的 workspace 覆盖回全局默认，用户刚选的项目目录瞬间被冲掉
  // —— 表现为「点一次没用，要点两次」。
  const settingsLoadedRef = useRef(false);
  useEffect(() => {
    const settings = settingsData?.settings;
    if (!settings) return;
    const nextMode = settings.AGENT_MODE as AgentMode;
    if (MODES.includes(nextMode)) useAgentStore.getState().setMode(nextMode);
    // 只在两个条件都满足时才写初始值：首次加载 + defaultWorkspace 已返回。
    // settingsLoadedRef 保证只写一次；defaultWorkspace 未就绪时等它回来再写。
    if (!settingsLoadedRef.current) {
      const configured = (settings.AGENT_WORKSPACE ?? "").trim();
      const defaultWs = defaultWorkspaceQuery.data?.workspace ?? "";
      if (defaultWs || configured) {
        useAgentStore.getState().setWorkspace(configured || defaultWs);
        useAgentStore.getState().setWorkspaceIsDefault(!configured);
        settingsLoadedRef.current = true;
      }
      // defaultWs 和 configured 都为空时，等 defaultWorkspaceQuery 返回再设（不设 ref）。
    }
  }, [settingsData, defaultWorkspaceQuery.data]);

  const createMutation = useMutation({
    // 带工作区 = 在某个项目文件夹里开新会话（侧栏项目段的 ＋ / 打开工作区）。
    mutationFn: (workspace?: string) =>
      rpcClient.createAgentSession(workspace?.trim() ? { workspace } : {}),
    onSuccess: (data) => {
      activateNewSession(queryClient, data.session, defaultWorkspaceQuery.data?.workspace ?? "");
    },
  });

  /**
   * 「新任务」：一律建在全局默认工作区，不继承当前会话的项目目录（否则新任务会
   * 被归到别的项目分组里，用户找不到）。项目内新建走侧栏项目行的 ＋。
   */
  const createNewTask = useCallback(() => {
    createMutation.mutate(newTaskWorkspace());
  }, [createMutation]);

  // ⌘N 新建任务 / ⌘K 搜索会话。挂在 AgentWindow 而不是会话视图上：侧栏的动作区在
  // 空状态、自动化、插件这些子视图里同样可见，它对快捷键的提示（⌘N / ⌘K）在这里
  // 才全部成立。
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey)) return;
      const key = event.key.toLowerCase();
      if (key === "k") {
        event.preventDefault();
        useAgentStore.getState().setSearchOpen(true);
      } else if (key === "n") {
        event.preventDefault();
        // 切回会话列表由 createMutation.onSuccess 负责，这里只发起。
        createNewTask();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [createNewTask]);

  // 与对话一致：优先复用一个空会话，避免反复进入累积空白 session。
  const conversationsQuery = useQuery({
    queryKey: ["conversations", "agent"],
    queryFn: () => rpcClient.listConversations({ app: "agent" }),
  });

  useEffect(() => {
    if (activeConversationId != null) return;
    if (conversationsQuery.isLoading && !conversationsQuery.data) return;
    const empty = conversationsQuery.data?.conversations?.find((c) => (c.messageCount ?? 0) === 0);
    if (empty) {
      useChatStore.getState().setActiveConversation(empty.id);
      useChatStore.getState().setActiveMessages([]);
      useChatStore.getState().setStreaming(false);
    } else if (!createMutation.isPending) {
      createNewTask();
    }
  }, [
    activeConversationId,
    conversationsQuery.data,
    conversationsQuery.isLoading,
    createMutation,
    createNewTask,
  ]);

  return (
    <div
      className={`pi-scope pi-agent${sidebarCollapsed ? " sidebar-collapsed" : ""}${
        panelOpen && activeConversationId != null ? " workpanel-open" : ""
      }`}
      /* 面板宽度也挂到根上（.wp 上的内联变量只在自己子树生效）：
         主区 / 输入区要按实际宽度避让，拖 splitter 改宽时实时跟随。 */
      style={{ "--pi-workpanel-w": `${panelWidth}px` } as React.CSSProperties}
    >
      <AgentSessionSidebar
        activeConversationId={activeConversationId}
        collapsed={sidebarCollapsed}
        onNewTask={(workspace) => (workspace ? createMutation.mutate(workspace) : createNewTask())}
        onOpenSearch={() => useAgentStore.getState().setSearchOpen(true)}
        onToggleSidebar={() => setSidebarCollapsed(true)}
      />

      <section className="pi-main">
        <AgentTopbar
          sidebarCollapsed={sidebarCollapsed}
          onToggleSidebar={() => setSidebarCollapsed((v) => !v)}
          onNewTask={createNewTask}
          onOpenSearch={() => useAgentStore.getState().setSearchOpen(true)}
        />
        <WorkPanelToggle />

        {subView === "automations" ? (
          <AgentAutomationsView />
        ) : subView === "skills" ? (
          <AgentSkillsView />
        ) : subView === "plugins" ? (
          <AgentPluginsView />
        ) : activeConversationId != null ? (
          <AgentConversation
            key={activeConversationId}
            conversationId={activeConversationId}
            defaultWorkspace={defaultWorkspaceQuery.data?.workspace ?? ""}
          />
        ) : (
          <EmptyAgent onCreate={createNewTask} pending={createMutation.isPending} />
        )}
      </section>

      {activeConversationId != null ? (
        <AgentRightPanel conversationId={activeConversationId} />
      ) : null}

      <AgentSearchDialog
        open={searchOpen}
        onClose={() => useAgentStore.getState().setSearchOpen(false)}
      />
    </div>
  );
}
