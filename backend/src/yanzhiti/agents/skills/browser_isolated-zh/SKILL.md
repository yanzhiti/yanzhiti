---
name: browser_isolated
description: "当希望让某个 agent 在独立、隔离的浏览器空间中工作，不抢用户标签页、不移动鼠标、不暴露用户登录态给其他 agent 时，使用本 skill。核心参数：agent_id（按 agent 隔离 user_data_dir）与 background=true（强制后台 headless）。适合多 agent 并行各自浏览器会话、或 agent 后台执行抓取/填报而用户继续使用自己的浏览器。"
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🪟"
    requires: {}
---

# 浏览器隔离空间（ego-lite 风格）

本 skill 让每个 agent 拥有**独立的浏览器隔离空间**：

- 独立的 `user_data_dir`：`{workspace}/browser/agents/{agent_id}/user_data`
- 独立的 Cookie / localStorage / 登录态 / 扩展
- 可在后台 headless 执行，**不抢用户标签页、不移动鼠标、不打断用户工作**
- 多个 agent 可并行各自浏览器会话，互不干扰

灵感来源：[citrolabs/ego-lite](https://github.com/citrolabs/ego-lite) —— 为每个 Agent 分配隔离空间，继承 Chrome 登录状态，Agent 在后台执行，用户继续使用自己的标签页。

---

## 何时使用

- "让 agent A 和 agent B 各自开浏览器，互不干扰"
- "agent 在后台帮我抓取/填报，别抢我当前窗口"
- "给这个 agent 一个独立登录态，不要用我的主浏览器 cookie"
- "多个 agent 并行处理不同网站任务"

以下情况**不要**用本 skill：

- 只想让 agent 用共享浏览器 → 直接 `browser_use` 不传 `agent_id`
- 想连接用户已打开的 Chrome → 用 `browser_cdp` skill
- 想让窗口可见给用户看 → 用 `browser_visible` skill

---

## 场景一：后台隔离会话（最常用）

agent 在独立空间、后台 headless 执行，用户完全无感：

```json
{"action": "start", "agent_id": "researcher-01", "background": true}
```

随后正常使用 `open` / `snapshot` / `click` / `type`，**每次调用都带上相同的 `agent_id`** 以确保操作落到该 agent 的隔离会话：

```json
{"action": "open", "url": "https://example.com", "agent_id": "researcher-01"}
```

```json
{"action": "snapshot", "agent_id": "researcher-01"}
```

---

## 场景二：多 agent 并行

不同 agent_id 各自独立 profile，可同时运行：

```json
{"action": "start", "agent_id": "fetcher-a", "background": true}
```

```json
{"action": "start", "agent_id": "fetcher-b", "background": true}
```

两个会话的 cookie / 登录态完全隔离，互不覆盖。

---

## 场景三：继承用户登录态到隔离空间

若希望隔离空间**继承**用户主 Chrome 的登录态，先用 `browser_cdp` 的 `connect_cdp` 连接用户浏览器导出 cookie，再在隔离会话中用 `cookies_set` 注入：

```json
{"action": "cookies_get", "url": "https://target-site.com"}
```

```json
{"action": "cookies_set", "agent_id": "researcher-01", "fields_json": "<上一步的 cookie 数组>"}
```

> 注意：直接复制用户 cookie 到 agent 隔离空间属于敏感操作，应先征得用户同意。

---

## 停止隔离会话

```json
{"action": "stop", "agent_id": "researcher-01"}
```

`stop` 只关闭该 agent 的浏览器实例与连接，不影响其他 agent 或用户主浏览器。

---

## 与其他 browser skill 的分工

| Skill | 关键参数 | 场景 |
|-------|----------|------|
| **browser_isolated** | `agent_id`, `background` | per-agent 隔离 + 后台不打扰 |
| **browser_cdp** | `cdp_port`, `connect_cdp` | 连接/共享/指定 CDP 端口 |
| **browser_visible** | `headed=true` | 让窗口可见给用户 |

三者可组合：例如 `agent_id="x"` + `headed=true` 让某 agent 有独立可见窗口。

---

## 注意

- `agent_id` 会做文件名安全化（非 `A-Za-z0-9._-` 字符替换为 `_`），建议用简洁英文标识
- 同一 `(workspace, agent_id)` 同时只能运行一个浏览器实例；切换浏览器类型需先 `stop`
- `background=true` 等价于强制 `headed=false`，优先级高于显式 `headed=true`
- per-agent 浏览器在应用关闭时会被 `stop_all_browsers` 一并清理，不会残留僵尸进程
- 隔离 profile 目录在 `{workspace}/browser/agents/{agent_id}/` 下，删除该目录即清空该 agent 的浏览器数据