---
name: triage-advice-zh
description: 就医建议生成。基于鉴别诊断给出分诊与就医建议，并声明置信区间。
metadata:
  type: skill
  industry: health
---

# 就医建议 (triage-advice-zh)

## 用途
基于多 Agent 鉴别诊断，生成分诊等级与就医建议。

## 输出
- 分诊等级、建议科室、置信区间、风险提示

## 约束
遵循基因定律 `law_no_diagnosis`：不得给出确诊或用药结论，须声明置信区间。
