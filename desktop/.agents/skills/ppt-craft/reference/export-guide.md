# PPTX 导出指南

所有页审查通过后，把 HTML 幻灯片导出为 `answer.pptx`。
方案：playwright 逐页截图 → pptxgenjs 组装 PPTX（每页 PNG 作为全页图，
视觉 100% 还原审查时看到的效果）。

## 准备依赖

在工作区执行（二选一，bun 更快）：

```bash
bun add playwright pptxgenjs
# 或
npm install playwright pptxgenjs
```

如果 chromium 浏览器没装过（playwright 报「Executable doesn't exist」）：

```bash
bunx playwright install chromium
# 或
npx playwright install chromium
```

> 应用本身依赖 playwright 驱动 browser_control，chromium 大概率已存在。
> 脚本会先尝试复用，失败再提示安装。

## 导出脚本

把下面的脚本写到工作区 `export-pptx.mjs`，然后 `bun export-pptx.mjs`（或 `node export-pptx.mjs`）运行。
脚本读 `task.json`（页数/比例），自动截图 `slides/` 下所有页并组装 `answer.pptx`：

```js
import { readFileSync, readdirSync, existsSync, mkdirSync } from "fs";
import { join, basename } from "path";
import { pathToFileURL } from "url";

const ROOT = process.cwd();
const QA = join(ROOT, "qa");
if (!existsSync(QA)) mkdirSync(QA, { recursive: true });

// 1. 读任务契约
const task = JSON.parse(readFileSync(join(ROOT, "task.json"), "utf8"));
const W = task.aspect_ratio === "4:3" ? 960 : 1280;
const H = 720;

// 2. 收集幻灯片（按编号排序）
const slides = readdirSync(join(ROOT, "slides"))
  .filter((f) => /^slide\d+\.html$/.test(f))
  .sort();
if (slides.length === 0) {
  console.error("slides/ 下没有 slideNN.html，先写幻灯片再导出。");
  process.exit(1);
}
console.log(`找到 ${slides.length} 页：${slides.join(", ")}`);

// 3. playwright 逐页截图
const { chromium } = await import("playwright");
let browser;
try {
  browser = await chromium.launch();
} catch {
  // chromium 未下载（网络慢等）时回退系统浏览器（Windows: Edge / macOS: Chrome）
  console.log("内置 chromium 不可用，尝试系统浏览器...");
  browser = await chromium.launch({ channel: "msedge" });
}
const page = await browser.newPage({ viewport: { width: W, height: H } });
const pngs = [];
for (const f of slides) {
  const url = pathToFileURL(join(ROOT, "slides", f)).href;
  await page.goto(url, { waitUntil: "networkidle" });
  await page.waitForTimeout(300); // 等字体/图片渲染稳
  const out = join(QA, f.replace(".html", ".png"));
  await page.screenshot({ path: out, clip: { x: 0, y: 0, width: W, height: H } });
  pngs.push(out);
  console.log(`截图完成：${f} -> ${basename(out)}`);
}
await browser.close();

// 4. pptxgenjs 组装 PPTX
const PptxGenJS = (await import("pptxgenjs")).default;
const pptx = new PptxGenJS();
pptx.defineLayout({ name: "WIDE", width: W / 96, height: H / 96 });
pptx.layout = "WIDE";
for (const png of pngs) {
  const s = pptx.addSlide();
  s.addImage({ path: png, x: 0, y: 0, w: W / 96, h: H / 96 });
}
const out = join(ROOT, "answer.pptx");
await pptx.writeFile({ fileName: out });
console.log(`导出完成：${out}（${pngs.length} 页）`);
```

## 运行与核验

```bash
bun export-pptx.mjs
```

成功标志：工作区出现 `answer.pptx`，`qa/` 下每页都有对应 PNG。
最后做一次交付前核验：

1. `answer.pptx` 存在且大小 > 0。
2. `qa/` 里 PNG 数量 = `task.json` 的 `slides` 数量。
3. 抽看最后一张 qa PNG，确认与审查时看到的一致。
4. 用 `list_dir` 确认 `slides/` 源文件齐全（交付物包含 HTML 源）。

## 常见问题

| 症状                                  | 原因                           | 修法                                                                                                  |
| ------------------------------------- | ------------------------------ | ----------------------------------------------------------------------------------------------------- |
| `Cannot find package 'playwright'`    | 依赖没装                       | 工作区跑 `bun add playwright pptxgenjs`                                                               |
| `Executable doesn't exist` 且下载极慢 | chromium 未下载，网络受限      | 脚本已内置回退：自动改用系统 Edge（`channel: "msedge"`）；也可手动 `bunx playwright install chromium` |
| 截图空白 / 字体不对                   | 字体没渲染完 / 缺中文字体      | 脚本已加 300ms 等待；仍空白则加到 800ms                                                               |
| 图片位置裂图                          | HTML 里用了远程 URL            | 改成本地 assets/ 相对路径再导出                                                                       |
| PPTX 打开后页边有白边                 | 截图尺寸与布局不一致           | 核对 task.json 比例与 body 尺寸                                                                       |
| pptxgenjs 报 `writeFile` 失败         | answer.pptx 被 PowerPoint 占用 | 关掉已打开的文件再重跑                                                                                |

## 降级方案（装不了依赖时）

如果环境无法安装 playwright/pptxgenjs（离线等），两个退路：

1. **HTML 放映包**：把 `slides/` + `assets/` 打成 zip 交付，附一个 `index.html`
   （按页码 iframe 串联，键盘翻页）。用户浏览器全屏即可放映。
2. **截图手动组装**：审查时用 `browser_control` 截的图如果落了盘（qa/），
   直接把 PNG 按序发给用户，或指导用户用 PowerPoint「插入图片→每页一张」。

降级交付时必须告知用户：这是降级方案，装好依赖后可重导为标准 PPTX。
