import { type ReactNode, type Ref, useState } from "react";

import { CircleUserRoundIcon, SettingsIcon } from "lucide-react";

import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@ui/tooltip";
import { useAppStore } from "@stores/app";
import { useChatStore } from "@stores/chat";
import { useAgentStore } from "@stores/agent";
import { useAuthStore } from "@stores/auth";
import { useT } from "@stores/ui-lang";
import { useRouter } from "@stores/router";
import { AccountPopover, AuthAvatar } from "@components/auth/account-popover";
import {
  WORKSPACES,
  useActiveWorkspace,
  type Workspace,
  type WorkspaceId,
} from "@/mainview/lib/nav-workspace";
import { cn } from "@/mainview/lib/utils";

/**
 * 工作区导航栏（64px）：一级导航只暴露 4 个工作区 + 设置入口。
 *
 * 与旧版 48px AppRail 的区别：
 * - 旧版把 15 个图标平铺，认知负担重、无层级感——这是「LOW」观感的首要根因。
 * - 新版一级只放 4 个工作区图标（带文字标签），二级导航收进 WorkspaceNav。
 * - 64px 宽度容得下「图标 + 两字标签」竖排，不需要悬停 tooltip 才知道是什么。
 */

function WorkspaceButton({
  active,
  label,
  onClick,
  ref,
  children,
}: {
  active: boolean;
  label: string;
  onClick?: () => void;
  /** 账号小窗用 PopoverTrigger asChild 锚定时需要 ref 能落到 <button> 上（React 19 ref-as-prop）。 */
  ref?: Ref<HTMLButtonElement>;
  children: ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          ref={ref}
          type="button"
          aria-label={label}
          aria-current={active ? "page" : undefined}
          onClick={onClick}
          className={cn(
            "relative flex w-14 flex-col items-center gap-1 rounded-2xl py-2 transition-all duration-200",
            active
              ? "bg-primary/10 text-primary ring-1 ring-primary/25"
              : "text-muted-foreground hover:bg-muted/80 hover:text-foreground active:scale-[0.98]",
          )}
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent side="right" sideOffset={8}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

/** 切到某工作区的默认应用（第一个）。 */
function useSwitchWorkspace() {
  const setActiveApp = useAppStore((s) => s.setActiveApp);
  const setRoute = useRouter((s) => s.setRoute);

  return (ws: Workspace) => {
    const first = ws.apps[0];
    if (!first) return;
    setActiveApp(first.id);
    useChatStore.getState().setActiveConversation(null);
    useChatStore.getState().setActiveMessages([]);
    useChatStore.getState().setStreaming(false);
    useAgentStore.getState().clear();
    setRoute({ path: "index" });
  };
}

export function WorkspaceRail() {
  const t = useT();
  const activeWs = useActiveWorkspace();
  const switchWs = useSwitchWorkspace();
  const route = useRouter((s) => s.route);
  const setRoute = useRouter((s) => s.setRoute);
  // 开发者模式（VIP 名单 / 网络激活任一解锁）才显示「创作」工作区。
  // Casdoor 统一登录：未登录显示「登录」图标、已登录显示头像圈，
  // 点击都弹出锚定的账号小窗（未登录时窗口内是登录按钮）。
  const authStatus = useAuthStore((s) => s.status);
  const authUser = useAuthStore((s) => s.user);
  const [accountOpen, setAccountOpen] = useState(false);
  // 登录态无关：两种状态点击账号位置都弹小窗（未登录时窗口里是登录按钮）
  const loggedIn = authStatus === "loggedIn" && authUser !== null;

  const inSettings = route.path === "settings";

  const handleClick = (ws: Workspace) => {
    // 已在此工作区时不再重复切换（清会话状态会造成闪烁）
    if (activeWs === ws.id && !inSettings) return;
    switchWs(ws);
  };

  return (
    <TooltipProvider delayDuration={300}>
      <nav
        aria-label="工作区导航"
        className="flex w-16 shrink-0 flex-col items-center gap-1 border-r bg-background/60 pb-3"
      >
        {/* 拖拽区：无框窗口标题栏 */}
        <div className="electrobun-webkit-app-region-drag h-10 w-full shrink-0" />

        {WORKSPACES.map((ws) => {
          const label = t(ws.labelKey);
          const railLabel = t(ws.railLabelKey ?? ws.labelKey);
          // 设置是全页路由：此时只高亮「设置」入口，所在工作区不重复高亮
          //（两个蓝块会让人以为同时选中了两个页面）。
          const active = !inSettings && activeWs === ws.id;
          return (
            <WorkspaceButton
              key={ws.id}
              active={active}
              label={label}
              onClick={() => handleClick(ws)}
            >
              <ws.icon className="size-5" strokeWidth={active ? 2.2 : 1.8} />
              <span className="max-w-[56px] truncate text-center text-[10px] leading-none font-medium tracking-tight">
                {railLabel}
              </span>
            </WorkspaceButton>
          );
        })}

        {/* 设置：紧跟在「系统」下方的一级入口（全页路由）。
            不再沉到最底部——底部只留账号，避免「设置」和「账号」两个图标挨在一起互相抢注意力。 */}
        <WorkspaceButton
          active={inSettings}
          label={t("nav.settings")}
          onClick={() => setRoute({ path: "settings" })}
        >
          {/* 齿轮全应用只代表「设置」：system 工作区用盒子图标，这里统一用 lucide 齿轮 */}
          <SettingsIcon className="size-5" strokeWidth={1.8} />
          <span className="max-w-[56px] truncate text-center text-[10px] leading-none font-medium tracking-tight">
            {t("nav.settings")}
          </span>
        </WorkspaceButton>

        {/* 底部只剩账号入口：账号是「人」的位置，独占最底一端 */}
        <div className="mt-auto flex flex-col items-center gap-1">
          {/* 两种登录态统一：点击账号位置弹出 Trae 风格小窗（未登录时窗口里是登录按钮） */}
          <AccountPopover open={accountOpen} onOpenChange={setAccountOpen}>
            <WorkspaceButton
              active={accountOpen}
              label={
                loggedIn && authUser ? authUser.displayName || authUser.name : t("auth.rail.login")
              }
            >
              {loggedIn && authUser ? (
                <>
                  <AuthAvatar
                    url={authUser.avatarUrl}
                    label={authUser.displayName || authUser.name}
                    className="size-5 rounded-full object-cover"
                  />
                  <span className="max-w-[56px] truncate text-center text-[10px] leading-none font-medium tracking-tight">
                    {authUser.displayName || authUser.name}
                  </span>
                </>
              ) : (
                <>
                  <CircleUserRoundIcon className="size-5" strokeWidth={1.8} />
                  <span className="max-w-[56px] truncate text-center text-[10px] leading-none font-medium tracking-tight">
                    {t("auth.rail.login")}
                  </span>
                </>
              )}
            </WorkspaceButton>
          </AccountPopover>
        </div>
      </nav>
    </TooltipProvider>
  );
}

export type { WorkspaceId };
