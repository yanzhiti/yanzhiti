# EvoAgent Observability 模块规范

## 1. 模块概述

Observability 模块为 EvoAgent 提供 OpenTelemetry 兼容的追踪能力，包括：
- Trace: 完整的用户请求链路
- Span: 细粒度操作记录（LLM 调用、工具执行、进化操作）
- Score: 评估指标（质量门结果、用户反馈、自动评分）
- Prompt Management: Prompt 版本管理与 A/B 测试
- Exporter: 多种导出后端支持

## 2. 数据模型规范

### 2.1 SpanType 枚举
定义 span 的类型，支持: LLM, TOOL, AGENT, EVOLUTION, QUALITY_GATE, MEMORY, CUSTOM

### 2.2 SpanStatus 枚举  
定义 span 的状态，支持: OK, ERROR, CANCELLED

### 2.3 SpanEvent
- name: 事件名称
- timestamp: 事件时间
- attributes: 事件属性

### 2.4 Span
- id: 唯一标识（UUID）
- trace_id: 所属 trace 的 ID
- parent_span_id: 父 span ID（可选）
- name: span 名称
- span_type: span 类型
- start_time: 开始时间
- end_time: 结束时间（可选）
- status: 状态
- input_data: 输入数据
- output_data: 输出数据
- metadata: 元数据
- events: 事件列表
- error_message: 错误信息
- attributes: 自定义属性
- model_name: LLM 模型名称（可选）
- token_count: token 数量（可选）
- cost: 费用（可选）
- duration_ms: 持续时间（只读属性）

### 2.5 Score
- id: 唯一标识（UUID）
- trace_id: 所属 trace 的 ID
- span_id: 关联 span ID（可选）
- name: 评分名称
- value: 分值
- comment: 备注
- created_at: 创建时间
- source: 来源（auto, user, llm_judge）

### 2.6 Trace
- id: 唯一标识（UUID）
- name: trace 名称
- start_time: 开始时间
- end_time: 结束时间（可选）
- metadata: 元数据
- tags: 标签列表
- user_id: 用户 ID（可选）
- session_id: 会话 ID（可选）

## 3. EvoTracer 行为规范

### 3.1 start_trace(name, metadata, user_id, session_id) -> Trace
- 创建新的 trace 并返回
- 记录开始时间
- 将 trace 存储到内部存储

### 3.2 start_span(trace_id, name, span_type, parent_span_id, input_data) -> Span
- 创建新的 span 并返回
- 自动关联到指定的 trace
- 记录开始时间
- 支持上下文管理器和异步上下文管理器

### 3.3 end_span(span_id, output_data, status, error_message) -> None
- 结束指定的 span
- 记录结束时间
- 更新输出数据、状态和错误信息

### 3.4 add_event(span_id, event_name, attributes) -> None
- 向指定的 span 添加事件
- 记录事件时间和属性

### 3.5 add_score(trace_id, name, value, comment, source) -> Score
- 为指定的 trace 添加评分
- 返回创建的 Score 对象

### 3.6 get_trace(trace_id) -> Trace
- 根据 ID 获取 trace
- 如果不存在抛出 ValueError

### 3.7 get_spans(trace_id) -> list[Span]
- 获取指定 trace 下的所有 spans
- 按开始时间排序

### 3.8 get_scores(trace_id) -> list[Score]
- 获取指定 trace 下的所有 scores
- 按创建时间排序

### 3.9 export_trace(trace_id) -> dict
- 导出 trace 及其所有 spans 和 scores
- 格式适合可视化和外部系统

## 4. PromptManager 行为规范

### 4.1 Prompt 数据模型
- name: prompt 名称
- template: prompt 模板
- version: 版本号
- config: 配置（temperature, max_tokens 等）
- created_at: 创建时间
- labels: 标签列表
- id: 唯一标识

### 4.2 create_prompt(name, template, version, config, labels) -> str
- 创建新的 prompt
- 返回 prompt ID

### 4.3 get_prompt(name, version) -> Prompt
- 获取指定版本 prompt
- 如果不存在抛出 ValueError

### 4.4 list_prompts(name) -> list[Prompt]
- 列出所有 prompt 或指定名称的 prompt
- 支持版本过滤

### 4.5 update_prompt(name, version, template, config) -> str
- 更新指定版本 prompt 的模板和配置
- 返回 prompt ID

### 4.6 delete_prompt(name, version) -> bool
- 删除指定版本 prompt
- 返回是否成功

### 4.7 compile_prompt(name, version, variables) -> str
- 编译 prompt 模板，替换变量
- 支持 f-string 风格的变量替换

### 4.8 A/B 测试支持
- 支持为同一 prompt 存储多个版本变体
- 通过 labels 区分不同的变体

## 5. Exporter 行为规范

### 5.1 TraceExporter 接口
- export(trace_data: dict) -> bool
- flush() -> bool
- close() -> None

### 5.2 ConsoleExporter
- 将 trace 数据打印到控制台
- 用于调试

### 5.3 FileExporter
- 将 trace 数据写入 JSONL 文件
- 类似 HeartbeatMemory 的持久化模式

### 5.4 HTTPExporter
- 将 trace 数据发送到 HTTP 端点
- 支持 LangFuse/LangSmith 兼容后端

### 5.5 BatchExporter
- 缓冲多个 trace 数据
- 定期刷新到下游 exporter
- 支持配置批量大小和刷新间隔

## 6. 与 RSPL/SEPL 集成

- Trace 可以关联到 RSPL 资源（通过 metadata 中的 resource_id）
- Span 类型包括 EVOLUTION 和 QUALITY_GATE 以支持进化流程
- Score 可以记录质量门评估结果
- PromptManager 与 RSPL 的 PROMPT 资源类型对齐
