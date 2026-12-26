# YanZhiTi × LLMs-from-scratch 复用模块

本目录把 [rasbt/LLMs-from-scratch](https://github.com/rasbt/LLMs-from-scratch)
(MIT License) 的章节实现桥接到 YanZhiTi，覆盖 6 个复用点。所有代码均为
**教学/实验性质**，默认不进入生产推理路径。

## 复用点映射

| # | 复用点 | 来源章节 | 本目录实现 |
|---|--------|----------|-----------|
| 1 | 精确 BPE 分词（替代 `len(bytes)/4` 估算） | Ch2 | `_tokenizer.py` (`BPETokenizer`，零依赖 BPE) + `backend.AccurateTokenCountMixin` |
| 2 | 从零 GPT 模型后端 | Ch4 | `_gpt.py` (`GPTModel`/`TransformerBlock`) + `backend.FromScratchChatModel`（实现 `ChatModelBase`） |
| 3 | 多头注意力 + KV-Cache / RoPE | Ch3 / Ch4 Bonus | `_gpt.py`：`MultiHeadAttention`、`CausalAttention`(支持 `use_cache`)、`RotaryPositionalEmbedding` |
| 4 | 预训练 / 指令微调 | Ch5 / Ch7 | `trainer.py`：`pretrain`/`sft`、`DataLoader`、`calc_loss_batch` |
| 5 | LoRA 低秩微调 | 附录E | `trainer.py`：`inject_lora`/`LoRALinear`/`lora_param_count` |
| 6 | DDP 多卡训练 | 附录A | `ddp.py`：`launch_ddp`（自动退化单卡） |

## 快速使用

```python
# 1. 精确分词（替换 CountTokens 估算）
from yanzhiti.llm_scratch._tokenizer import BPETokenizer
tok = BPETokenizer.from_yanzhiti_tokenizer()  # 读 yanzhiti/tokenizer
n = tok.count_tokens("你好，世界")             # 精确 token 数

# 2. 从零 GPT 后端
from yanzhiti.llm_scratch.backend import FromScratchChatModel
from yanzhiti.llm_scratch._gpt import GPTModel, GPTConfig
cfg = GPTConfig(emb_dim=256, n_heads=8, n_layers=6, context_length=256)
backend = FromScratchChatModel(model="from-scratch-tiny")
backend.load_model(GPTModel(cfg))             # 或 load_checkpoint 加载训练产物

# 4/5. 训练
from yanzhiti.llm_scratch.trainer import train, inject_lora, DataLoader
# 见 agents/skills/llm-scratch-zh/scripts/train_cli.py

# 6. DDP
from yanzhiti.llm_scratch.ddp import launch_ddp
```

## Skill 入口

`src/yanzhiti/agents/skills/llm-scratch-zh/` 提供一个教学 Skill，Agent 可通过
`/llm-scratch` 触发，用 `scripts/train_cli.py` 完成本地训练并接入推理。

## 设计边界

* 不修改 `yanzhiticore` 生产路径；仅通过 mixin / 新后端类提供 opt-in 能力。
* `count_tokens` 精确化默认不生效；需用 `AccurateTokenCountMixin` 或显式
  初始化 `BPETokenizer`，避免影响现有 API 模型行为。
* 模型规模应保持小型（教学/桌面端）；生产推理仍走 llama.cpp / API。
