---
name: holehe
description: "当用户希望查询某个邮箱在哪些网站注册过账号时，使用本 skill。通过被动探测公开的'忘记密码/注册'接口判断邮箱是否已注册，不尝试登录、不发送密码。适合 OSINT、账号审计、数字足迹梳理。需用户明确授权后再执行。"
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🔍"
    requires: {}
---

# Holehe — 邮箱关联账号侦察

通过被动探测公开的"忘记密码 / 注册检查"接口，判断一个邮箱在哪些网站注册过账号。灵感来源：[megadose/holehe](https://github.com/megadose/holehe)（1.4 万 Star）。

## 关键性质

- **被动**：只读公开接口，不尝试登录、不发送密码、不爆破
- **无外部依赖**：仅用 Python 标准库（urllib + ThreadPoolExecutor）
- **并发**：默认 12 线程并发探测
- **保守判定**：响应无法判定时返回 `unknown`，不臆断

---

## 何时使用

- "查一下这个邮箱在哪些平台注册过"
- "帮我梳理这个邮箱的数字足迹"
- 账号安全审计 / OSINT 调查

### 必须先确认

- **用户明确授权**才能执行（涉及目标邮箱隐私）
- 仅查询用户自己的邮箱或已获同意的邮箱
- 不得用于跟踪他人未经同意

### 不应使用

- 查手机号 / 实名信息（本 skill 只查邮箱）
- 尝试登录或获取密码（本 skill 不做）
- 批量爬取（合规与速率限制）

---

## 用法

用 shell 工具执行：

```bash
python src/yanzhiti/agents/skills/holehe-zh/scripts/holehe.py check --email user@example.com
```

JSON 输出（便于解析）：

```bash
python src/yanzhiti/agents/skills/holehe-zh/scripts/holehe.py check --email user@example.com --json
```

自定义超时与并发：

```bash
python src/yanzhiti/agents/skills/holehe-zh/scripts/holehe.py check --email user@example.com --timeout 10 --workers 16
```

---

## 输出说明

每个站点返回三态：

| registered | 含义 |
|------------|------|
| `yes` | 接口表明该邮箱已注册 |
| `no` | 接口表明该邮箱未注册 |
| `unknown` | 响应无法判定（需人工或站点变更） |

汇总包含 `registered_count` / `not_registered_count` / `unknown_count` 与已注册站点列表。

---

## 已内置站点

GitHub、GitLab、Spotify、Twitter、Pinterest、Duolingo、Instagram、Twitch、Reddit、LinkedIn、Dropbox、Adobe、Notion、Discord、Slack、Medium、Strava、Goodreads、about.me、Samsung、Ubisoft 等（约 21 个，可扩展）。

### 扩展

在 `scripts/holehe.py` 中新增 `check_<site>(email, timeout)` 函数并加入 `CHECKERS` 列表即可。检查器应：
1. 调用 `_post_json` 或 `_get` 探测公开端点
2. 用 `_mark_exists` / `_mark_not_exists` 做保守文本判定
3. 无法判定时返回 `CheckResult(site, "unknown", ...)`

---

## 合规与安全

- 本 skill 是 OSINT 工具，等同于 holehe 开源项目，**不绕过认证、不获取密码**
- 执行前应告知用户：部分站点可能记录"忘记密码"请求 IP
- 探测会从本机发出 HTTP 请求，注意网络环境与隐私
- 衍智体 `intent_guard` 会扫描密钥与副作用；本 skill 不涉及密钥
- 禁止用于未经同意的他人邮箱跟踪

---

## 注意

- 站点接口可能随时变更，检查器会随时间失效（返回 `unknown`）
- 部分站点有速率限制 / CAPTCHA，可能返回 `unknown`
- 结果仅供参考，不作为账号归属的法律证据
- 默认 User-Agent 标识为 `YanZhiTi-holehe/1.0`