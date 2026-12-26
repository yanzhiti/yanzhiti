# UX 审计自主实践（固化进自进化引擎）

把"前端体验巡检 → 检测 → 修复"的方法论固化为 `auto_evolve.engine` 的一项**可调度能力**，
让引擎（或 RSI 循环、或 CI）能自主完成"用户反馈的滚动条缺失/遮挡/横向溢出"这类问题。

## 它做什么

1. 确保 `console` 开发服务器在线（不可达时按 `manage_server` 自起/自关 vite）。
2. 运行 `console/ux_audit.mjs`（Playwright）遍历全部业务路由，在多视口下检测三类体验缺陷：
   - `horizontal-overflow`：内容宽于视口但根节点 `overflow:hidden` → 无横向滚动、被裁切。
   - `clipped-no-scroll`：元素底部超出视口却找不到可滚动祖先 → 无滚动条、内容被切。
   - `fixed-overlay`：`position:fixed` 大块压在视口中心 → 遮挡正文（已排除 antd 蒙层/弹窗 portal 误报）。
3. 对**已验证安全**的修复模式直接应用（幂等，回归可自愈）；对未知问题产出**修复候选**落盘，
   供引擎热替换机制/人工采纳（与引擎"只产候选、不直接热替换"安全契约一致）。
4. 把本轮健康度写入 `engine/data/ux_audit_runs.jsonl`，并作为 D1 反馈回灌飞轮。

## 接入点（在编排器内）

- `engine.run_ux_audit_practice(apply_fixes=True) -> dict`：跑一轮，返回摘要。
- `engine.flywheel_snapshot()["ux_audit"]`：前端 UX 健康度，进 console 仪表盘。
- 复用 `engine.feedback` / `engine.errors`，与失败自愈、技能提炼闭环互通。

## 怎么跑

```bash
# 独立运行（自起/自关 vite，产出候选并写日志）
python -m auto_evolve.engine.ux_audit_practice

# 由引擎调用
python -c "from auto_evolve.engine.orchestrator import get_engine; \
           print(get_engine().run_ux_audit_practice())"
```

环境变量：`YZT_CONSOLE_DIR`（前端根）、`NODE_BIN`、`YZT_DEV_URL`、`YZT_UX_VIEWPORTS`
（默认 `1440x900,1280x720,1024x768,390x844`）、`YZT_ENGINE_DATA`（日志目录）。

## 扩展修复知识（关键）

新增"已验证安全"的自动修复，编辑 `ux_audit_practice.py` 的 `KNOWN_FIXES`：

```python
KNOWN_FIXES = {
    "/your-route": [{
        "file": "src/pages/YourPage/index.module.less",
        "old": "  height: 100vh;\n  background: #fff;",   # 精确字符串
        "new": "  height: 100%;\n  min-height: 0;\n  background: #fff;",
        "desc": "为什么这样修（给人/RSI 看）",
    }],
}
```

约定：

- `old` 必须是文件内**唯一**的精确片段，避免误改；已不存在则跳过（幂等）。
- 直接自动修复**只放人工验证过的模式**；其余一律走候选（`_suggest_fix` 给出通用方法论建议）。
- 数据驱动的长列表/表格溢出需在**真实后端有数据**时才能复现；建议连后端跑本实践覆盖。

## 与之前人工修复的对应

- 真问题 `/code-graph` 页面根 `height:100vh` 嵌在 `100vh−头部` 容器内致底部裁切 → 已固化为
  `KNOWN_FIXES["/code-graph"]`，回归时自动自愈。
- 检测脚本本身已排除两类误报：antd 弹窗蒙层常驻 DOM、`position:fixed` 的 SVG 交互画布。
