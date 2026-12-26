import { expect, test } from "bun:test";
import { readFileSync } from "fs";
import { join } from "path";

/**
 * 弹窗正文贴边的回归门禁。
 *
 * 已发生的故障：Appica 的 DialogHeader / DialogFooter 自带 p-6（24px），
 * 但 [data-slot=dialog-content] 中间内容区没有任何水平内边距 —— 直接子元素
 * （描述段落、表单、列表）整段贴到弹窗左右边缘，与标题缩进错位。
 * 用户截图反馈「详细里面的内容太靠边了」。
 *
 * 布局在 happy-dom 里量不出来（没有排版引擎），所以这里钉住 styles/index.css
 * 里的兜底规则本身：规则必须存在、必须放在 @layer components（Tailwind 工具类
 * 才能按需覆盖）、必须排除 Header/Footer/关闭按钮，且带 p-0 豁免。
 */
const css = readFileSync(join(import.meta.dir, "index.css"), "utf8");

const layerMatch = /@layer components \{([\s\S]*?)\n\}/.exec(css);
if (!layerMatch) throw new Error("找不到 @layer components 块");
// Prettier 可能把长选择器折行，比对前把空白压掉。
const rule = (layerMatch[1] ?? "").replace(/\s+/g, "");

test("弹窗内容区子元素统一补水平内边距（与 Header/Footer 对齐）", () => {
  expect(rule).toContain('[data-slot="dialog-popup"]');
  expect(rule).toContain('[data-slot="dialog-content"]');
  expect(rule).toContain("padding-inline:1.5rem");
});

test("规则排除 Header / Footer / 关闭按钮，避免双重内边距", () => {
  expect(rule).toContain(':not([data-slot="dialog-header"])');
  expect(rule).toContain(':not([data-slot="dialog-footer"])');
  expect(rule).toContain(':not([data-slot="dialog-close-button"])');
});

test("规则在 components 层（工具类可覆盖）且带 p-0 全幅豁免", () => {
  expect(rule).toContain(':not(.p-0)');
  // 豁免的坑要写在注释里：给 DialogContent 加含 "p-0" 子串的类（如 top-0）会误豁免。
  expect(css).toContain('含 "p-0" 子串');
});
