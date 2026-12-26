import type { AppId } from "@stores/app";
import type { Route } from "@stores/router";

/**
 * 主布局左侧「应用侧栏」的可见性规则。
 *
 * 左侧功能栏（AppRail）右边只容得下一条应用侧栏：要么是当前应用自己的侧栏
 *（知识库的库列表；AGENT 的会话侧栏挂在 AgentWindow 内部，随界面整体卸载），
 * 要么是全页路由自带的侧栏（设置页的分类导航）——二者不能并排出现。
 *
 * 设置 / 模型详情 / 文档查看是全页路由：主区域渲染的是独立页面，不再是任何
 * 应用的界面。应用侧栏若只按 activeApp 判断，从知识库点左下角「设置」后会
 * 残留库列表面板，左侧同时挂两个侧栏；而从 AGENT 进入设置时只有一个侧栏，
 * 两条路径的表现不一致。
 */

/** 全页路由：主区域渲染自带侧栏或不需要侧栏的独立页面。 */
export function isFullPageRoute(route: Route): boolean {
  return route.path === "settings" || route.path === "model-detail" || route.path === "document";
}

/** 知识库的库列表面板：仅在知识库应用自己的界面出现。 */
export function shouldShowKbSidebar(activeApp: AppId, route: Route): boolean {
  return activeApp === "kb" && !isFullPageRoute(route);
}

/** 记忆应用的分类过滤侧栏：仅在记忆应用自己的界面出现。 */
export function shouldShowMemorySidebar(activeApp: AppId, route: Route): boolean {
  return activeApp === "memory" && !isFullPageRoute(route);
}

/** 技能应用的六区导航侧栏：仅在技能应用自己的界面出现。 */
export function shouldShowSkillsSidebar(activeApp: AppId, route: Route): boolean {
  return activeApp === "skills" && !isFullPageRoute(route);
}

/**
 * 提示词库的应用侧栏：广场/我的切换 + 生图/大模型/视频三类切换 + 分类导航。
 *
 * 05 时代此侧栏挂在已废弃的 AppSidebar 上，AppSidebar 被 AppRail 取代后一并丢失，
 * 导致提示词广场永远停留在默认的「生图」类型——用户无法切换到视频/大模型提示词。
 * 这里独立挂载修复该回归。
 */
export function shouldShowPromptSidebar(activeApp: AppId, route: Route): boolean {
  return activeApp === "prompt" && !isFullPageRoute(route);
}
