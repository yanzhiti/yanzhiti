// 反 slop 规则门禁：钉死"层级刻度 / 主题语义色 / 动态降级 / 风格密度轴 / 岛一致性 / Linear 纪律"六条全局约束。
//
// 这些不是样式偏好，是回归防线：
//   1. z-index 曾各写各的裸数字（9999 / 1000），层级无法统一 → 必须在 tokens.css 登记刻度，
//      业务代码只引用 var(--z-*)，不得再出现裸数字。
//   2. workflow / completion 两个面板曾整页硬编码浅色 hex，深色主题下变刺眼色块 →
//      必须取项目已有的主题 token（Appica 语义色 / --chart-*）。
//   3. 主界面装饰动画（生图 / 语音 / 激活）曾只有个别做 reduced-motion 降级 →
//      必须在 index.css 有统一兜底覆盖全部装饰动画类。
//   4. --style-density 曾定义了却没有档位赋值、也没有消费者（死 token）→
//      必须绑定到 Tailwind --spacing 基准，standard 零回归、compact 收紧。
//   5. island.css 是独立 CSS 入口（覆盖不到主窗兜底）：末尾曾写裸 rgba 危险色 +
//      引用未定义的 --island-error，且 54 个装饰动画零 reduced-motion 降级 →
//      危险色必须从单一锚点派生、锚点必须定义、装饰动画必须统一降级。
//   6. Linear 设计纪律落地：四级表面阶梯 + 三级发丝描边（层级靠明度/描边不靠阴影）、
//      标题负字距（覆盖 Tailwind 内置 tracking-tight）、深色档壁纸收敛为极淡冷光；
//      同时锁死"浅色轴 / 壁纸结构 / 六配色包"不得被误删（Linear 原教旨禁这些，但它们是本项目资产）。
import { expect, test } from "bun:test";
import { readFileSync } from "fs";
import { join } from "path";

const read = (rel: string) => readFileSync(join(import.meta.dir, rel), "utf8");

const tokens = read("tokens.css");
const themeCss = read("theme.css");
const indexCss = read("index.css");
const agentPiCss = read("agent-pi.css");
const workflow = read("../app/workflow-screen.tsx");
const completion = read("../app/agent/completion-panel.tsx");
const explosion = read("../components/explosion-effect.tsx");
const islandCss = read("../island/island.css");

test("tokens.css 定义完整 z-index 刻度", () => {
  for (const name of ["base", "raised", "menu", "overlay", "floating", "toast", "celebration"]) {
    expect(tokens, `缺 --z-${name}`).toContain(`--z-${name}:`);
  }
  // 层级刻度是纯 CSS 变量，业务代码用 var(--z-*) 引用；不做 @theme 自引用映射
  // （@theme inline 里写 --z-x: var(--z-x) 会构成循环依赖，整条计算失效）。
});

test("业务代码不再写裸 z-index 数字，一律引用刻度", () => {
  expect(explosion).toContain('zIndex: "var(--z-celebration)"');
  expect(agentPiCss).toContain("z-index: var(--z-floating)");
  // 这两个目标文件里不得再有裸的 z-index 数字
  for (const src of [explosion, agentPiCss]) {
    expect(src).not.toMatch(/z-?[Ii]ndex\s*[:=]\s*\d{3,}/);
  }
});

test("workflow / completion 面板不再硬编码浅色 hex，改取主题 token", () => {
  for (const [name, src] of [
    ["workflow", workflow],
    ["completion", completion],
  ] as const) {
    expect(src, `${name} 仍有裸 hex`).not.toMatch(/"#[0-9a-fA-F]{3,8}"/);
  }
  expect(workflow).toContain("var(--background)");
  expect(workflow).toContain("var(--chart-1)");
  expect(completion).toContain("var(--success-emphasis)");
  expect(completion).toContain("var(--error-emphasis)");
});

test("主界面装饰动画有统一 reduced-motion 兜底", () => {
  // index.css 有两段 reduced-motion：activation-glow 专属 + 装饰动画全局兜底。
  // 取包含 .gen-fish 的那一段（全局兜底段）。
  const blocks = [
    ...indexCss.matchAll(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/g),
  ];
  expect(blocks.length, "index.css 缺 reduced-motion 段").toBeGreaterThan(0);
  const body = blocks.map((m) => m[1]!).find((b) => b.includes(".gen-fish")) ?? "";
  expect(body, "缺装饰动画全局兜底段").not.toBe("");
  for (const cls of [
    ".gen-fish",
    ".gen-bubble",
    ".gen-spark",
    ".gen-canvas",
    ".gen-ring",
    ".gen-shimmer",
    ".tts-eq",
    ".orb-halo",
    ".orb-speaking",
  ]) {
    expect(body, `reduced-motion 未覆盖 ${cls}`).toContain(cls);
  }
});

test("风格密度轴接入全局间距基准，standard 零回归", () => {
  // Tailwind 4 所有间距工具类（p-/m-/gap-/space-）都是 calc(var(--spacing) * N)，
  // 只有把 --spacing 绑定到 density，风格轴才能真正改变间距，而不是只改圆角。
  expect(themeCss).toContain("--spacing: calc(0.25rem * var(--style-density))");
  // 默认档必须是 1，保证与改动前逐像素一致。
  expect(themeCss).toContain("--style-density: 1;");

  // compact 档要真正收紧密度。
  const compact = /html\[data-style="compact"\]\s*\{([\s\S]*?)\}/.exec(themeCss)?.[1] ?? "";
  expect(compact, "compact 档规则缺失").not.toBe("");
  const density = /--style-density:\s*([\d.]+)/.exec(compact)?.[1];
  expect(density, "compact 未设置密度").toBeDefined();
  expect(Number(density), "compact 密度应小于 1").toBeLessThan(1);

  // soft 只放大圆角，密度维持 standard（不覆盖）。
  const soft = /html\[data-style="soft"\]\s*\{([\s\S]*?)\}/.exec(themeCss)?.[1] ?? "";
  expect(soft, "soft 档不应覆盖密度").not.toContain("--style-density");
});

test("island.css 危险色从单一锚点派生，无裸 hex/rgba", () => {
  // --island-error 曾只有引用、无定义，一直走写死的红色回退；必须显式定义并从 --err 派生。
  expect(islandCss).toContain("--island-error: var(--err)");
  expect(islandCss).not.toContain("var(--island-error,");
  // 唯一允许的裸色是渐隐遮罩的 #000（遮罩锚点，非主题色，不参与配色包）。
  const colors = [...islandCss.matchAll(/#(?:[0-9a-fA-F]{3,8})\b|rgba?\([^)]*\)/g)].map(
    (m) => m[0],
  );
  for (const c of colors) {
    expect(c, `残留裸色 ${c}`).toBe("#000");
  }
  // 红色三处必须 color-mix 自锚点，不得写死。
  expect(islandCss).toContain("color-mix(in oklab, var(--island-error) 15%, transparent)");
  expect(islandCss).toContain("color-mix(in oklab, var(--island-error) 40%, transparent)");
});

test("island 全部装饰动画有 reduced-motion 降级（独立入口，主窗兜底覆盖不到）", () => {
  const blocks = [
    ...islandCss.matchAll(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/g),
  ];
  expect(blocks.length, "island.css 缺 reduced-motion 段").toBeGreaterThan(0);
  const body = blocks.map((m) => m[1]!).join("\n");
  expect(body).toContain("animation: none !important");
  // 覆盖天象 / 皮影戏道具 / 白泽待机 / 精灵 / 翻页过渡 / 功能反馈各类代表。
  for (const cls of [
    "world-gull",
    "world-bfly",
    "world-meteor",
    "world-fish",
    "wx-snowflake",
    "wx-raindrop",
    "play-pen",
    "play-telescope",
    "world-pet-idle",
    "world-pet-tail",
    "world-tree",
    "world-eyes",
    "dot",
    "track",
    "act-fail",
    "anim-next",
    "page-title",
    "world-jingwei-flight",
  ]) {
    expect(body, `reduced-motion 未覆盖 ${cls}`).toContain(`.${cls}`);
  }
});

test("Linear 纪律：四级表面阶梯 + 三级发丝描边，且映射进 Tailwind", () => {
  for (const n of ["0", "1", "2", "3"]) {
    expect(tokens, `缺 --surface-${n}`).toContain(`--surface-${n}:`);
  }
  for (const name of ["hairline", "hairline-strong", "hairline-tertiary"]) {
    expect(tokens, `缺 --${name}`).toContain(`--${name}:`);
    expect(tokens, `@theme 缺 --color-${name}`).toContain(`--color-${name}: var(--${name})`);
  }
  expect(tokens, "@theme 缺 --color-surface-3").toContain("--color-surface-3: var(--surface-3)");
  // 描边必须从 Appica 的 --border* 派生，不得引入新色值。
  expect(tokens).toContain("--hairline: var(--border)");
  expect(tokens).toContain("--hairline-strong: var(--border-strong)");
  // 三档底色都要有第 4 级，否则阶梯在 slate/linen 断层。
  for (const surface of ["ink", "slate", "linen"]) {
    const block =
      new RegExp(`html\\[data-surface="${surface}"\\]\\s*\\{([\\s\\S]*?)\\}`).exec(themeCss)?.[1] ??
      "";
    expect(block, `${surface} 档缺 surface-3`).toContain("--surface-3:");
  }
});

test("Linear 纪律：标题负字距覆盖 Tailwind 默认值，且新增档登记到 @theme", () => {
  // 必须写在 :root（未分层）才能压过 @layer theme 的默认 -.025em。
  expect(indexCss).toContain("--tracking-tight: -0.032em");
  expect(indexCss).toContain("--tracking-tighter: -0.04em");
  // 新增档用字面值登记（自引用 var() 会成环失效），且须与 :root 同步。
  expect(indexCss).toContain("--tracking-display: -0.03em");
  expect(indexCss).toContain("--tracking-eyebrow: 0.04em");
  // 字体已统一为系统字体栈（此前是 Plus Jakarta Sans）：拉丁字形跟随系统，
  // 中文与拉丁共用一套 x 高度，不再出现同行中英大小不齐。
  expect(indexCss).toContain('"Segoe UI Variable Text"');
  expect(indexCss).not.toContain("--font-plus-jakarta-sans");
});

test("Linear 纪律：壁纸按底色轴收敛，但浅色轴/壁纸结构/配色包三大资产保留", () => {
  // 深色轴收敛为极淡冷光（乘数 0.32），浅色轴收敛三成到 0.7；预览卡单独放大到 1.7 以便小尺寸辨识。
  expect(themeCss).toContain("--skin-strength: 0.7");
  expect(themeCss).toContain("--skin-strength: 0.32");
  const darkSkin =
    /html\[data-surface="ink"\],\s*html\[data-surface="slate"\]\s*\{([\s\S]*?)\}/.exec(
      themeCss,
    )?.[1] ?? "";
  expect(darkSkin, "深色档未覆盖壁纸强度").toContain("--skin-strength: 0.32");
  expect(themeCss).toContain("calc(0.28 * var(--skin-strength))");
  expect(themeCss).toContain("calc(0.18 * var(--skin-strength))");
  // 保护性断言：照搬 Linear「不做浅色 / 不要渐变 / 单一强调色」会删掉本项目资产，钉死防回潮。
  expect(themeCss, "暖白底轴被误删").toContain('html[data-surface="linen"]');
  expect(themeCss, "壁纸配方被误删").toContain("--skin-image:");
  for (const p of ["azure", "violet", "teal", "rose", "amber", "graphite"]) {
    expect(themeCss, `配色包 ${p} 被误删`).toContain(`html[data-pack="${p}"]`);
  }
});


test("前端设计技能：资产豁免条款与项目既有资产清单同时存在", () => {
  // 前端设计规则内置为按需加载技能（不每轮常驻 system prompt）。它禁止的
  // "AI 高频默认值"必须与本文件保护的既有资产 Explicitly 区分，否则 agent
  // 会拿反 slop 规则去删壁纸渐变 / 配色包 / eyebrow 字距 / soft 圆角档。
  const skill = read("../../bun/builtin-skills/frontend-design-craft/SKILL.md");
  expect(skill).toContain("name: frontend-design-craft");
  expect(skill, "缺资产豁免章节").toContain("项目资产豁免");
  for (const asset of [
    "--skin-image",
    "azure / violet / teal / rose / amber / graphite",
    'html[data-surface="linen"]',
    "--tracking-eyebrow",
    'html[data-style="soft"]',
  ]) {
    expect(skill, `豁免清单缺 ${asset}`).toContain(asset);
  }
});

test("主题预览卡：按预设自己的明暗渲染缩略图，不再一律继承当前主题", () => {
  // 回归根因：缩略图只带 pack 色相、不带明暗，导致「深色」卡在浅色界面下也是白底，
  // 8 张卡几乎一样。修复是数据驱动的 preview 字段 + CSS 明暗底色规则，二者缺一不可。
  const themeTs = read("../../shared/theme.ts");
  const picker = read("../components/theme-skin-picker.tsx");

  // 预设表：8 个预设都必须显式声明 preview，且明暗语义正确。
  // theme.ts 被 prettier 排成一行一字段，先折叠空白再做包含断言。
  const themeTsFlat = themeTs.replace(/\s+/g, " ");
  expect(themeTs).toContain('preview: "auto" | "light" | "dark"');
  expect(themeTsFlat, "跟随系统预设应跟随系统明暗").toContain(
    'id: "system", mode: "system", pack: "azure", surface: "default", style: "standard", preview: "auto"',
  );
  expect(themeTsFlat, "浅色预设应固定浅底").toContain(
    'id: "light", mode: "light", pack: "azure", surface: "default", style: "standard", preview: "light"',
  );
  expect(themeTsFlat, "深色预设应固定深底").toContain(
    'id: "dark", mode: "dark", pack: "azure", surface: "default", style: "standard", preview: "dark"',
  );
  // 五个彩色包必须全部固定深底，才能让半透明彩色光晕在小卡里辨认。
  for (const id of ["violet", "teal", "rose", "amber", "graphite"]) {
    expect(themeTs, `${id} 彩色预设未固定深底`).toMatch(
      new RegExp(`id: "${id}"[^}]*preview: "dark"`),
    );
  }

  // 组件必须把 preview 透传到缩略图 DOM，CSS 才有挂载点。
  expect(picker).toContain("data-preview-mode={preset.preview}");

  // CSS 必须提供深/浅两种底色，且缩略图壁纸强度独立于主画布放大。
  expect(themeCss).toContain('[data-skin-preview][data-preview-mode="dark"]');
  expect(themeCss).toContain('[data-skin-preview][data-preview-mode="light"]');
  const previewBlocks = [...themeCss.matchAll(/\[data-skin-preview\] \{([\s\S]*?)\n\}/g)];
  const previewBlock = previewBlocks[previewBlocks.length - 1]?.[1] ?? "";
  expect(previewBlock, "预览卡未放大壁纸强度").toContain("--skin-strength: 1.7");
  // auto 档不得覆盖底色（跟随当前主题），否则「跟随系统」名不副实。
  expect(themeCss).not.toContain('[data-preview-mode="auto"]');
});
