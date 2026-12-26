---
name: process-improvement-zh
description: 工艺改进建议。基于诊断结论，在数字孪生中生成并验证工艺参数改动方案。
metadata:
  type: skill
  industry: manufacturing
---

# 工艺改进 (process-improvement-zh)

## 用途
把诊断出的产线瓶颈转为可落地的工艺改动建议，并先在数字孪生中验证可行性。

## 流程
1. 读入诊断结论与当前工艺参数
2. 生成候选改动（节拍、温区、喂料速率等）
3. 在数字孪生中仿真验证（OEE 提升且不引入新瓶颈）
4. 输出建议 + 孪生验证报告

## 约束
- 遵循基因定律 `law_digital_twin_first`：未经孪生验证的改动不得进入人工复核
- 不直接写 MES（由 writeback 阶段在人工复核后执行）
