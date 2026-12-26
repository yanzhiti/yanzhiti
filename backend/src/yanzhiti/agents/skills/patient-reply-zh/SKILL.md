---
name: patient-reply-zh
description: 患者回复。在医师复核放行后，把就医建议以通俗语言返回患者。
metadata:
  type: skill
  industry: health
---

# 患者回复 (patient-reply-zh)

## 用途
把已通过医师复核的建议转为通俗、无歧义的患者可读文本。

## 约束（治理铁律）
- 双重人工复核：本阶段 `human_review: true`，须医师放行
- 不得添加未经验证的诊断内容
