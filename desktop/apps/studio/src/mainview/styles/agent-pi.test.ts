import { expect, test } from "bun:test";
import { readFileSync } from "fs";
import { join } from "path";

/**
 * 侧栏横向滚动条的回归测试。
 *
 * 已发生的故障：会话标题是 nowrap 的，而会话行是 flex 项 —— **flex 项的自动最小尺寸
 * 是内容的最小宽度**，于是一条 40 字的首条消息把整行顶到 530px，而侧栏只有 275px，
 * 列表（overflow-y: auto，其 overflow-x 会被计算成 auto）就长出一条横向滚动条。
 * 正确的行为是：行能被压回容器宽度，标题走省略号。
 *
 * 布局在 happy-dom 里量不出来（没有排版引擎），所以这里钉住两条声明本身 ——
 * 它们不是样式偏好，是"长标题只截断、不横向滚"的硬约束。
 */
const css = readFileSync(join(import.meta.dir, "agent-pi.css"), "utf8");

function rule(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`\\n${escaped} \\{([\\s\\S]*?)\\n\\}`).exec(css);
  if (!match) throw new Error(`找不到 ${selector} 的规则`);
  return match[1]!;
}

test("会话行能被压到容器宽度，标题才能落到省略号上", () => {
  expect(rule(".pi-thread")).toContain("min-width: 0");
  // 标题自身的省略号：min-width: 0 只管得住行，文字还要自己截
  const title = rule(".pi-thread-title");
  expect(title).toContain("min-width: 0");
  expect(title).toContain("text-overflow: ellipsis");
  expect(title).toContain("white-space: nowrap");
});

test("文本列表只纵向滚：overflow-y:auto 会把 overflow-x 也算成 auto", () => {
  // 卡片区（.composer-stack-panels）已改为全平铺、不再滚动，故不在本列表内
  for (const selector of [
    ".pi-scroll-group",
    ".pi-notif-list",
    ".pi-menu-scroll",
    ".composer-ac-list",
    ".wp-scroll",
  ]) {
    expect(rule(selector)).toContain("overflow-x: hidden");
  }
});

/**
 * 会话行点击区的回归测试。
 *
 * 已发生的故障：`<button>` 的 `width: auto` 是按**内容**算的（fit-content），而行外面
 * 还套着一层装行尾"更多"按钮的定位 div，拿不到父级 flex 的 stretch —— 整行的点击区
 * 只有文字那么宽，点在行右侧的空白处没反应；标题长的行还会被撑到侧栏外面，把"更多"
 * 按钮顶到点不着的位置（实测行宽 320px、侧栏只有 275px）。
 *
 * 真机上的命中区在 happy-dom 里量不出来（没有排版引擎），所以这里钉住声明本身 ——
 * 这两处宽度不是样式偏好，是"点哪一行都算点到"的硬约束。
 */
test("会话行与「查看更多」必须显式铺满整行", () => {
  expect(rule(".pi-thread")).toContain("width: 100%");
  expect(rule(".pi-list-more")).toContain("width: 100%");
});

/**
 * 输入框上方那几张进度卡片（待办 / 目标 / 方案 / 队列）的底色回归测试。
 *
 * 已发生的故障：卡片是**浮在消息流上方**的，而它们用 shadcn 的 `bg-muted/30`
 * （30% 透明）当底 —— 透明底挡不住任何东西，底下的正文直接透上来，两段文字
 * 叠在一起看着像渲染错乱。卡片必须取 Agent 工作台自己的不透明 token，
 * 颜色同理（两套灰阶混用会在暗色主题下错位）。
 *
 * 真机上的合成结果量不出来，所以这里钉住两条：外壳取的是不透明 token，
 * 且四张卡片都不再自带半透明底。
 */
test("浮在消息流上方的卡片必须是不透明底", () => {
  const panel = rule(".composer-panel");
  expect(panel).toContain("background: var(--ds-bg-composer)");
  // 卡片区是滚动容器，卡片还要守住自己的高度，否则会被 flex 压扁
  expect(panel).toContain("flex: none");
  expect(rule(".composer-panel.accent")).toContain("var(--ds-bg-composer)");
});

test("进度卡片不自带半透明底，统一用 .composer-panel 骨架", () => {
  const files = ["todo-panel.tsx", "goal-panel.tsx", "queue-panel.tsx", "plan-card.tsx"];
  for (const file of files) {
    const src = readFileSync(join(import.meta.dir, "..", "app", "agent", file), "utf8");
    expect(src).toContain("composer-panel");
    expect(src).not.toMatch(/bg-(muted|primary)\/\d/);
  }
});

/**
 * 审批卡可见 + 卡片全平铺 + 弹层不被裁回归测试。
 *
 * 已发生的故障（三阶段）：
 * ① 方案批准 / 权限申请 / ask_user 提问与待办清单同处一个封顶 45vh 的滚动容器，
 *    清单滚轮到底就把上方审批卡顶出视野（真浏览器实测顶出 76px）——等一个用户
 *    看不到的决定。先做了分区，但两区仍各自封顶滚动，卡片多时照样要滚、体验差。
 * ② 改为输入区正常 flex 子项、消息流 flex:1 让位、卡片全平铺不封顶不内滚。
 * ③ 但给 .composer-dock 加 overflow-y:auto 兜底后，工具条里所有向上弹的菜单
 *    （权限 / 模式 / 路由 / 模型 / 知识库 / token / 输入建议 / workspace）都是 dock
 *    的后代，被这个 overflow 裁掉 —— 权限菜单只剩半截、workspace 整块打不开。
 *    修法：裁切收窄到只包卡片的 .composer-cards；dock 与 stack 一律不得 overflow，
 *    workspace 选择器和输入框 / 工具条必须在裁切容器之外。
 * ④ 工具面板（ToolsPanel）条目由工具集决定、可达几十行，全平铺把卡片区撑高、
 *    面板顶部被裁（用户实测）。它与需拍板的审批卡不同：纯展示清单，故单独限高内滚，
 *    滚动只在清单内部，标题和上方审批卡始终可见。
 *
 * happy-dom 没有排版引擎量不出堆叠，所以钉住声明 / 结构本身：
 * ① 决策区 / 进度区 / 通用卡内清单不封顶内滚；唯工具清单 .composer-tool-body 例外，
 *    必须限高 + 只纵滚（纯展示超长清单，不内滚就会撑高卡片区遮挡顶部）；
 * ② 兜底滚动只在 .composer-cards；dock / stack 明确无 overflow（否则裁掉向上弹菜单）；
 * ③ composer.tsx 里审批卡在决策区、任务清单在进度区，且两者都在 .composer-cards 内，
 *    WorkspacePicker 与 .composer-shell 在其外。
 */
test("卡片全平铺，只有卡片区兜底滚动，弹层祖先链无裁切", () => {
  // 决策区与进度区都全平铺：不封顶、不内滚
  for (const selector of [".composer-decision-dock", ".composer-stack-panels"]) {
    const css = rule(selector);
    expect(css).not.toMatch(/max-height\s*:/);
    expect(css).not.toMatch(/overflow-y\s*:\s*auto/);
  }
  // 通用卡内清单（待办等）不封顶内滚，按用户选择的"优先保卡片全可见"平铺
  expect(rule(".composer-panel-scroll")).not.toMatch(/max-height\s*:/);
  expect(rule(".composer-panel-scroll")).not.toMatch(/overflow-y\s*:\s*auto/);
  // 工具清单例外：纯展示、可达几十行，必须限高 + 只纵滚，否则撑高卡片区遮挡顶部。
  // 它的 overflow 在卡片内部，不会裁到工具条里向上弹的浮层（那些在 cards 之外）。
  const toolBody = rule(".composer-tool-body");
  expect(toolBody).toMatch(/max-height\s*:/);
  expect(toolBody).toContain("overflow-y: auto");
  expect(toolBody).toContain("overflow-x: hidden");
  // 唯一的兜底滚动在卡片区；dock / stack 不得裁切向上弹的菜单
  expect(rule(".composer-cards")).toContain("overflow-y: auto");
  expect(rule(".composer-cards")).toContain("overflow-x: hidden");
  for (const selector of [".composer-dock", ".composer-stack"]) {
    const css = rule(selector);
    expect(css).not.toMatch(/overflow-y\s*:/);
    expect(css).not.toMatch(/overflow-x\s*:/);
  }
  expect(rule(".composer-dock")).toContain("max-height: 100%");
  expect(rule(".composer-stack")).toContain("min-height: 0");

  const composer = readFileSync(
    join(import.meta.dir, "..", "app", "agent", "composer.tsx"),
    "utf8",
  );
  // 卡片区包住决策区 + 进度区
  const cards = /<div className="composer-cards">([\s\S]*?)<\/div>\s*\n\s*\{\/\* 工作区选择器/.exec(
    composer,
  );
  expect(cards).not.toBeNull();
  expect(cards![1]).toContain('<div className="composer-decision-dock">');
  expect(cards![1]).toContain('<div className="composer-stack-panels">');
  expect(cards![1]).toContain("<AgentApprovalDock");
  expect(cards![1]).toContain("<AgentTodoPanel");
  // 工作区选择器与输入框 / 工具条必须在裁切容器之外
  expect(cards![1]).not.toContain("<WorkspacePicker");
  expect(cards![1]).not.toContain("composer-shell");
  expect(composer).toMatch(/<\/div>\s*\n\s*\{\/\* 工作区选择器[\s\S]*?<WorkspacePicker/);
});

/**
 * 侧栏几何一致性（2026-11-21）。
 *
 * 已发生的故障：侧栏每个行各自写死 padding / gap / 行高 / 字号 —— 图标比文字大、
 * 每行左缘不齐、两侧留白不等、组间和组内一样松。修法是把所有侧栏几何收敛到
 * `.pi-scope` 里一组 `--pi-side-*` token，统一骨架：
 *   [行左留白][图标车道][图文间距][文字][行右留白]
 * happy-dom 量不出排版，所以钉住声明本身：同级面板用同一套 token、间距有级差、
 * 图标小于文字、行高够点击。任何一处退回裸数字都会被这里拦下。
 */
test("侧栏几何：所有行共用统一的字号 / 圆角 / 间距 / 行高 token", () => {
  const scope = rule(".pi-scope");

  // 统一 token 必须存在，且全部基于 --ui-scale（跟随界面缩放）。
  for (const token of [
    "--pi-side-pad-x",
    "--pi-side-row-pad",
    "--pi-side-icon",
    "--pi-side-gap",
    "--pi-side-row-h",
    "--pi-side-radius",
    "--pi-side-fs",
    "--pi-side-fs-label",
    "--pi-side-gap-intra",
    "--pi-side-gap-inter",
  ]) {
    expect(scope, `缺少 token ${token}`).toContain(token);
  }
  // 组间距必须大于组内距（组间比组内更松）—— token 数值断言，避免只改名不改值。
  const intra = /--pi-side-gap-intra:\s*calc\((\d+)px/.exec(scope);
  const inter = /--pi-side-gap-inter:\s*calc\((\d+)px/.exec(scope);
  expect(intra).not.toBeNull();
  expect(inter).not.toBeNull();
  expect(Number(inter![1])).toBeGreaterThan(Number(intra![1]));
  // 图标必须小于正文字号。
  const icon = /--pi-side-icon:\s*calc\((\d+(?:\.\d+)?)px/.exec(scope);
  const fs = /--pi-side-fs:\s*calc\((\d+(?:\.\d+)?)px/.exec(scope);
  expect(icon).not.toBeNull();
  expect(fs).not.toBeNull();
  expect(Number(icon![1])).toBeLessThan(Number(fs![1]));

  // 同级面板（动作项 / 会话行 / 查看更多 / 分组标题）圆角、字号、行高全部同源。
  // 会话行的文字字号落在 .pi-thread-title 上（行本身是 flex 容器），单独映射。
  for (const selector of [".pi-side-action", ".pi-thread", ".pi-list-more", ".pi-group-title"]) {
    expect(rule(selector), `${selector} 圆角未统一`).toContain(
      "border-radius: var(--pi-side-radius)",
    );
  }
  // 行高落在行容器上；分组标题的行高由父容器 .pi-group-header 提供（flex:1 撑满）。
  for (const selector of [".pi-side-action", ".pi-thread", ".pi-list-more", ".pi-group-header"]) {
    expect(rule(selector), `${selector} 行高未统一`).toContain("min-height: var(--pi-side-row-h)");
  }
  for (const selector of [
    ".pi-side-action",
    ".pi-thread-title",
    ".pi-list-more",
    ".pi-group-title",
  ]) {
    expect(rule(selector), `${selector} 字号未统一`).toContain("font-size: var(--pi-side-fs)");
  }
  // 图文间距统一（动作项 / 会话标题 / 查看更多 / 分组标题）。
  for (const selector of [
    ".pi-side-action",
    ".pi-thread-main",
    ".pi-list-more",
    ".pi-group-title",
  ]) {
    expect(rule(selector), `${selector} 图文间距未统一`).toContain("gap: var(--pi-side-gap)");
  }

  // 两侧留白一致：header 与 body 左留白用同一 token，且 body 左右对称。
  // .pi-sidebar-body 出现在联合选择器之后，用全局匹配取真正带 padding 的那条规则。
  expect(rule(".pi-sidebar-header")).toContain("padding: 0 var(--pi-side-pad-x)");
  const bodyRules = [...css.matchAll(/\.pi-sidebar-body \{([\s\S]*?)\n\}/g)].map((m) => m[1]);
  expect(
    bodyRules.some((body) =>
      body!.includes("padding: 0 var(--pi-side-pad-x) var(--pi-side-pad-x)"),
    ),
  ).toBe(true);
  // 行左缘对齐：图标车道起点 = 行内左留白；文字起点 = 左留白 + 图标 + 图文间距。
  expect(rule(".pi-thread-status")).toContain("left: var(--pi-side-row-pad)");
  expect(rule(".pi-thread-status")).toContain("width: var(--pi-side-icon)");
  // prettier 可能拆行，先折叠空白再比对完整 padding 表达式。
  // 右侧不再是 row-pad，而是恒定预留「更多」(⋯) 按钮车道（按钮宽 24px*scale + 4px 余量），
  // 否则「运行中 / 待审批」状态徽标（flex:none）会顶进按钮底下叠字（见 .pi-thread-main 注释）。
  expect(rule(".pi-thread-main").replace(/\s+/g, " ")).toContain(
    "padding: 0 calc(24px * var(--ui-scale) + 4px) 0 calc(var(--pi-side-row-pad) + var(--pi-side-icon) + var(--pi-side-gap))",
  );
  // 组内行距用 intra；段分隔用 inter（比 intra 松）。
  expect(rule(".pi-group-body")).toContain("gap: var(--pi-side-gap-intra)");
  expect(rule(".pi-sidebar-sep")).toContain("margin: var(--pi-side-gap-inter) 0");

  // TSX 侧栏图标一律 ≤12px（正文字号 13px，图标略小）。
  const sidebar = readFileSync(
    join(import.meta.dir, "..", "app", "agent", "session-sidebar.tsx"),
    "utf8",
  );
  const oversized = [...sidebar.matchAll(/<(\w+Icon)[^>]*size=\{(\d+)\}/g)].filter(
    (m) => Number(m[2]) > 12,
  );
  expect(oversized.map((m) => `${m[1]}=${m[2]}`)).toEqual([]);
});

/**
 * 侧栏底色的回归测试。
 *
 * 已发生的故障：侧栏色用 color-mix(in oklab, surface-0 92%, foreground 8%) 派生。
 * foreground 与底色色相相反（暖白底 oklch(0.97 ... 85) 配冷墨前景 oklch(0.34 ... 256)），
 * 在 oklab 里混合时两者色度互相抵消 → 得到和主区不同相的中性脏灰，肉眼就是"侧栏发灰"。
 * 降到 4% 只减轻明度差、色度仍被中和，依旧是灰。
 * 正确做法：直接取 surface-1 阶梯（与 index.css 的 --sidebar: var(--background-subtle) 同源）——
 * 从底色同相派生、只深一档，层级仍在却不发灰，且三维主题自动传导。
 *
 * 这里钉住声明本身，防止有人为"让侧栏更明显"再写回 foreground 混色。
 */
test("侧栏底色取 surface-1 阶梯，不得用 foreground 混色派生", () => {
  expect(rule(".pi-scope")).toContain("--ds-bg-sidebar: var(--surface-1)");
  // 侧栏容器必须真的用这个 token，而不是另写死色值。
  expect(rule(".pi-sidebar")).toContain("background: var(--ds-bg-sidebar)");
  // fail-closed：禁止任何 foreground 混色方案回退成脏灰。
  expect(css).not.toMatch(/--ds-bg-sidebar:[^;]*color-mix[^;]*var\(--foreground\)/);
});
