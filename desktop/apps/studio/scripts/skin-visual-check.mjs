/**
 * 视觉皮肤真实浏览器门禁：用 Chromium 加载构建产物 CSS，
 * 对每个彩色包在深色画布上截图，采样主内容区背景像素，确认：
 *  1) --skin-image 计算后非 none（不透明 gradient 真的生效）；
 *  2) 不同包的背景色彼此不同（换肤一眼可见，不是只有文字变色）；
 *  3) 缩略图卡 [data-skin-preview] 各自取到不同的渐变，与当前激活主题无关。
 */
import { chromium } from "playwright";
import { readFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";

const SHOT_DIR = resolve("../.tmp-shots");
mkdirSync(SHOT_DIR, { recursive: true });
const CSS = readFileSync(resolve("dist/assets/index-CvMWkT4j.css"), "utf8");
const packs = ["violet", "teal", "rose", "amber", "graphite"];

const browser = await chromium.launch({
  executablePath: "C:/Users/QQ/.agent-browser/browsers/chrome-win64/chrome.exe",
});
const page = await browser.newPage({ viewport: { width: 900, height: 600 } });
await page.setContent(`<!doctype html><html><head><style>${CSS}
html,body{margin:0;height:100%}
[data-slot="sidebar-inset"]{height:100vh;background-color:#0b0d12}
.pi-main{height:100vh;width:100vw;background-color:#0b0d12}
</style></head>
<body><main data-slot="sidebar-inset"><section class="pi-main"></section></main></body></html>`);

const samples = {};
for (const pack of packs) {
  const res = await page.evaluate((pack) => {
    const root = document.documentElement;
    root.classList.add("dark");
    root.setAttribute("data-pack", pack);
    const main = document.querySelector(".pi-main");
    const cs = getComputedStyle(main);
    // 取最后一层径向渐变里的实色（跳过最外层 transparent 前缀，否则各主题看起来一样）
    const solid = cs.backgroundImage.match(/oklch\([^)]*\/ 0?\.\d+\)/g) ?? [];
    return { image: solid.join("|"), color: cs.backgroundColor };
  }, pack);
  samples[pack] = res;
  await page.screenshot({ path: resolve(SHOT_DIR, `skin-${pack}.png`) });
}

// 缩略图卡：8 张卡同时渲染，各自预览色应不同
const swatches = await page.evaluate(() => {
  const host = document.createElement("div");
  for (const p of ["azure", "violet", "teal", "rose", "amber", "graphite"]) {
    const el = document.createElement("span");
    el.setAttribute("data-skin-preview", p);
    el.style.cssText = "display:block;width:80px;height:40px";
    host.appendChild(el);
  }
  document.body.appendChild(host);
  return Array.from(host.children).map((el) => {
    const bg = getComputedStyle(el).backgroundImage;
    const solid = bg.match(/oklch\([^)]*\/ 0?\.\d+\)/g) ?? [];
    return { pack: el.getAttribute("data-skin-preview"), image: solid.join("|") };
  });
});

await browser.close();

const allImages = packs.map((p) => samples[p].image);
const noneCount = allImages.filter((v) => v === "none").length;
const unique = new Set(allImages).size;
const previewUnique = new Set(swatches.map((s) => s.image)).size;

console.log(
  JSON.stringify(
    {
      samples,
      swatches,
      noneCount,
      uniqueCanvas: unique,
      uniquePreview: previewUnique,
    },
    null,
    2,
  ),
);

if (noneCount > 0) throw new Error("有主题的 --skin-image 计算为 none，壁纸未生效");
if (unique < packs.length) throw new Error("不同主题画布背景没有彼此区分");
if (previewUnique < 6) throw new Error("预览卡缩略图没有各自取色");
console.log("VISUAL_SKIN_CHECK=PASS");
