import { Electroview } from "electrobun/view";
import type { AppRPC } from "../../bun/rpc";
import type { IslandLayout, IslandSnapshot } from "../../shared/island";
import type { PetSpeech } from "../../shared/pet";
import {
  applyThemeAttrs,
  safeThemeMode,
  safeThemePack,
  safeThemeSurface,
  safeThemeStyle,
} from "../../shared/theme";

/**
 * 岛的 RPC 客户端。
 *
 * 主进程会把全部推送扇出到已登记窗口；岛只注册自己需要的 `islandState` /
 * `islandLayout` / `petSpeak`，其余消息没有 handler，由 Electroview 静默忽略
 * （见 devkit shared/rpc.ts）。
 */
const stateListeners = new Set<(snapshot: IslandSnapshot) => void>();
const layoutListeners = new Set<(layout: IslandLayout) => void>();
const speechListeners = new Set<(speech: PetSpeech) => void>();
const mountDragEndListeners = new Set<(msg: { mountId: string; destroyed: boolean }) => void>();

const rpc = Electroview.defineRPC<AppRPC>({
  maxRequestTime: 60_000,
  handlers: {
    requests: {},
    messages: {
      islandState: (snapshot) => {
        for (const fn of stateListeners) fn(snapshot);
      },
      islandLayout: (layout) => {
        for (const fn of layoutListeners) fn(layout);
      },
      // B8：白泽在家开口（回合完成）——岛世界层出气泡 + 播音频。
      petSpeak: (speech) => {
        for (const fn of speechListeners) fn(speech);
      },
      // 挂载文件拖出销毁结束：清挂载行的 being-dragged 暗化态。
      islandMountDragEnd: (msg) => {
        for (const fn of mountDragEndListeners) fn(msg);
      },
      // 主题换肤：直接改 <html> 的 data-* 属性，island.css 的语义变量随之重算。
      themeChanged: (theme) => {
        applyThemeAttrs({
          mode: safeThemeMode(theme.mode),
          pack: safeThemePack(theme.pack),
          surface: safeThemeSurface(theme.surface),
          style: safeThemeStyle(theme.style),
        });
      },
    },
  },
});

const electrobun = new Electroview({ rpc });

if (!electrobun.rpc) {
  throw new Error("island: Electroview RPC unavailable");
}

export const islandRequest = electrobun.rpc.request;

/** 冷启动时主动拉一次权威主题（HTML 内联脚本只读 localStorage 缓存，可能为空/过期）。 */
export async function loadIslandTheme(): Promise<void> {
  try {
    const theme = await electrobun.rpc!.request.getTheme(undefined);
    applyThemeAttrs({
      mode: safeThemeMode(theme.mode),
      pack: safeThemePack(theme.pack),
      surface: safeThemeSurface(theme.surface),
      style: safeThemeStyle(theme.style),
    });
  } catch {
    // 主进程暂不可用时保留 HTML 缓存脚本已应用的主题，不影响岛的其它功能。
  }
}

export function subscribeIslandState(fn: (snapshot: IslandSnapshot) => void): () => void {
  stateListeners.add(fn);
  return () => stateListeners.delete(fn);
}

export function subscribeIslandLayout(fn: (layout: IslandLayout) => void): () => void {
  layoutListeners.add(fn);
  return () => layoutListeners.delete(fn);
}

/** B8：白泽在家开口（气泡 + 可空音频）。 */
export function subscribeIslandPetSpeech(fn: (speech: PetSpeech) => void): () => void {
  speechListeners.add(fn);
  return () => speechListeners.delete(fn);
}

/** 挂载文件拖出销毁结束（destroyed=true 已卸载，false 岛内松手取消）。 */
export function subscribeIslandMountDragEnd(
  fn: (msg: { mountId: string; destroyed: boolean }) => void,
): () => void {
  mountDragEndListeners.add(fn);
  return () => mountDragEndListeners.delete(fn);
}
