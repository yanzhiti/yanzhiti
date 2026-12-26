import { Electroview } from "electrobun/view";
import type { AppRPC } from "../../bun/rpc";
import { queryClient } from "../components/providers";
import { useUpdateStore } from "./update-store";
import { useServerStore } from "../stores/server";
import { useServedStore } from "../stores/served";
import { useTranslateStore } from "../stores/translate";
import { useChatStore } from "../stores/chat";
import { useAgentStore } from "../stores/agent";
import { useBrowserPanelStore } from "../stores/browser-panel";
import { StreamBatcher } from "./stream-batcher";
import { detectRepetition } from "../../shared/repetition";
import { useTerminalStore } from "../stores/terminal";
import { useVoiceCallStore } from "../stores/voice-call";
import { useSimulStore } from "../stores/simul-interpret";
import { useModelDownloadStore } from "../stores/model-download";
import { useEngineDownloadStore } from "../stores/engine-download";
import { useSolidcraftDownloadStore } from "../stores/solidcraft-download";
import { useCraftAnythingDownloadStore } from "../stores/craftanything-download";
import { useReasonNetworkDownloadStore } from "../stores/reasonnetwork-download";
import { useGatewayStore } from "../stores/gateway";
import { useMlxInstallStore } from "../stores/mlx-install";
import { useMlxModelDownloadStore } from "../stores/mlx-model-download";
import { useMlxModelRunStore } from "../stores/mlx-model-run";
import { useDiffusersInstallStore } from "../stores/diffusers-install";
import { useMediaSetupStore } from "../stores/media-setup";
import { usePpOcrInstallStore } from "../stores/ppocr-install";
import { usePpOcrDownloadStore } from "../stores/ppocr-download";
import { useJevInstallStore } from "../stores/jev-install";
import { useTessInstallStore } from "../stores/tess-install";
import { useVllmInstallStore, useSglangInstallStore } from "../stores/engine-install";
import { useSkillsStore } from "../stores/skills";
import { useBackupStore } from "../stores/backup";
import { useKbStore } from "../stores/kb";
import { useVipStore } from "../stores/vip";
import { useRouter } from "../stores/router";
import { t } from "../stores/ui-lang";
import { useAppStore, type AppId } from "../stores/app";
import { useAccountStore } from "../stores/account";
import { useConsoleStore } from "../stores/console";

const knownCompletedIds = new Set<string>();

/**
 * skillsChanged 去抖：中央库 fs.watch 在一次安装里会触发多次（暂存拷贝 /
 * rename / 元数据写出），每条推送都让前端连刷 5 组技能查询，查询又落在
 * 主进程的同步目录扫描上。合并成 800ms 窗口内的最后一次刷新。
 */
let skillsChangedTimer: ReturnType<typeof setTimeout> | null = null;

/**
 * 流式 token 帧合并：RPC 的 chatChunk 先进缓冲区，每帧（rAF）合并写入 store 一次。
 * 50 token/秒 → 原来 50 次 store 更新+重渲染，现在 ≈ 60 次/秒（每帧一次）。
 * chatDone 收尾前强制 flush，保证最后一个 token 不丢。
 */
/** 已因输出重复自动停止的消息（避免重复调 stop）。chatDone 时清除。 */
const stoppedForRepetition = new Set<number>();

const chatStreamBatcher = new StreamBatcher((entries) => {
  const store = useChatStore.getState();
  for (const e of entries) {
    store.appendBatch(e.conversationId, e.messageId, e.content, e.reasoning);
  }
  // 检测模型输出重复（repetition degenerate）：偶尔模型陷入循环，
  // 产生"技能技能技能…"这类无限重复。检测到后自动停止，避免刷屏。
  for (const e of entries) {
    if (!e.content || stoppedForRepetition.has(e.messageId)) continue;
    const msg = useChatStore.getState().activeMessages.find((m) => m.id === e.messageId);
    if (msg && detectRepetition(msg.content)) {
      stoppedForRepetition.add(e.messageId);
      rpcClient.stopAgentRun({ conversationId: e.conversationId }).catch(() => {});
    }
  }
});

/** navigate 可直达的工具页（index 路由内的 activeApp）。 */
const NAV_APP_PATHS = new Set<string>([
  "agent",
  "voicecall",
  "voice",
  "image",
  "video",
  "ocr",
  "translate",
  "prompt",
  "skills",
  "kb",
  "memory",
  "benchmark",
  "markdown",
]);

const rpc = Electroview.defineRPC<AppRPC>({
  // 大模型下载（MLX 本地生图可达 30+ GB）耗时可能远超普通请求，放宽上限到 60 分钟。
  maxRequestTime: 3_600_000,
  handlers: {
    requests: {},
    messages: {
      updateStatus: (updateState) => {
        useUpdateStore.getState().setUpdateState(updateState);
      },
      mountsChanged: ({ mounts }) => {
        queryClient.setQueryData(["mounts"], { mounts });
      },
      documentChanged: ({ id }) => {
        queryClient.invalidateQueries({ queryKey: ["document", id] });
        queryClient.invalidateQueries({ queryKey: ["documents"] });
      },
      // Agentic Mail：后台收到新邮件，刷新收件箱列表与未读数。
      mailReceived: (_event) => {
        queryClient.invalidateQueries({ queryKey: ["mail-messages"] });
        queryClient.invalidateQueries({ queryKey: ["mail-unread"] });
      },
      accountSwitching: ({ displayName }) => {
        useAccountStore.getState().setSwitching(true, displayName ?? "");
      },
      accountChanged: (_event) => {
        queryClient.clear();
        setTimeout(() => window.location.reload(), 200);
      },
      consoleStatus: (update) => {
        useConsoleStore.getState().onStatusPush(update);
      },
      serverLog: ({ text }) => {
        useServerStore.getState().appendLog(text);
      },
      serverStatusChanged: ({ status }) => {
        useServerStore.getState().setStatus(status);
      },
      mediaStatusChanged: ({ status }) => {
        useServerStore.getState().setMediaStatus(status);
      },
      servedModelsChanged: (snapshot) => {
        useServedStore.getState().setSnapshot(snapshot);
        // 对话模型选择器只列已启动实例：启停 / 就绪后要立刻反映到下拉框。
        queryClient.invalidateQueries({ queryKey: ["chat-models"] });
      },
      servedModelLog: ({ id, text }) => {
        useServedStore.getState().appendLog(id, text);
      },
      translationBatchProgress: ({ batchId, done, total, accumulated }) => {
        useTranslateStore.getState().setBatchProgress({ batchId, done, total, accumulated });
      },
      chatChunk: ({ conversationId, messageId, delta, kind }) => {
        chatStreamBatcher.push(conversationId, messageId, delta, kind ?? "content");
      },
      chatDone: ({ conversationId, messageId, content, reasoning, error, citations, outcome }) => {
        // 收尾前强制提交缓冲区里的 token：最后一个增量不能丢、不能延迟到下一帧。
        chatStreamBatcher.flush();
        stoppedForRepetition.delete(messageId);
        // 不是当前打开的会话：标个未读点，用户切回去时清掉。
        if (useChatStore.getState().activeConversationId !== conversationId) {
          useAgentStore.getState().markUnread(conversationId);
        }
        useChatStore
          .getState()
          .finalizeMessage(
            conversationId,
            messageId,
            content || (error ? `⚠️ ${error}` : ""),
            reasoning,
            citations,
            outcome,
          );
        // Agent 的文本流也走这个通道：收尾时一并解除运行态（只解除本条会话的，
        // 别的会话在这期间跑起来/跑完，不该动当前这一屏的状态）。
        // chatDone 是回合收尾的权威终态：早退回合后端从未登记 running=true，
        // 走 setRunningFor 会被"未确认 + 3 秒宽限"吞掉，界面卡在运行中且停止无效。
        useAgentStore.getState().finishRunFor(conversationId);
        // 运行出错：错误信息钉在输入区上方直到用户处理（点 × / 重发 / 切会话），
        // 不能像通知那样几秒淡掉 —— 限流原因、连接失败这些线索用户需要慢慢看。
        if (useAgentStore.getState().conversationId === conversationId) {
          const runError = error || (outcome?.kind === "error" ? outcome.detail : null);
          if (runError) useAgentStore.getState().setRunError(runError);
        }
        queryClient.invalidateQueries({ queryKey: ["conversations"] });
        queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] });
        queryClient.invalidateQueries({ queryKey: ["agent-sessions"] });
        // 开工快照在回合开始时才建：sendAgentMessage 改为 fire-and-forget（启动即
        // 返回）后，composer 的 onSuccess 在快照存在之前就跑了，那里只刷一次取不到。
        // 回合收尾才是取快照的正确时机 —— 「撤销本轮」由此出现在这条消息上。
        queryClient.invalidateQueries({ queryKey: ["agent-snapshots", conversationId] });
        // 一轮跑完 = 工作区多半又变了：审查 / 文件页签重新取一次。
        queryClient.invalidateQueries({ queryKey: ["agent-workspace-changes"] });
        queryClient.invalidateQueries({ queryKey: ["agent-workspace-files"] });
      },
      chatStats: (stats) => {
        useChatStore.getState().setMessageStats(stats.conversationId, stats.messageId, stats);
      },
      // 助手行一建好就插进消息流：首 token 之前的等待（模型加载 / 预填充 / 检索）
      // 由此立刻有"生成中 · N 秒"可看，而不是干等一个不动的屏幕。
      chatMessageStarted: ({ conversationId, messageId }) => {
        useChatStore.getState().beginAssistantMessage(conversationId, messageId);
      },
      // 归因校验完成（比 chatDone 晚到）：给对应消息行补「有据 N/M」徽章。
      chatVerified: ({ conversationId, messageId, verification }) => {
        useChatStore.getState().setMessageVerification(conversationId, messageId, verification);
      },
      // chat 模式升级建议：规则命中时后端推一条，输入框上方显示可点击建议条。
      chatUpgradeHint: ({ conversationId, hint }) => {
        useAgentStore.getState().setUpgradeHint({ conversationId, hint });
      },
      // Agent 运行轨迹：工具调用 / 状态 / 错误
      agentEvent: (event) => {
        // 产出物有专门的 agentArtifact 推送（主进程登记时就发），这里不再顺带失效查询：
        // 每个工具结果都触发一次重取，跑几轮就会白白重读整个产出物列表。
        useAgentStore.getState().appendEvent(event);
      },
      // 运行态（开跑 / 收尾）：刷新窗口、切走再切回、自动化起的运行都靠它点亮"还在干活"。
      agentRunState: ({ conversationId, running }) => {
        const store = useAgentStore.getState();
        // running=true 可能是抢在后端登记前的轮询残留 false 之后到达，仍走带宽限的
        // setRunningFor；running=false 是后端运行集合翻转的权威终态，直接清。
        if (running) store.setRunningFor(conversationId, true);
        else {
          store.finishRunFor(conversationId);
          // 权威终态：即便主进程在收尾写库时失败、chatDone 没送到，也不能让
          // 消息气泡永远停在"处理中 · N 秒"。这里只清 streaming，不动内容，
          // 随后到达的 chatDone 仍然负责落正文和错误文案。
          if (useChatStore.getState().activeConversationId === conversationId) {
            useChatStore.getState().setStreaming(false);
          }
        }
      },
      // 工具授权：弹窗阻塞工具执行，用户选「允许一次 / 本会话总是 / 始终允许 / 拒绝」
      agentPermissionRequest: (request) => {
        useAgentStore.getState().upsertPermission(request);
      },
      agentPermissionSettled: ({ id }) => {
        useAgentStore.getState().settlePermission(id);
      },
      // ask_user 提问与作答
      agentQuestion: (question) => {
        useAgentStore.getState().upsertQuestion(question);
      },
      agentQuestionSettled: ({ id }) => {
        useAgentStore.getState().settleQuestion(id);
      },
      // 待办清单：agent 每次 todo_write 全量覆盖
      agentTodos: ({ conversationId, todos }) => {
        if (useAgentStore.getState().conversationId !== conversationId) return;
        // 单一事实源是查询缓存：store 只从 agent-screen 的水合 effect 跟上。
        // 直接写 store 的话，缓存里的挂载期旧快照会经那个 effect 回灌（兄弟 query
        // 的 data 一变就重跑），把刚推来的新状态盖回旧状态。
        queryClient.setQueryData(["agent-todos", conversationId], { todos });
      },
      // 目标（Goal 模式）：立项 / 完成 / 暂停 / 撞预算都会推过来。
      agentGoalChanged: ({ conversationId, goal }) => {
        if (useAgentStore.getState().conversationId !== conversationId) return;
        useAgentStore.getState().setGoal(goal);
      },
      // 方案（Plan 模式）：写入 / 批准 / 清空。
      agentPlanChanged: ({ conversationId, plan }) => {
        if (useAgentStore.getState().conversationId !== conversationId) return;
        // 正文不进 store：面板只需要"有没有、多少字、批没批"，正文由产出物面板按需读文件。
        useAgentStore
          .getState()
          .setPlan(plan ? { approvedAt: plan.approvedAt, chars: plan.content.length } : null);
      },
      // SDD 派生任务状态变化：任务面板查询失效，下次渲染自动重取。
      agentPlanTasksChanged: ({ planConversationId }) => {
        queryClient.invalidateQueries({ queryKey: ["agent-plan-tasks", planConversationId] });
      },
      // 新产出物：直接插到面板顶部并展开
      agentArtifact: ({ artifact }) => {
        const store = useAgentStore.getState();
        store.appendArtifact(artifact);
        // 产物只进右侧面板（会话区不再画产物卡）。当前正在看这个会话时顺手把
        // 右侧面板切到产出物页签 —— 用户不必知道"要去哪里找"；别的会话（后台
        // 自动化等）的产物只安静地进列表，不打断眼前的工作。
        if (store.conversationId === artifact.conversationId) {
          store.openPanelTab({ kind: "artifacts" });
        }
        // agent 刚写出文件：审查页签（改动清单）与文件树要跟着更新。
        queryClient.invalidateQueries({ queryKey: ["agent-workspace-changes"] });
        queryClient.invalidateQueries({ queryKey: ["agent-workspace-files"] });
      },
      // 面板浏览器：页签 / 激活页签 / 端口状态由主进程权威推送
      browserPanelChanged: (payload) => {
        useBrowserPanelStore.getState().setSnapshot(payload);
      },
      // Agent 在右侧面板建了标签：把「浏览器」页签显现并聚焦（页签列表由主进程推送）
      browserPanelReveal: () => {
        useAgentStore.getState().openPanelTab({ kind: "browser" });
      },
      // 导航被拒 / 敏感页 / 原生视图创建失败的可见提示
      browserPanelNotice: (notice) => {
        useBrowserPanelStore.getState().setNotice(notice);
      },
      // Agent 正在操作某个面板页签（面板上显示指示）
      browserPanelAgentActivity: ({ tabId, busy }) => {
        useBrowserPanelStore.getState().setAgentBusy(tabId, busy);
      },
      // 侧边面板的终端：输出增量 / shell 退出
      terminalData: ({ id, data }) => {
        useTerminalStore.getState().appendOutput(id, data);
      },
      terminalExit: ({ id, exitCode }) => {
        useTerminalStore.getState().markExited(id, exitCode);
      },
      automationsChanged: () => {
        queryClient.invalidateQueries({ queryKey: ["automations"] });
        queryClient.invalidateQueries({ queryKey: ["automation-runs"] });
      },
      // 通知中心：后台发生的事（跑完 / 需要授权 / 自动化 / 出错）推过来 → 铃铛未读数与
      // 列表立刻刷新。主进程一直在发这条，但此前 webview 没有 handler，只能靠 15 秒轮询。
      notificationAdded: () => {
        queryClient.invalidateQueries({ queryKey: ["notifications"] });
      },
      // 闲时自进化：每轮跑完 / 状态变更推一次，设置页的自进化面板据此刷新，
      // 避免"后台在偷偷改我技能库"的黑盒观感。
      agentEvolutionChanged: () => {
        queryClient.invalidateQueries({ queryKey: ["agent-evolution"] });
      },
      // Agent 生图前需要用户介入：弹出配置 / 选模型弹窗，确认后回传主进程
      mediaSetup: (payload) => {
        useMediaSetupStore.getState().setRequest(payload);
      },
      // 实时语音通话：增量字幕 / 定稿 / 阶段 / TTS 音频与打断
      voicecallPartial: ({ conversationId, text }) => {
        const vc = useVoiceCallStore.getState();
        if (vc.callConversationId !== conversationId) return;
        vc.setLiveText(text);
      },
      voicecallUtterance: ({ conversationId, messageId, text }) => {
        useVoiceCallStore.getState().commitUtterance(conversationId, messageId, text);
      },
      voicecallState: ({ conversationId, phase }) => {
        const vc = useVoiceCallStore.getState();
        if (vc.callConversationId !== conversationId) return;
        vc.setPhase(phase);
      },
      voicecallAudio: ({ conversationId, wavBase64, format }) => {
        useVoiceCallStore.getState().enqueueAudio({ conversationId, base64: wavBase64, format });
      },
      voicecallAudioStop: ({ conversationId }) => {
        const vc = useVoiceCallStore.getState();
        if (vc.callConversationId !== conversationId) return;
        vc.clearAudio();
      },
      voicecallError: ({ conversationId, message }) => {
        const vc = useVoiceCallStore.getState();
        if (vc.callConversationId !== conversationId) return;
        vc.setError(message);
        vc.setPhase("error");
      },
      // AI 实时同声传译事件
      simulState: ({ phase }) => {
        useSimulStore.getState().setPhase(phase);
      },
      simulPartial: ({ participantId, text }) => {
        const s = useSimulStore.getState();
        s.setPartial(participantId, text);
        s.setSilenceHint(null);
      },
      simulUtterance: ({ participantId, messageId, text, lang }) => {
        const s = useSimulStore.getState();
        s.clearPartial(participantId);
        s.setSilenceHint(null);
        s.addEntry({
          id: `u-${messageId}`,
          participantId,
          kind: "utterance",
          text,
          lang,
          ts: Date.now(),
        });
      },
      simulTranslated: ({ participantId, text }) => {
        useSimulStore.getState().clearTranslationPartial(participantId);
        useSimulStore.getState().addEntry({
          id: `t-${participantId}-${Date.now()}`,
          participantId,
          kind: "translated",
          text,
          ts: Date.now(),
        });
      },
      simulTranslationPartial: ({ participantId, delta }) => {
        useSimulStore.getState().appendTranslationPartial(participantId, delta);
      },
      simulTranslationReplace: ({ participantId, text }) => {
        useSimulStore.getState().setTranslationPartial(participantId, text);
      },
      simulAiPartial: ({ text }) => {
        useSimulStore.getState().appendAiPartial(text);
      },
      simulAiDone: ({ messageId, text }) => {
        useSimulStore.getState().commitAiDone(messageId, text);
      },
      simulRagEvidence: ({ citations }) => {
        useSimulStore.getState().setCitations(citations);
      },
      simulAiTranslated: ({ participantId, text }) => {
        useSimulStore.getState().addEntry({
          id: `at-${participantId}-${Date.now()}`,
          participantId,
          kind: "aiTranslated",
          text,
          ts: Date.now(),
        });
      },
      simulAudio: ({ participantId, wavBase64 }) => {
        useSimulStore.getState().enqueueAudio({ participantId, base64: wavBase64 });
      },
      simulAudioStop: () => {
        useSimulStore.getState().clearAudio();
      },
      simulModelReloading: ({ message }) => {
        useSimulStore.getState().setModelReloading(message);
      },
      simulModelReady: () => {
        useSimulStore.getState().clearModelReloading();
      },
      simulSilence: ({ participantId, rms, threshold }) => {
        useSimulStore.getState().setSilenceHint({ participantId, rms, threshold, ts: Date.now() });
      },
      simulError: ({ message }) => {
        useSimulStore.getState().setError(message);
        useSimulStore.getState().setPhase("error");
      },
      simulPipelineDebug: ({ stage, event, data, ts }) => {
        useSimulStore.getState().addPipelineDebug({ stage, event, data, ts });
      },
      modelDownloadProgress: ({ repo, fileName, progress }) => {
        // 只更新进度显示。"已下载模型"列表在 downloadsChanged 的完成分支里刷新
        // ——下载过程中每次进度都 invalidate 会让 30GB 下载全程反复全量扫盘。
        useModelDownloadStore.getState().setProgress(repo, fileName, progress);
      },
      engineDownloadProgress: (downloads) => {
        // 主进程推的是整体快照（含节流与单调处理），这里直接覆盖。
        useEngineDownloadStore.getState().setDownloads(downloads);
      },
      solidcraftDownloadChanged: ({ state }) => {
        // CAD 页 Solidcraft 安装包下载：主进程整体快照，直接覆盖。
        useSolidcraftDownloadStore.getState().setState(state);
      },
      craftAnythingDownloadChanged: ({ state }) => {
        // 设置 → MCP 页 Craft Anything CLI 下载：主进程整体快照，直接覆盖。
        useCraftAnythingDownloadStore.getState().setState(state);
      },
      reasonNetworkDownloadChanged: ({ state }) => {
        // 设置 → MCP 页 Reason Network CLI 下载：主进程整体快照，直接覆盖。
        useReasonNetworkDownloadStore.getState().setState(state);
      },
      downloadsChanged: ({ tasks }) => {
        const store = useModelDownloadStore.getState();
        store.setTasks(tasks);
        for (const task of tasks) {
          if (task.status === "completed" && !knownCompletedIds.has(task.id)) {
            knownCompletedIds.add(task.id);
            queryClient.invalidateQueries({ queryKey: ["installed-models"] });
            queryClient.invalidateQueries({ queryKey: ["tts-local-models"] });
          }
        }
        const activeIds = new Set(tasks.map((t) => t.id));
        for (const id of knownCompletedIds) {
          if (!activeIds.has(id)) knownCompletedIds.delete(id);
        }
      },
      gatewayStatusChanged: ({ status }) => {
        useGatewayStore.getState().setStatus(status);
        // 网关启停会改变 MCP 端点可用性，知识库接入页据此刷新。
        queryClient.invalidateQueries({ queryKey: ["gateway-status"] });
      },
      mlxInstallLog: ({ text }) => {
        useMlxInstallStore.getState().appendLog(text);
        // 安装完成（成功或失败）后刷新引擎状态；失败的日志形如「mflux 安装失败」。
        if (text.includes("安装成功") || text.includes("安装失败")) {
          queryClient.invalidateQueries({ queryKey: ["mlx-gen-status"] });
        }
      },
      mlxModelDownloadProgress: (p) => {
        useMlxModelDownloadStore.getState().setProgress(p);
        // 下载结束（成功/失败）后刷新「已下载模型」列表和「继续下载」状态，
        // UI 的下载按钮/徽章随之更新。
        if (p.stage !== "downloading") {
          queryClient.invalidateQueries({ queryKey: ["mlx-downloaded-models"] });
          queryClient.invalidateQueries({ queryKey: ["mlx-download-states"] });
        }
      },
      mlxGenPhase: (p) => {
        useMlxModelRunStore.getState().setPhase(p);
        // 阶段进入终态（已加载 / 空闲 / 出错）时刷新「已启动模型」查询。
        if (p.phase === "loaded" || p.phase === "idle" || p.phase === "error") {
          queryClient.invalidateQueries({ queryKey: ["mlx-active-model"] });
        }
      },
      diffusersInstallLog: ({ text }) => {
        useDiffusersInstallStore.getState().appendLog(text);
        if (text.includes("安装成功") || text.includes("安装失败")) {
          queryClient.invalidateQueries({ queryKey: ["diffusers-gen-status"] });
        }
      },
      diffusersModelDownloadProgress: (p) => {
        useDiffusersInstallStore.getState().setProgress(p);
        if (p.stage !== "downloading") {
          queryClient.invalidateQueries({ queryKey: ["diffusers-downloaded-models"] });
        }
      },
      diffusersGenPhase: (p) => {
        useDiffusersInstallStore.getState().setPhase(p);
        if (p.phase === "loaded" || p.phase === "idle" || p.phase === "error") {
          queryClient.invalidateQueries({ queryKey: ["diffusers-active-model"] });
        }
      },
      ppOcrInstallLog: ({ text }) => {
        usePpOcrInstallStore.getState().appendLog(text);
        // 安装完成（成功或失败）后刷新引擎状态。
        if (text.includes("安装成功") || text.includes("安装失败")) {
          queryClient.invalidateQueries({ queryKey: ["ppocr-status"] });
        }
      },
      tesseractInstallLog: ({ text }) => {
        useTessInstallStore.getState().appendLog(text);
        // 安装完成（成功或失败）后刷新引擎状态。
        if (text.includes("安装成功") || text.includes("安装失败")) {
          queryClient.invalidateQueries({ queryKey: ["ocr-status"] });
        }
      },
      vllmInstallLog: ({ text }) => {
        useVllmInstallStore.getState().appendLog(text);
        if (text.includes("安装成功") || text.includes("安装失败")) {
          queryClient.invalidateQueries({ queryKey: ["vllm-install-status"] });
          queryClient.invalidateQueries({ queryKey: ["setup-env"] });
        }
      },
      sglangInstallLog: ({ text }) => {
        useSglangInstallStore.getState().appendLog(text);
        if (text.includes("安装成功") || text.includes("安装失败")) {
          queryClient.invalidateQueries({ queryKey: ["sglang-install-status"] });
          queryClient.invalidateQueries({ queryKey: ["setup-env"] });
        }
      },
      ppOcrPhase: ({ phase }) => {
        // 阶段进入终态（就绪 / 空闲 / 出错）时刷新引擎状态查询。
        if (phase === "ready" || phase === "idle" || phase === "error") {
          queryClient.invalidateQueries({ queryKey: ["ppocr-status"] });
        }
      },
      jevPhase: ({ phase, message }) => {
        // 进度实时可见：非终态全量写入 store（区块内常驻进度行），
        // error 终态把失败原因存下来（否则 mutation resolve 掩盖错误）。
        const store = useJevInstallStore.getState();
        if (phase === "error") store.setError(message);
        else if (phase === "ready" || phase === "idle") store.clear();
        else store.setPhase(phase, message);
        // JEV 引擎阶段进入终态（就绪 / 空闲 / 出错）时刷新状态查询。
        if (phase === "ready" || phase === "idle" || phase === "error") {
          queryClient.invalidateQueries({ queryKey: ["jev-status"] });
        }
      },
      ppOcrModelProgress: ({ model, progress }) => {
        usePpOcrDownloadStore.getState().setProgress(model, progress);
        // 下载结束（100% 或取消）后刷新模型状态，进度条随之消失、徽章更新。
        if (progress.percent === 100 || progress.percent === null) {
          queryClient.invalidateQueries({ queryKey: ["ppocr-status"] });
        }
      },
      skillsInstallProgress: (p) => {
        useSkillsStore.getState().setProgress(p);
        // 安装进入终态后刷新技能列表 / 市场已装标记。
        if (p.phase === "done" || p.phase === "error" || p.phase === "canceled") {
          queryClient.invalidateQueries({ queryKey: ["skills"] });
          queryClient.invalidateQueries({ queryKey: ["skills-presets"] });
        }
      },
      skillsChanged: () => {
        // 中央库被外部修改（编辑 / git pull / 同步完成）→ 刷新 Skills 相关查询。
        // 去抖合并：一次安装触发的多轮 watcher 事件只刷最后一轮。
        if (skillsChangedTimer) clearTimeout(skillsChangedTimer);
        skillsChangedTimer = setTimeout(() => {
          skillsChangedTimer = null;
          queryClient.invalidateQueries({ queryKey: ["skills"] });
          queryClient.invalidateQueries({ queryKey: ["skills-central"] });
          queryClient.invalidateQueries({ queryKey: ["skills-tools"] });
          queryClient.invalidateQueries({ queryKey: ["skills-presets"] });
          queryClient.invalidateQueries({ queryKey: ["skills-projects"] });
        }, 800);
      },
      knowledgeChanged: ({ kbId }) => {
        // 知识库摄取进度 / 删除 / 向量补齐 → 刷新库列表与文档列表（分块弹窗随文档列表一并失效）。
        queryClient.invalidateQueries({ queryKey: ["kb-list"] });
        if (kbId != null) queryClient.invalidateQueries({ queryKey: ["kb-docs", kbId] });
        queryClient.invalidateQueries({ queryKey: ["kb-chunks"] });
      },
      /**
       * 灵动岛拖入 → 主窗落点。
       * 岛上没有真实路径，所以这里只负责「把人带到导入流程」：切到知识库、
       * 切到文档页、亮起提示条。绝不把文件名当成已导入的记录。
       */
      openKbImport: ({ count, names }) => {
        useAppStore.getState().setActiveApp("kb");
        useRouter.getState().setRoute({ path: "index" });
        useKbStore.getState().setTab("docs");
        useKbStore.getState().setPendingImport({ count, names });
      },
      navigate: ({ path, conversationId }) => {
        // 灵动岛深链：带会话 id 时直接落到 Agent 的那次会话（工具授权 / 通知点击）。
        if (conversationId != null) {
          useAppStore.getState().setActiveApp("agent");
          useChatStore.getState().setActiveConversation(conversationId);
          useRouter.getState().setRoute({ path: "index" });
          return;
        }
        // 前端导航没有 URL 路由，全靠 router store；CLI 跳转只用到无参数路径。
        // 模型库已并入设置页，旧的 "models" 路由映射到设置-模型库标签。
        if (path === "models") {
          useRouter.getState().setRoute({ path: "settings", tab: "store" });
        } else if (path === "gateway") {
          // 网关、推理服务都不是一级 App，落在设置页对应标签（岛上的失败条目
          // 跳转靠这两个路径精确定位，别再走 NAV_APP_PATHS）。
          useRouter.getState().setRoute({ path: "settings", tab: "gateway" });
        } else if (path === "server") {
          useRouter.getState().setRoute({ path: "settings", tab: "model" });
        } else if (path === "settings" || path === "chat" || path === "index") {
          useRouter.getState().setRoute({ path });
        } else if (path === "automations") {
          // 自动化不再是左侧一级菜单：跳进 Agent 并打开它的自动化子视图。
          useAppStore.getState().setActiveApp("agent");
          useAgentStore.getState().setSubView("automations");
          useRouter.getState().setRoute({ path: "index" });
        } else if (NAV_APP_PATHS.has(path)) {
          useAppStore.getState().setActiveApp(path as AppId);
          useRouter.getState().setRoute({ path: "index" });
        }
      },
      backupProgress: (progress) => {
        useBackupStore.getState().setProgress(progress);
      },
      backupFinished: (event) => {
        useBackupStore.getState().setFinished(event);
        queryClient.invalidateQueries({ queryKey: ["backups"] });
        queryClient.invalidateQueries({ queryKey: ["backup-estimate"] });
        if (!event.ok) return;
        // 恢复会整表替换数据：所有列表类查询都可能过期，直接全量失效。
        if (event.kind === "restore") {
          queryClient.invalidateQueries();
          useBackupStore.getState().setNotice(t("backup.restoredNotice"));
        }
      },
      backupChanged: () => {
        queryClient.invalidateQueries({ queryKey: ["backups"] });
      },
      // 激活状态变化：直接写 store（不走 React 渲染周期），顶栏入口与
      // 开发者功能门控随即刷新；审批通过后无需用户手动重查。
      activationChanged: ({ activated, status, message }) => {
        useVipStore.getState().applyActivationPush({ activated, status, message });
      },
    },
  },
});

const electrobun = new Electroview({ rpc });

export const rpcClient = electrobun.rpc!.request;
