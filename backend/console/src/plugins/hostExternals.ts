/**
 * hostExternals.ts
 *
 * Exposes shared host dependencies and a reactive plugin registry on
 * `window.衍智体` so plugin bundles can register routes and tool renderers
 * without bundling their own copies of React / antd.
 *
 * Call `installHostExternals()` once at application startup (main.tsx).
 *
 * 首屏体积约束（重要）：
 *   这里**不能**静态 `import * as antd from "@/components/ui"`。
 *   命名空间导入会让 rollup 保留 barrel 的每一个导出，等于把整套 UI 组件库
 *   （Form / Table / Select / charts / Upload …）和全部图标钉进首屏，
 *   tree-shaking 完全失效（实测 198KB）。
 *   因此 UI 套件改为动态 import：装进独立异步 chunk，不进首屏预载，
 *   加载完成后补写回 `window.衍智体.host`。
 */

import React from "react";
import ReactDOM from "react-dom";
import { getApiUrl, getApiToken } from "../api/config";

declare const VITE_API_BASE_URL: string;

// ─────────────────────────────────────────────────────────────────────────────
// Public types
// ─────────────────────────────────────────────────────────────────────────────

/** Shared host dependencies exposed to plugin bundles via `window.衍智体.host`. */
export interface HostExternals {
  React: typeof React;
  ReactDOM: typeof ReactDOM;
  /**
   * 自研 UI 组件库。**异步补齐**：`installHostExternals()` 返回时可能尚未就绪，
   * 插件应等待 `hostReady` 或在实际渲染时读取（渲染必然晚于启动）。
   */
  antd: typeof import("@/components/ui");
  /** 自研图标库，同样异步补齐。 */
  antdIcons: typeof import("@/components/ui/icons");
  /** UI 套件加载完成的 promise，插件如需同步取用可 await 它。 */
  hostReady: Promise<void>;
  apiBaseUrl: string;
  getApiUrl: typeof getApiUrl;
  getApiToken: typeof getApiToken;
}

export interface PluginRouteDeclaration {
  /** Full URL path, e.g. "/plugin/my-plugin/dashboard". */
  path: string;
  component: React.ComponentType;
  /** Sidebar display label. */
  label: string;
  /** Emoji or short icon text. */
  icon?: string;
  /** Lower number = appears earlier in sidebar. Defaults to 0. */
  priority?: number;
}

/** Internal per-plugin registration record. */
export interface PluginRegistration {
  pluginId: string;
  routes: PluginRouteDeclaration[];
  toolRenderers: Record<string, React.FC<any>>;
}

// ─────────────────────────────────────────────────────────────────────────────
// PluginSystem — reactive singleton
// ─────────────────────────────────────────────────────────────────────────────

class PluginSystem {
  private records = new Map<string, PluginRegistration>();
  private listeners = new Set<() => void>();

  // ── Write API ───────────────────────────────────────────────────────────

  addRoutes(pluginId: string, routes: PluginRouteDeclaration[]): void {
    const rec = this._record(pluginId);
    rec.routes.push(...routes);
    this._notify();
  }

  addToolRenderers(
    pluginId: string,
    renderers: Record<string, React.FC<any>>,
  ): void {
    const rec = this._record(pluginId);
    Object.assign(rec.toolRenderers, renderers);
    this._notify();
  }

  // ── Read API (consumed by PluginContext / usePlugins) ────────────────────

  /** Merged map of all tool renderers across all plugins. */
  getToolRenderConfig(): Record<string, React.FC<any>> {
    const out: Record<string, React.FC<any>> = {};
    for (const rec of this.records.values())
      Object.assign(out, rec.toolRenderers);
    return out;
  }

  /** Flat list of all page routes across all plugins, sorted by priority. */
  getRoutes(): PluginRouteDeclaration[] {
    const out: PluginRouteDeclaration[] = [];
    for (const rec of this.records.values()) out.push(...rec.routes);
    return out.sort((a: any, b: any) => (a.priority ?? 0) - (b.priority ?? 0));
  }

  // ── Subscription ─────────────────────────────────────────────────────────

  /** Subscribe to any registration change. Returns an unsubscribe function. */
  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  // ── Internals ────────────────────────────────────────────────────────────

  private _record(pluginId: string): PluginRegistration {
    if (!this.records.has(pluginId)) {
      this.records.set(pluginId, { pluginId, routes: [], toolRenderers: {} });
    }
    return this.records.get(pluginId)!;
  }

  private _notify(): void {
    this.listeners.forEach((fn) => fn());
  }
}

/** Global singleton — imported by PluginContext to subscribe to changes. */
export const pluginSystem = new PluginSystem();

// ─────────────────────────────────────────────────────────────────────────────
// Global declarations
// ─────────────────────────────────────────────────────────────────────────────

/** Namespace object. */
export interface WindowNamespace {
  /** Shared host dependencies (React, antd, API helpers). */
  host: HostExternals;
  /**
   * Mutable module registry. Host modules are registered at startup.
   * Plugins can access and modify module exports to monkey-patch host functions.
   */
  modules: Record<string, Record<string, unknown>>;
  /** Register page routes for a plugin. */
  registerRoutes?: (pluginId: string, routes: PluginRouteDeclaration[]) => void;
  /** Register tool-call renderers for a plugin. */
  registerToolRender?: (
    pluginId: string,
    renderers: Record<string, React.FC<any>>,
  ) => void;
}

declare global {
  interface Window {
    衍智体: WindowNamespace;
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Install (call once in main.tsx)
// ─────────────────────────────────────────────────────────────────────────────

/**
 * 动态装载自研 UI 套件与图标库。
 *
 * 用 `import()` 而非静态 import，是为了让它落到独立异步 chunk：
 * 首屏只保留真正用到的组件，其余（Form/Table/Select/charts…）按需下载。
 */
async function loadHostUiKit() {
  const [ui, icons] = await Promise.all([
    import("@/components/ui"),
    import("@/components/ui/icons"),
  ]);
  return { ui, icons };
}

export function installHostExternals(): void {
  const apiBaseUrl =
    typeof VITE_API_BASE_URL !== "undefined" ? VITE_API_BASE_URL : "";

  if (!window.衍智体) {
    (window as any).衍智体 = {} as WindowNamespace;
  }

  if (!window.衍智体.host) {
    const host: HostExternals = {
      React,
      ReactDOM,
      // 占位：loadHostUiKit 完成后立即补写。类型上保持非空，
      // 避免外部插件为「可能未定义」写一堆判空；渲染时机必然晚于本次同步安装。
      antd: undefined as unknown as HostExternals["antd"],
      antdIcons: undefined as unknown as HostExternals["antdIcons"],
      hostReady: Promise.resolve(),
      apiBaseUrl,
      getApiUrl,
      getApiToken,
    };
    host.hostReady = loadHostUiKit().then(({ ui, icons }) => {
      host.antd = ui;
      host.antdIcons = icons;
    });
    // 失败不能影响主应用启动：插件取用的 UI 套件会缺失，但宿主本身照常运行。
    void host.hostReady.catch((err) => {
      console.warn("[hostExternals] 自研 UI 套件按需装载失败", err);
    });
    window.衍智体.host = host;
  }

  if (!window.衍智体.registerRoutes) {
    window.衍智体.registerRoutes = (pluginId: any, routes: any) => {
      pluginSystem.addRoutes(pluginId, routes);
      console.info(
        `[plugin:${pluginId}] registerRoutes → ${routes.length} route(s)`,
      );
    };
  }

  if (!window.衍智体.registerToolRender) {
    window.衍智体.registerToolRender = (pluginId: any, renderers: any) => {
      pluginSystem.addToolRenderers(pluginId, renderers);
      console.info(
        `[plugin:${pluginId}] registerToolRender → ${Object.keys(
          renderers,
        ).join(", ")}`,
      );
    };
  }
}
