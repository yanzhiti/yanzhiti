/**
 * 分层依赖守门员：通用组件不得反向依赖页面实现
 *
 * 背景（真实事故）：`components/WorkspaceFileModal` 静态 import 了
 * `pages/Agent/Workspace/components`，而后者里的 `FileEditor` 引入
 * remark-gfm → mdast / micromark 一整条 markdown 渲染链。
 * 引用链 Header → WorkspaceFileButton → WorkspaceFileModal → 页面代码，
 * 于是 300KB 的 markdown 链被拖进首屏 chunk（index 1.11MB 的很大一块）。
 *
 * 通用层（components/）反向依赖页面层（pages/）是分层倒置：
 * 页面本该是依赖图的叶子，一旦被通用组件引用，就会顺着
 * Header / MainLayout 这些首屏模块被静态打进主 chunk，
 * 让路由懒加载形同虚设。
 *
 * 策略：**冻结基线**。下列白名单是历史遗留，它们自身已处于异步 chunk
 * （弹窗被 React.lazy 包裹，或只被懒加载页面引用），不进首屏，
 * 因此改造没有体积收益。但**不允许新增**——新增的反向依赖几乎必然
 * 会再次把页面代码拖进首屏。
 */
import { describe, it, expect } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, resolve, dirname } from "node:path";

const SRC_ROOT = resolve(__dirname, "..");
const COMPONENTS_DIR = join(SRC_ROOT, "components");
const PAGES_DIR = join(SRC_ROOT, "pages");

/** 历史遗留白名单：文件相对路径 -> 允许引用的页面模块前缀 */
const ALLOWED_LEGACY: Record<string, string> = {
  "components/ModelsModal/index.tsx": "pages/Settings/Models",
  "components/SecuritySettingsModal/index.tsx": "pages/Settings/Security",
  "components/WorkspaceFileModal/index.tsx":
    "pages/Agent/Workspace/components",
};

function walk(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      out.push(...walk(full));
    } else if (/\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name)) {
      out.push(full);
    }
  }
  return out;
}

/** 只查静态 import：动态 import() 属于按需加载，不会拖进首屏，允许。 */
function staticSpecifiers(src: string): string[] {
  const specs: string[] = [];
  // 先剥掉块注释与行注释，避免注释里的示例代码被当成真实依赖。
  const code = src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/[^\n]*/g, "");
  // 说明：import 语句常常跨多行（`import {\n A,\n B,\n} from "x"`），
  // 因此不能直接按行匹配，改为匹配 `from "x"` 后回溯最近的 import/export 关键字。
  const re = /(import|export)\b(?:[\s\S]*?)\bfrom\s*['"]([^'"]+)['"]/g;
  for (const m of code.matchAll(re)) {
    // `import type` / `export type` 在编译期被完全擦除，不进产物，不约束。
    if (/^\s*(import|export)\s+type\b/.test(m[0])) continue;
    specs.push(m[2]);
  }
  // 副作用导入：import "x"
  for (const m of code.matchAll(/(?:^|\n)\s*import\s*['"]([^'"]+)['"]/g)) {
    specs.push(m[1]);
  }
  return specs;
}

function toPosix(p: string): string {
  return p.split("\\").join("/");
}

function findViolations(): Array<{ file: string; spec: string }> {
  const violations: Array<{ file: string; spec: string }> = [];
  for (const file of walk(COMPONENTS_DIR)) {
    const dir = dirname(file);
    for (const spec of staticSpecifiers(readFileSync(file, "utf-8"))) {
      if (spec.startsWith("@/pages/") || spec.startsWith("pages/")) {
        violations.push({ file: toPosix(relative(SRC_ROOT, file)), spec });
        continue;
      }
      if (!spec.startsWith(".")) continue;
      if (resolve(dir, spec).startsWith(PAGES_DIR)) {
        violations.push({ file: toPosix(relative(SRC_ROOT, file)), spec });
      }
    }
  }
  return violations;
}

describe("分层依赖守门员（components 不得反向依赖 pages）", () => {
  it("没有超出白名单的新增反向依赖", () => {
    const violations = findViolations();
    const unexpected = violations.filter(({ file, spec }) => {
      const allowed = ALLOWED_LEGACY[file];
      return !allowed || !spec.replace(/\\/g, "/").includes(allowed);
    });

    expect(
      unexpected.map((v) => `${v.file} -> ${v.spec}`),
      `components/ 反向依赖 pages/ 会把页面代码静态拖进首屏（详见文件头注释）。
       若为历史遗留请加入 ALLOWED_LEGACY 白名单并注明它为何不进首屏；
       否则请改为 React.lazy 动态引入，或把共用逻辑下沉到 components/ hooks/。`,
    ).toEqual([]);
  });

  it("WorkspaceFileModal 必须保持按需加载（不得改回静态 import）", () => {
    const src = readFileSync(
      join(COMPONENTS_DIR, "WorkspaceFileButton", "index.tsx"),
      "utf-8",
    );
    // 该弹窗内的 FileEditor 携带 remark-gfm → mdast / micromark 渲染链，
    // 静态引入会顺着 Header 把约 300KB 拖进首屏。
    expect(
      /lazy\(\s*\(\s*\)\s*=>\s*import\(/.test(src),
      "WorkspaceFileButton 必须用 React.lazy(() => import(...)) 引入弹窗",
    ).toBe(true);
    expect(
      /import\s+WorkspaceFileModal\s+from/.test(src),
      "WorkspaceFileButton 不得静态 import WorkspaceFileModal",
    ).toBe(false);
  });

  it("白名单里的条目都仍然存在（避免白名单腐烂后失去约束力）", () => {
    const violations = findViolations();
    const files = new Set(violations.map((v) => v.file));
    for (const file of Object.keys(ALLOWED_LEGACY)) {
      expect(files.has(file), `白名单条目 ${file} 已不存在，请从 ALLOWED_LEGACY 移除`).toBe(
        true,
      );
    }
  });
});
