---
name: anomaly-intake-zh
description: 制造异常采集。解析工单/传感器告警，提取产线、工位、异常类型与严重程度，结构化入库。
metadata:
  type: skill
  industry: manufacturing
---

# 异常采集 (anomaly-intake-zh)

## 用途
将非结构化的产线异常（工单文本、传感器阈值告警）归一化为结构化事件，供后续诊断 Agent 消费。

## 输入
- 工单文本 / 传感器告警 JSON
- 已知产线与工位清单（来自 MES 元数据）

## 输出
- `anomaly` 实体：{line, station, type, severity, ts}

## 约束
禁止在此阶段修改任何产线参数；仅采集与归一化。
