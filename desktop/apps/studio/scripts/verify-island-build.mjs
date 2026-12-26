/**
 * fail-closed 门禁：确认 Electrobun 产物（岛 / 宠物窗）比源码新。
 *
 * 历史事故：`vite build` 只更新 `dist/`，dev 模式下 webview 回落到
 * `views://` 磁盘产物（build/dev-win-x64/.../Resources/app/views）。只跑
 * vite build 就等于没构建 —— 表现为「代码明明改对了，实机还是旧行为」。
 * 凡是涉及岛 / 宠物窗这类原生窗口的改动，验证链必须以 `build:dev` 收尾，
 * 这条门禁在末尾把「产物确实被刷新」变成硬性检查，而不是靠人记。
 *
 * 用法：bun scripts/verify-island-build.mjs
 */
import { existsSync, readdirSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const studio = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const views = join(
  studio,
  "build",
  "dev-win-x64",
  "YANZHITI-dev",
  "Resources",
  "app",
  "views",
  "mainview",
  "assets",
);
const bunMain = join(studio, "build", "dev-win-x64", "YANZHITI-dev", "Resources", "main.js");

const sources = [
  "src/mainview/island/island-app.tsx",
  "src/mainview/island/island-world.tsx",
  "src/mainview/island/island.css",
  "src/mainview/island/rpc.ts",
  "src/mainview/pet/pet-app.tsx",
  "src/mainview/pet/pet.css",
  "src/mainview/mount-drag.html",
  "src/mainview/mount-drag/main.tsx",
  "src/mainview/components/explosion-effect.tsx",
  "src/bun/island-window.ts",
  "src/bun/island-native.ts",
  "src/bun/island-state.ts",
  "src/bun/mount-drag-overlay.ts",
  "src/bun/pet-window.ts",
  "src/bun/rpc/index.ts",
  "src/bun/webview-bounds.ts",
  "src/shared/island.ts",
  "src/shared/pet.ts",
];

const failures = [];
const mtimeOf = (p) => {
  try {
    return statSync(p).mtimeMs;
  } catch {
    return null;
  }
};

if (!existsSync(views)) {
  failures.push(`缺少 Electrobun 视图产物目录：${views}`);
} else {
  const entries = readdirSync(views).filter((f) => /^(island|pet|mountDrag)-.*\.(js|css)$/.test(f));
  for (const prefix of ["island", "pet", "mountDrag"]) {
    const matched = entries.filter((f) => f.startsWith(`${prefix}-`) && f.endsWith(".js"));
    if (matched.length === 0) failures.push(`${views} 里没有 ${prefix}-*.js 产物`);
    else {
      const newest = Math.max(...matched.map((f) => mtimeOf(join(views, f)) ?? 0));
      const stale = sources.filter((s) => {
        const t = mtimeOf(join(studio, s));
        return t != null && t > newest;
      });
      if (stale.length > 0) {
        failures.push(
          `${prefix} 产物陈旧（落后于源码）：${stale.join(", ")}\n` +
            `  请跑 bun run build:dev（vite build + electrobun build），只跑 vite build 不算构建`,
        );
      }
    }
  }
}

const mainTime = mtimeOf(bunMain);
if (mainTime == null) {
  failures.push(`缺少主进程产物：${bunMain}`);
} else {
  const staleBun = [
    "src/bun/island-window.ts",
    "src/bun/island-native.ts",
    "src/bun/pet-window.ts",
    "src/bun/rpc/index.ts",
  ].filter((s) => {
    const t = mtimeOf(join(studio, s));
    return t != null && t > mainTime;
  });
  if (staleBun.length > 0) {
    failures.push(`主进程产物 main.js 陈旧（落后于）：${staleBun.join(", ")}`);
  }
}

if (failures.length > 0) {
  console.error("[island-build-gate] FAIL");
  for (const f of failures) console.error(`  - ${f}`);
  process.exit(1);
}
console.log("[island-build-gate] OK: 岛 / 宠物窗的 views 与 main.js 产物均新于源码");
