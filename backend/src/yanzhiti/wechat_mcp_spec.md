# WeChat MCP Server 行为规范文档

## 版本信息
- 文档版本：V 1.0
- 编写日期：2026-07-01
- 架构核心：fastmcp + wxauto + MCP 协议

## 1. 功能概述

### 1.1 系统目标
构建一个基于 MCP (Model Context Protocol) 标准的微信消息发送服务端，通过 fastmcp 库暴露标准化工具接口，底层使用 wxauto 进行微信 UI 自动化操作。

### 1.2 核心特性
- **标准化接口**：通过 MCP 协议暴露工具，支持强类型校验
- **确定性执行**：纯代码自动化，不依赖 AI 生成鼠标/键盘操作
- **零封号风险**：基于合法的 Windows UI Automation API
- **本地离线运行**：完全本地化，保护数据隐私

## 2. 功能需求

### Feature: 微信文本消息发送

#### Scenario 1: 正常发送消息给联系人
**Given**:
- PC 微信客户端已登录并运行
- 微信窗口未被最小化到系统托盘

**When**:
- MCP Client 调用 `send_wechat_message` 工具
- 参数: `contact="张三"`, `message="明天开会"`

**Then**:
- wxauto 成功定位到联系人 "张三"
- 消息 "明天开会" 成功发送
- 返回结果: `"成功：消息已发送给 [张三]，内容为：明天开会"`

#### Scenario 2: 发送消息给群聊
**Given**:
- PC 微信客户端已登录并运行

**When**:
- MCP Client 调用 `send_wechat_message` 工具
- 参数: `contact="项目组"`, `message="项目进度更新"`

**Then**:
- wxauto 成功定位到群聊 "项目组"
- 消息 "项目进度更新" 成功发送
- 返回结果: `"成功：消息已发送给 [项目组]，内容为：项目进度更新"`

#### Scenario 3: 获取当前登录账号
**Given**:
- PC 微信客户端已登录

**When**:
- MCP Client 调用 `get_current_wechat_user` 工具

**Then**:
- 返回当前登录账号的微信昵称
- 返回格式: `"当前登录账号: {nickname}"`

## 3. 边界测试

### Boundary Case 1: 微信未运行
**Given**: PC 微信客户端未运行
**When**: 调用任何工具
**Then**: 返回错误信息 `"失败：微信客户端未运行，请先启动微信"`

### Boundary Case 2: 微信窗口被最小化
**Given**: 微信窗口被最小化到系统托盘
**When**: 调用发送消息工具
**Then**:
- wxauto 尝试激活微信窗口
- 若成功激活，继续执行发送
- 若激活失败，返回错误信息 `"失败：无法激活微信窗口"`

### Boundary Case 3: 联系人不存在
**Given**: 微信已运行
**When**: 调用 `send_wechat_message(contact="不存在的人", message="测试")`
**Then**: 返回错误信息 `"失败：找不到联系人 [不存在的人]"`

### Boundary Case 4: 空参数
**Given**: 微信已运行
**When**: 调用 `send_wechat_message(contact="", message="")`
**Then**: 返回错误信息 `"失败：参数不完整，联系人或消息内容为空"`

## 4. 异常处理

### Error Case 1: UI 操作超时
**When**: wxauto 在定位联系人或发送消息时超时（超过 10 秒）
**Then**: 返回错误信息 `"失败：操作超时，请检查微信窗口状态"`

### Error Case 2: wxauto 初始化失败
**When**: wxauto 无法初始化微信实例
**Then**: 返回错误信息 `"失败：无法初始化微信自动化实例"`

### Error Case 3: 微信 UI 结构变更
**When**: 微信客户端更新导致 UI 结构变更，wxauto 无法定位元素
**Then**: 返回错误信息 `"失败：无法定位 UI 元素，可能是微信版本更新导致"`

## 5. 性能要求

- **单次发送延迟**: <= 3 秒（从调用工具到消息发送成功）
- **并发支持**: 不支持并发调用，必须串行执行
- **限流机制**: 每分钟最多发送 10 条消息，防止触发微信风控

## 6. 限流与风控

### Rate Limiting
- 工具内部实现简单的限流机制
- 记录最近发送的时间戳列表
- 若 1 分钟内发送超过 10 条，返回 `"失败：发送频率过高，请稍后再试"`

### 风控策略
- 不支持发送相同内容的重复消息
- 不支持短时间内发送给大量不同联系人
- 建议用户在 Agent 层面增加人工确认机制

## 7. 技术实现约束

### 依赖要求
- Python >= 3.10
- fastmcp >= 0.1.0
- wxauto >= 3.9.0
- Windows 10/11 操作系统

### 运行环境
- 微信 PC 客户端必须保持登录状态
- 微信窗口不能被其他窗口完全遮挡
- 建议在发送前自动激活微信窗口（调用 `wx.Activate()`）

## 8. MCP 工具定义

### Tool 1: send_wechat_message

```json
{
  "name": "send_wechat_message",
  "description": "发送微信文本消息给指定的联系人或群聊",
  "inputSchema": {
    "type": "object",
    "properties": {
      "contact": {
        "type": "string",
        "description": "联系人的微信昵称、备注名或群聊名称。必须准确匹配。"
      },
      "message": {
        "type": "string",
        "description": "要发送的具体文本内容"
      }
    },
    "required": ["contact", "message"]
  }
}
```

### Tool 2: get_current_wechat_user

```json
{
  "name": "get_current_wechat_user",
  "description": "获取当前登录的微信账号名称，用于确认环境",
  "inputSchema": {
    "type": "object",
    "properties": {},
    "required": []
  }
}
```

## 9. 数据流设计

```
[MCP Client (AI Agent)]
        │
        │ 调用工具 (JSON Schema 校验)
        ▼
[fastmcp Server Layer]
        │
        │ 参数提取与校验
        │ 限流检查
        ▼
[wxauto 执行引擎]
        │
        │ 1. 激活微信窗口 (wx.Activate())
        │ 2. 搜索联系人 (wx.Search())
        │ 3. 进入聊天窗口
        │ 4. 发送消息 (wx.SendMsg())
        ▼
[PC 微信客户端]
        │
        ▼
[返回结果给 MCP Client]
```

## 10. 测试验收标准

### 单元测试
- 测试 wxauto 基础功能（初始化、搜索、发送）
- 测试限流机制
- 测试异常处理逻辑

### 集成测试
- 测试完整的 MCP Server 启动流程
- 测试 MCP Client 调用工具的完整链路
- 测试各种边界和异常情况

### 系统测试
- 在真实微信环境下测试发送功能
- 测试不同类型的联系人（好友、群聊）
- 测试长时间运行的稳定性

---

**文档结语**:
本规范严格遵循 TDD 方法论，作为后续编写测试用例和实现代码的唯一真实来源（Single Source of Truth）。所有实现必须通过规范的测试验收，才能进入下一阶段。