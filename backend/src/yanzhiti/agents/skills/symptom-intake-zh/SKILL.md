---
name: symptom-intake-zh
description: 症状采集。结构化采集患者主诉、病史与生命体征，保护隐私。
metadata:
  type: skill
  industry: health
---

# 症状采集 (symptom-intake-zh)

## 用途
把患者自由描述归一化为结构化症状/病史，供鉴别诊断使用。

## 输出
- `symptom` 实体列表 + 病史摘要

## 约束
- 仅采集，不诊断
- 隐私：不持久化可识别个人信息，本阶段不落库原始文本
