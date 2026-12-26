# 行为规范：右上角自绘窗口控制按钮（WindowControls）

## 背景

应用使用 hiddenInset 无框窗口：

- **Windows**：没有系统标题栏按钮，必须由前端自绘右上角三键（最小化 / 最大化-还原 / 关闭）。
- **macOS**：系统在左上角自带 traffic lights（关闭 / 最小化 / 最大化），右上角再出现一套自绘按钮属于重复冗余。
- **Linux**：同样没有系统按钮，保留自绘三键。

## 行为规范

| 平台 | 右上角自绘三键 | 判定依据 |
| --- | --- | --- |
| macOS | **不渲染**（组件返回 null，不挂轮询、不占布局） | webview 内 `process.platform` 不可用，用 `navigator.userAgent` 判定（`/Mac\|iPhone\|iPad/`，与 session-sidebar.tsx 惯例一致） |
| Windows | 渲染（现状不变） | 同上，非 Mac 即渲染 |
| 其他 / 未知 | 渲染（现状不变） | 同上 |

## 约束

1. 平台判定在**组件渲染时**执行（而非模块加载时），保证测试可通过替换 userAgent 验证两条分支。
2. macOS 分支不得启动 `windowState` 轮询定时器（无谓的 RPC 开销）。
3. Windows / Linux 分支行为零变化：按钮数量、尺寸、动作、图标状态同步逻辑保持不变。
4. 主进程 `window-controls.ts`（RPC 侧）不动 —— Windows 前端按钮与启动默认最大化仍依赖它。

## 验收

- macOS UA 下渲染结果不含任何按钮元素。
- Windows / 未知 UA 下渲染 3 个按钮（最小化、最大化-还原、关闭）。
- 既有相关测试（main-layout、dialog-padding 等）全部通过，无静默退化。
