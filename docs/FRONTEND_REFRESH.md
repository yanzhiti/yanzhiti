# 前端统一重构设计计划（2026-12）

## 1. 设计目标与原则
- 产品定位：**仪器级 AI 工作台**，不是 SaaS 营销面板；信息密度高但节奏清晰。
- 层级靠 `--surface-0..3` + `--hairline*`，不堆阴影、不滥用渐变。
- 发丝线优先、语义色优先、每页一个主操作区；所有页面共享同一套壳层与动效节奏。
- 颜色全部复用 `tokens.css` / Appica 语义 token；仅新增从 `--primary` 派生的 `--ws-rsi-accent`。

## 2. Token 与字体
- 表面：`--surface-0/1/2/3`；描边：`--hairline` / `--hairline-strong`。
- 状态：`--state-success-*`、`--state-error-*`、`--state-loading-*`；工作区强调色新增 `--ws-rsi-accent`。
- 字体：系统栈（Segoe UI Variable Text 等），标题负字距 `--tracking-tight`；数值统一 `tabular-nums`。

## 3. 壳层布局概念

```text
┌────┬────────┬──────────────────────────────────────────────┐
│64  │176px   │ Header: 面包屑 + 全局状态/通知                  │
│rail│second  ├──────────────────────────────────────────────┤
│    │nav     │ Page Canvas                                   │
│32  │        │  ┌──────────── RSI Hero / Pipeline ─────────┐  │
│    │        │  ├──────────── KPI strip (6) ──────────────┤  │
│    │        │  ├── Control Center ──┬── Foundry Status ──┤  │
│    │        │  ├── History Timeline ┴── Safety/Model ────┤  │
│    │        │  └───────────────────────────────────────────┘  │
└────┴────────┴──────────────────────────────────────────────┘
```

## 4. 页面改造范围
- 全局：`tokens.css`（RSI 强调色）、`index.css`（统一 focus ring、页面进入、滚动条）、共享 `Card` 外观、壳层 `WorkspaceRail` / `WorkspaceNav` / `MainLayout` 头部。
- 自进化页（旗舰）：重写为「Hero + 六阶段流水线 + KPI 指标带 + 控制中心 / 只读 Foundry 状态双栏 + 活动时间线」。
- 所有内置页面通过共享壳层、卡片/控件与全局 token 刷新获得统一质感。

## 5. 自检
- `design-system-slop.test.ts` 通过。
- `rsi-foundry-status-panel.test.tsx`、`workspace-icons.test.ts`、`workspace-nav.test.tsx`、设置页测试通过。
- 重建 canary 并截图检查 1440 桌面窗口。
