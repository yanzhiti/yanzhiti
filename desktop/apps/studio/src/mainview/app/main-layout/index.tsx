import { useEffect, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { DocumentView } from "./document-view";

import { WorkspaceRail } from "./workspace-rail";
import { WorkspaceNav } from "./workspace-nav";
import { Sidebar, SidebarInset, SidebarProvider } from "@ui/sidebar";
import { SidebarResizer } from "@components/sidebar-resizer";
import { rpcClient } from "@lib/rpc";
import { useRouter } from "@stores/router";
import { useAppStore } from "@stores/app";
import { useVipStore } from "@stores/vip";
import { useUILang, useT } from "@stores/ui-lang";
import { resolveUILang } from "@/shared/i18n";
import { WORKSPACES, useActiveWorkspace } from "@/mainview/lib/nav-workspace";
import { AgentWindow } from "../agent-screen";
import { SettingsScreen } from "./settings";
import { VoiceCallWindow } from "../voice-call-screen";
import { VoiceScreen } from "../voice-screen";
import { ImageScreen } from "../image-screen";
import { VideoScreen } from "../video-screen";
import { OcrScreen } from "../ocr";
import { TranslateScreen } from "../translate-screen";
import { SimulInterpretScreen } from "../simul-interpret-screen";
import { PromptScreen } from "../prompt-screen";
import { SkillsScreen } from "../skills";
import { SkillsSidebar } from "../skills/sidebar";
import { MemoryScreen, MemorySidebar } from "../memory-screen";
import { MailScreen } from "../mail-screen";
import { KbScreen } from "../kb";
import { KbSidebar } from "../kb/sidebar";
import {
  shouldShowKbSidebar,
  shouldShowMemorySidebar,
  shouldShowSkillsSidebar,
  shouldShowPromptSidebar,
} from "./sidebar-visibility";
import { PromptSidebar } from "./app-sidebar";
import { BenchmarkScreen } from "../benchmark-screen";
import { EvolutionScreen } from "../evolution-screen";
import { RsiScreen } from "../rsi-screen";
import { CommandScreen } from "../command-screen";
import { WorkflowScreen } from "../workflow-screen";
import { CadScreen } from "../cad-screen";
import { HitlScreen } from "../hitl-screen";
import { UsageScreen } from "../usage-screen";
import { JudgmentScreen } from "../judgment-screen";
import { ConsoleScreen } from "../console-screen";
import { MarkdownScreen } from "../markdown-screen";
import { ModelDetailScreen } from "../model-detail";
import { DownloadsButton } from "@components/download-panel";
import { WindowControls } from "@components/window-controls";
import { ActivationButton } from "@components/activation-button";
import { NotificationBell } from "../agent/notification-bell";
import { useViewStateReport } from "../../hooks/use-view-state-report";
import { MediaSetupDialog } from "@components/media-setup-dialog";
import { StatusPill } from "@components/status-pill";
import { ErrorBoundary } from "@components/error-boundary";
import { UpdateBanner } from "@components/update-banner";
import { useAuthStore } from "@stores/auth";
import { useAccountStore } from "@stores/account";
import { AccountSwitchOverlay } from "@components/auth/account-switch-overlay";
import { AccountManageDialog } from "@components/auth/account-manage-dialog";
import { applyThemeSettings, applyUIScale } from "./prefs-tabs";
import { APP_DISPLAY_NAME } from "@/shared/brand";

const renderActiveApp = (activeApp: string): ReactNode => {
  switch (activeApp) {
    case "voicecall":
      return <VoiceCallWindow />;
    case "ocr":
      return <OcrScreen />;
    case "voice":
      return <VoiceScreen />;
    case "image":
      return <ImageScreen />;
    case "video":
      return <VideoScreen />;
    case "translate":
      return <TranslateScreen />;
    case "simul":
      return <SimulInterpretScreen />;
    case "prompt":
      return <PromptScreen />;
    case "skills":
      return <SkillsScreen />;
    case "memory":
      return <MemoryScreen />;
    case "mail":
      return <MailScreen />;
    case "kb":
      return <KbScreen />;
    case "benchmark":
      return <BenchmarkScreen />;
    case "evolution":
      return <EvolutionScreen />;
    case "rsi":
      return <RsiScreen />;
    case "command":
      return <CommandScreen />;
    case "workflow":
      return <WorkflowScreen />;
    case "cad":
      return <CadScreen />;
    case "hitl":
      return <HitlScreen />;
    case "usage":
      return <UsageScreen />;
    case "judgment":
      return <JudgmentScreen />;
    case "console":
      return <ConsoleScreen />;
    case "markdown":
      return <MarkdownScreen />;
    default:
      // 聊天已并入 Agent：agent / chat 以及未知值统一渲染 AgentWindow。
      return <AgentWindow />;
  }
};

const Outlet = () => {
  const route = useRouter((s) => s.route);
  const activeApp = useAppStore((s) => s.activeApp);

  let content: ReactNode;
  if (route.path === "settings") {
    content = <SettingsScreen />;
  } else if (route.path === "model-detail") {
    content = <ModelDetailScreen />;
  } else if (route.path === "document") {
    content = <DocumentView id={route.id} />;
  } else {
    content = renderActiveApp(activeApp);
  }

  // key by route so navigating to a different screen remounts the boundary
  const detailId = "id" in route ? route.id : "";
  return <ErrorBoundary key={`${route.path}:${detailId}`}>{content}</ErrorBoundary>;
};

/**
 * 上下文标题栏：显示当前工作区 + 应用名，取代旧版只放品牌名的稀疏头部。
 * 让用户始终知道「我在哪、我在用什么」——这是消除 LOW 感的层级线索。
 */
function ContextHeader() {
  const t = useT();
  const activeWsId = useActiveWorkspace();
  const activeApp = useAppStore((s) => s.activeApp);
  const route = useRouter((s) => s.route);

  const ws = WORKSPACES.find((w) => w.id === activeWsId);
  // 设置是 rail 的一级全页入口，不属于任何工作区：面包屑只显示「应用 / 设置」，
  // 否则会出现「系统 / 设置」，让人以为设置仍在系统分组里。
  const wsLabel = route.path === "settings" || !ws ? "" : t(ws.labelKey);
  const appLabel = route.path === "settings" ? t("nav.settings") : t(`apps.${activeApp}`);

  return (
    <header className="electrobun-webkit-app-region-drag flex shrink-0 items-center gap-2 px-4 pt-4 pb-2">
      {/* 面包屑：工作区 › 应用 */}
      <div className="flex min-w-0 items-center gap-1.5 whitespace-nowrap">
        <span className="truncate text-sm font-semibold tracking-tight text-foreground">
          {APP_DISPLAY_NAME}
        </span>
        {wsLabel && (
          <>
            <span className="shrink-0 text-muted-foreground/40">/</span>
            <span className="shrink-0 text-xs font-medium text-muted-foreground">{wsLabel}</span>
          </>
        )}
        {/* 应用名与工作区名相同（如默认的智能体工作区 + 智能体应用）时不重复显示。 */}
        {appLabel && route.path !== "index" && appLabel !== wsLabel && (
          <>
            <span className="shrink-0 text-muted-foreground/40">/</span>
            <span className="shrink-0 text-xs text-muted-foreground/80">{appLabel}</span>
          </>
        )}
      </div>
      {/* 右侧留出窗口控制三键的固定宽度（3×46px），避免小字体档位下被盖住。 */}
      <div className="mr-[142px] ml-auto flex shrink-0 items-center gap-2">
        <ActivationButton />
        <StatusPill />
        {/* 窄窗口下顶栏放不下全部入口：次要按钮隐藏，避免叠到窗口控制键上 */}
        <div className="max-md:hidden">
          <NotificationBell />
        </div>
        <div className="max-md:hidden">
          <DownloadsButton />
        </div>
      </div>
    </header>
  );
}

export function MainLayout() {
  const setLang = useUILang((s) => s.setLang);
  const activeApp = useAppStore((s) => s.activeApp);
  const route = useRouter((s) => s.route);

  // 回报「用户在看什么」：主进程据此决定后台跑完的回合要不要发通知。
  useViewStateReport();

  // 启动即校验授权：VIP 名单 + 网络激活，共同决定创作工作区与开发者功能是否显示。
  useEffect(() => {
    void useVipStore.getState().refresh();
    void useVipStore.getState().refreshActivation();
    // Casdoor 登录态：登录门（未登录且未跳过时的全屏遮罩）与侧栏账号入口都读它。
    void useAuthStore.getState().refresh();
    // 账号中心：顶栏账号入口读当前账号 + 账号列表。
    void useAccountStore.getState().refreshCurrentAccount();
    void useAccountStore.getState().refreshAccountList();
  }, []);

  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });

  // 界面语言
  useEffect(() => {
    setLang(resolveUILang(data?.settings?.UI_LANG));
  }, [data, setLang]);

  // 主题（明暗 + 三轴），设置加载后一次应用到 <html>；system 模式跟随系统实时切换
  const theme = data?.settings?.UI_THEME;
  const themePack = data?.settings?.UI_THEME_PACK;
  const themeSurface = data?.settings?.UI_THEME_SURFACE;
  const themeStyle = data?.settings?.UI_THEME_STYLE;
  useEffect(() => {
    const apply = () =>
      applyThemeSettings({
        mode: theme,
        pack: themePack,
        surface: themeSurface,
        style: themeStyle,
      });
    apply();
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [theme, themePack, themeSurface, themeStyle]);

  // 界面缩放
  const uiScale = data?.settings?.UI_SCALE;
  useEffect(() => {
    applyUIScale(uiScale ?? "1.25");
  }, [uiScale]);

  return (
    <SidebarProvider className="h-full h-svh! min-h-0! overflow-x-auto">
      <WindowControls />
      {/* 一级导航：4 个工作区 */}
      <WorkspaceRail />
      {/* 二级导航：当前工作区内的应用（agent 工作区无二级导航） */}
      <WorkspaceNav />
      {/* 知识库 / 记忆 / 技能的应用级侧栏（同一时间最多一个激活） */}
      {shouldShowKbSidebar(activeApp, route) && (
        <Sidebar collapsible="none" className="border-r">
          <div className="electrobun-webkit-app-region-drag h-8 w-full shrink-0" />
          <SidebarResizer cssVar="--sidebar-width-user" settingKey="UI_SIDEBAR_W_PX" originFromParent />
          <KbSidebar />
        </Sidebar>
      )}
      {shouldShowMemorySidebar(activeApp, route) && (
        <Sidebar collapsible="none" className="border-r">
          <div className="electrobun-webkit-app-region-drag h-8 w-full shrink-0" />
          <SidebarResizer cssVar="--sidebar-width-user" settingKey="UI_SIDEBAR_W_PX" originFromParent />
          <MemorySidebar />
        </Sidebar>
      )}
      {shouldShowSkillsSidebar(activeApp, route) && (
        <Sidebar collapsible="none" className="border-r">
          <div className="electrobun-webkit-app-region-drag h-8 w-full shrink-0" />
          <SidebarResizer cssVar="--sidebar-width-user" settingKey="UI_SIDEBAR_W_PX" originFromParent />
          <SkillsSidebar />
        </Sidebar>
      )}
      {/* 提示词库的应用侧栏：广场/我的 + 生图/大模型/视频三类切换 + 分类导航。
          05 时代挂在已废弃的 AppSidebar 上丢失，导致广场永远停在「生图」类型。 */}
      {shouldShowPromptSidebar(activeApp, route) && (
        <Sidebar collapsible="none" className="border-r">
          <div className="electrobun-webkit-app-region-drag h-8 w-full shrink-0" />
          <SidebarResizer cssVar="--sidebar-width-user" settingKey="UI_SIDEBAR_W_PX" originFromParent />
          <PromptSidebar />
        </Sidebar>
      )}
      {/* 内容区给最小宽度：配合外层 overflow-x-auto，窄窗口时出横向滚动而不是把卡片文字压成竖排。 */}
      <SidebarInset className="min-w-[240px] overflow-hidden">
        <ContextHeader />
        <UpdateBanner />
        <Outlet />
      </SidebarInset>
      {/* Agent 生图前需要用户介入：挂在全局，任何页面都能弹。 */}
      <MediaSetupDialog />
      <AccountSwitchOverlay />
      <AccountManageDialog />
    </SidebarProvider>
  );
}
