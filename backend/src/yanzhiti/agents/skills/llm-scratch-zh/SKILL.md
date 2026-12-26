---
name: llm-scratch
description: 当用户想从零训练/微调一个小型 GPT（类 GPT-2）时使用；涵盖继续预训练、指令微调(SFT)、LoRA 低秩微调，以及把训练产物接入 YanZhiTi 的 FromScratchChatModel 做本地推理。触发表达："从零训练一个模型""微调一个小模型""用 LoRA 微调""本地训练 GPT""llm from scratch 复刻"。
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🧠"
---

# 从零训练 / 微调小模型 (LLMs-from-scratch)

把 rasbt/LLMs-from-scratch 的 Ch5/Ch7/附录E 实现接入 YanZhiTi。

本 Skill 的核心能力都封装在 Python 模块 `yanzhiti.llm_scratch` 中，
这里提供**端到端调用流程**。所有训练都是**本地、轻量**的，面向教学与
桌面端个性化，不要拿它去对标千亿级生产模型。

## 能力地图

| 能力 | 对应章节 | 模块入口 |
|------|----------|----------|
| 继续预训练 | Ch5 | `llm_scratch.trainer.pretrain` |
| 指令微调 SFT | Ch7 | `llm_scratch.trainer.sft` |
| LoRA 低秩微调 | 附录E | `llm_scratch.trainer.lora` |
| 多卡 DDP | 附录A | `llm_scratch.ddp.launch_ddp` |
| 精确分词 | Ch2 | `llm_scratch._tokenizer.BPETokenizer` |
| 从零 GPT | Ch4 | `llm_scratch._gpt.GPTModel` |

## 执行

优先用附带的可执行脚本 `scripts/train_cli.py`，它封装了全部参数。
脚本位于本 skill 目录，请用本 skill 绝对目录拼接路径：

```
python3 <本skill目录>/scripts/train_cli.py \
  --mode {pretrain|sft|lora} \
  --corpus <语料txt路径> \
  --out <checkpoint输出路径> \
  --epochs 1 --lr 5e-4 --batch-size 8 --ctx 256
```

### Batch 参数

* `mode`：训练模式，`pretrain`（继续预训练）/ `sft`（指令微调）/
  `lora`（LoRA 低秩微调）。
* `corpus`：纯文本语料路径（`.txt`）。SFT 模式用
  `instruction\tresponse` 两列 tsv 也可，脚本会自动识别。
* `out`：checkpoint 输出路径（`.pt`）。
* `epochs` / `lr` / `batch-size` / `ctx`：训练超参，桌面端建议
  `ctx=256`、`batch-size=4~8`。

### 训练后接入推理

训练产出的 `.pt` 可被 `FromScratchChatModel` 加载做本地推理：

```python
from yanzhiti.llm_scratch.backend import FromScratchChatModel
from yanzhiti.llm_scratch.trainer import load_checkpoint
from yanzhiti.llm_scratch._gpt import GPTConfig

cfg = GPTConfig(vocab_size=50257, context_length=256, emb_dim=256,
                n_heads=8, n_layers=6)
model = load_checkpoint("<out>.pt", cfg)
backend = FromScratchChatModel(model="from-scratch-tiny")
backend.load_model(model)
# 之后像普通 ChatModel 一样被 Agent 调用
```

## 分步参考

1. **准备语料**：把个人笔记/文档合并成一个 `.txt`（pretrain）或
   指令-回答对（sft）。LoRA 也用同样的语料，只是训练时冻结主干。
2. **选模式**：纯续训用 `pretrain`；想让模型学会"按指令回答"用 `sft`；
   显存紧张或只调少量参数用 `lora`。
3. **跑脚本**：`train_cli.py` 会打印 train/val loss，结束保存 `.pt`。
4. **接入推理**：如上用 `FromScratchChatModel.load_model`。
5. **(可选) 多卡**：语料够大且有 GPU，用
   `from yanzhiti.llm_scratch.ddp import launch_ddp`。

## 注意事项

* 模型规模要小：`emb_dim<=768`、`n_layers<=12`，否则 CPU/M 系列芯片很慢。
* LoRA 的可训练参数通常只有全文的 0.1%~1%，适合 Apple Silicon 桌面端。
* 训练产物是教学性质，不进入生产默认推理路径。
* 依赖：`torch`、`regex`（BPE 切词需要）。

## 失败处理

* 报 `ModuleNotFoundError: regex` → `pip install regex`。
* 报 CUDA OOM → 调小 `--ctx` 与 `--batch-size`。
* 模型加载维度不匹配 → 确认 `GPTConfig` 与训练时一致（脚本会把 config
  一起存入 `.pt`，用 `load_checkpoint` 不带 cfg 即可自动读取）。
