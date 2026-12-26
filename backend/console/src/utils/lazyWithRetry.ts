import { lazy } from "react";
import type { ComponentType } from "react";
import { moduleRegistry } from "../plugins/moduleRegistry";

const MAX_RETRIES = 3;
const RETRY_DELAY_MS = 1000;

// ---------------------------------------------------------------------------
// Internal helpers
// ---------------------------------------------------------------------------

/**
 * Derive the module-registry key from an import path, e.g.
 *   "../pages/Settings/Debug/index.tsx"  →  "Settings/Debug/index"
 *   "../../pages/Settings/Debug"         →  "Settings/Debug/index"
 */
function pathToModuleKey(importPath: string): string {
  const key = importPath.replace(/^.*\/pages\//, "").replace(/\.[^.]+$/, "");
  // Bare-directory imports are registered as "<Dir>/index" in registerHostModules
  return !/\/index$/.test(key) ? `${key}/index` : key;
}

function retryImport<T extends ComponentType<any>>(
  factory: () => Promise<{ default: T }>,
  retries: number,
): Promise<{ default: T }> {
  return factory().catch((error: unknown) => {
    if (retries <= 0) throw error;
    return new Promise<{ default: T }>((resolve) =>
      setTimeout(
        () => resolve(retryImport(factory, retries - 1)),
        RETRY_DELAY_MS,
      ),
    );
  });
}

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

/**
 * Like `React.lazy` but retries on chunk-load failure.
 * Pass the import path as a second argument to enable plugin-registry lookup:
 *
 * ```ts
 * // registry lookup enabled
 * const DebugPage = lazyWithRetry(
 *   () => import("../../pages/Settings/Debug"),
 *   "../../pages/Settings/Debug",
 * );
 * // no registry lookup (default behaviour, unchanged)
 * const ModelsPage = lazyWithRetry(() => import("../../pages/Settings/Models"));
 * ```
 *
 * 注意：这里刻意**不使用** `import.meta.glob` 做「路径字符串 → 动态 import」的映射。
 * glob 会被 Vite 展开成一张覆盖全部页面的静态路由清单（实测 66KB，约 600 条），
 * 硬塞进首屏 chunk —— 只为省一个 `() => import(...)` 的写法并不划算。
 * 直接传 factory，Vite 依旧会为每个页面生成独立的异步 chunk，插件注册表机制也照常生效。
 */
export function lazyWithRetry<T extends ComponentType<any>>(
  factory: () => Promise<{ default: T }>,
  moduleKeyOrPath?: string,
) {
  return lazy(() =>
    // 页面 chunk 与该语言剩余文案并行下载。
    // 首屏只打包 core 分片（约 17.8KB gzip），rest 分片（约 34.5KB gzip）在这里补齐，
    // 于是路由渲染时文案一定是完整的，不会闪出原始 key。
    //
    // 这里刻意用 **动态** import 拿 ensureFullTranslations：
    // 若干测试只 mock 了 react-i18next 的 useTranslation，静态引入 i18n 会让它们在
    // 收集阶段就去初始化真实 i18next 而报错。i18n 只在路由真正加载时才需要。
    Promise.all([
      retryImport(factory, MAX_RETRIES),
      import("../i18n").then((mod) => mod.ensureFullTranslations()),
    ]).then(([mod]) => {
      if (!moduleKeyOrPath) return mod;
      const key = moduleKeyOrPath.startsWith(".")
        ? pathToModuleKey(moduleKeyOrPath)
        : moduleKeyOrPath;
      // 静默查表：getModule 在「尚未回填」时不会打 warn（首次按需加载时本就还没注册）。
      // 注意此处不能用 moduleRegistry.get(key,"default") —— 它在未命中时会 console.warn，
      // 而本函数的设计是「按需回填」，首次加载必然未命中，于是每个懒加载页面都会刷一条
      // 无害但刺眼的 [moduleRegistry] Module not found 警告。插件补丁路径不受影响。
      const existing = moduleRegistry.getModule(key);
      if (existing && existing.default) return { default: existing.default as T };
      // 回填：把真实加载到的模块写回注册表，插件仍可通过 window.衍智体.modules
      // 读取 / 覆盖它（只是时机从「启动时全量」变为「按需填充」）。
      moduleRegistry.register(key, mod as unknown as Record<string, unknown>);
      return mod;
    }),
  );
}
