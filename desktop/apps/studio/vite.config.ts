import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "path";

import tsconfig from "./tsconfig.json";
import { electrobunViteAliases } from "./.hutch/devkit/api/config/electrobun-vite";

// 从 tsconfig.paths 派生 Vite 别名。electrobun 的路径必须排除：它们是精确匹配
// （如 "electrobun/view"），用字符串前缀别名会让 "electrobun" 错误拦截所有子路径。
// electrobun 的别名由 electrobunViteAliases 用 RegExp 锚定（^...$）提供。
const pathAliases = Object.entries(tsconfig.compilerOptions.paths)
  .filter(([key]) => !key.startsWith("electrobun"))
  .map(([key, value]) => ({
    find: key.replace("/*", ""),
    replacement: path.resolve(__dirname, value[0]!.replace("./", "").replace("/*", "")),
  }));

export default defineConfig({
  plugins: [react(), tailwindcss()],
  root: "src/mainview",
  // 相对基址：产物既可能被 Electrobun 用 `views://mainview/index.html` 直接加载，
  // 也可能被放在子路径下托管。绝对 `/assets/...` 只有在站点根目录下才对，子路径下必然 404。
  base: "./",
  resolve: {
    alias: [
      // electrobun SDK 别名必须放最前且用精确匹配（^...$），避免被其他前缀别名拦截
      ...electrobunViteAliases(path.resolve(__dirname, ".hutch/devkit")),
      ...pathAliases,
    ],
  },
  build: {
    outDir: "../../dist",
    emptyOutDir: true,
    rolldownOptions: {
      // 四个 HTML 入口共用同一套 assets：主界面 + 灵动岛 + 宠物窗（独立 BrowserWindow）
      // + 挂载拖拽覆盖窗（拖出销毁的 ghost 跟随窗）。
      input: {
        index: path.resolve(__dirname, "src/mainview/index.html"),
        island: path.resolve(__dirname, "src/mainview/island.html"),
        pet: path.resolve(__dirname, "src/mainview/pet.html"),
        mountDrag: path.resolve(__dirname, "src/mainview/mount-drag.html"),
      },
      external: ["sharp", "@napi-rs/canvas"],
      output: {
        // 打包路径必须守住 100 字符：Electrobun 的自解包器是 Zig std.tar，条目名一超过
        // 100 字符 tar 写入器就改用 GNU long-name（typeflag 'L'）记录，而它读不了这种条目，
        // 直接 error.TarUnsupportedFileType 中断安装（issue #2 的 win11 装不上）。
        // 打包后前缀 YANZHITIDESK-canary/Resources/app/views/mainview/assets/ 已占 54 字符，
        // 而 @fontsource 的字体名本身长 50–55（plus-jakarta-sans-latin-ext-wght-normal-XXXXXXXX.woff2），
        // 叠起来 104–109 必然越界 —— 实测 v0.0.7-canary.0 里超限的正好只有这 3 个字体。
        // 收敛成 assets/fonts/<hash>.<ext> 后完整路径约 73 字符，留足余量。
        assetFileNames: (asset) => {
          const name = asset.names?.[0] ?? "";
          return /\.(woff2?|ttf|otf|eot)$/i.test(name)
            ? "assets/fonts/[hash][extname]"
            : "assets/[name]-[hash][extname]";
        },
      },
    },
  },
  server: {
    // 不用 Vite 默认 5173：本机常有其他项目（含非 Node 服务）抢注该端口，而主进程
    // （src/bun/index.ts 的 DEV_SERVER_PORT）靠探测端口决定 webview 加载谁 ——
    // 端口被别人占走时整个界面会指向别人的应用。改端口须两处同步。
    port: 5199,
    strictPort: true,
    // 必须显式绑 IPv4 回环：默认 host "localhost" 在 Node ≥17 下只监听 [::1]（IPv6），
    // 而主进程 Bun 的 fetch("http://localhost:…") 走 IPv4 127.0.0.1 —— 地址族错开，
    // 探测永远连不上自己的 dev server，HMR 一次都不会生效（详见 src/bun/index.ts 注释）。
    host: "127.0.0.1",
  },
});
