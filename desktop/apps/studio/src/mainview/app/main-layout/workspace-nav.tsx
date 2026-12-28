import { type ReactNode } from "react";

import { useAppStore } from "@stores/app";
import { useChatStore } from "@stores/chat";
import { useAgentStore } from "@stores/agent";
import { useT } from "@stores/ui-lang";
import { useRouter } from "@stores/router";
import {
  WORKSPACES,
  useActiveWorkspace,
  isSingleAppWorkspace,
  type WorkspaceApp,
} from "@/mainview/lib/nav-workspace";
import { isFullPageRoute } from "./sidebar-visibility";
import { cn } from "@/mainview/lib/utils";

/**
 * 工作区二级导航（180px）：当前工作区内的应用列表。
 *
 * - 单应用工作区（agent）不渲染二级导航——Agent 自带会话侧栏，再加一层只会重复。
 * - 每项：图标 + 文字标签，激活态左缘 2px 高亮条 + 背景色。
 * - 顶部带工作区标题，让用户始终知道自己在哪个上下文里。
 */

function NavItem({
  active,
  label,
  onClick,
  children,
}: {
  active: boolean;
  label: string;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-current={active ? "page" : undefined}
      onClick={onClick}
      className={cn(
        "group relative flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-left transition-all duration-150",
        active
          ? "bg-primary/10 font-medium text-primary ring-1 ring-primary/20"
          : "text-muted-foreground hover:bg-muted/80 hover:text-foreground",
      )}
    >
      {/* 激活态左缘指示条 */}
      <span
        className={cn(
          "absolute top-1/2 left-0 h-5 w-0.5 -translate-y-1/2 rounded-full transition-opacity",
          active ? "bg-primary opacity-100" : "opacity-0",
        )}
        aria-hidden
      />
      <span
        className={cn(
          "shrink-0",
          active ? "text-primary" : "text-muted-foreground group-hover:text-foreground",
        )}
      >
        {children}
      </span>
      <span className="truncate text-sm">{label}</span>
    </button>
  );
}

export function WorkspaceNav() {
  const t = useT();
  const activeWsId = useActiveWorkspace();
  const activeApp = useAppStore((s) => s.activeApp);
  const setActiveApp = useAppStore((s) => s.setActiveApp);
  const setRoute = useRouter((s) => s.setRoute);
  const route = useRouter((s) => s.route);

  const ws = WORKSPACES.find((w) => w.id === activeWsId);
  // 全页路由（设置 / 模型详情 / 文档查看）自带导航或不需要二级栏：
  // 设置页已经有自己的分类导航，再挂一列「系统」应用列表就成了两个侧栏并排。
  if (!ws || isSingleAppWorkspace(ws) || isFullPageRoute(route)) return null;

  const handleSelect = (app: WorkspaceApp) => {
    const id = app.id;
    // 已激活时不重复切换
    if (route.path === "index" && activeApp === id) return;
    setActiveApp(id);
    useChatStore.getState().setActiveConversation(null);
    useChatStore.getState().setActiveMessages([]);
    useChatStore.getState().setStreaming(false);
    useAgentStore.getState().clear();
    setRoute({ path: "index" });
  };

  // 设置已是 rail 的一级入口，不在本工作区的应用列表里：设置页时不高亮任何应用项。
  const isActive = (app: WorkspaceApp): boolean =>
    route.path !== "settings" && activeApp === app.id;

  return (
    <nav
      aria-label={`${t(ws.labelKey)}导航`}
      className="flex w-44 shrink-0 flex-col border-r bg-background/40"
    >
      {/* 拖拽区 */}
      <div className="electrobun-webkit-app-region-drag h-10 w-full shrink-0" />

      {/* 工作区标题 */}
      <div className="px-4 pt-1 pb-2">
        <p className="text-[11px] font-semibold tracking-widest text-muted-foreground/70 uppercase">
          {t(ws.labelKey)}
        </p>
      </div>

      {/* 应用列表 */}
      <div className="flex flex-col gap-0.5 px-2">
        {ws.apps.map((app) => (
          <NavItem
            key={app.id}
            active={isActive(app)}
            label={t(app.labelKey)}
            onClick={() => handleSelect(app)}
          >
            <app.icon className="size-4" strokeWidth={isActive(app) ? 2.2 : 1.8} />
          </NavItem>
        ))}
      </div>
    </nav>
  );
}
