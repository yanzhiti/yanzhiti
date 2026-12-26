# -*- coding: utf-8 -*-
"""YanZhiTi 教学/实验用「从零构建 LLM」模块。

本包复用 rasbt/LLMs-from-scratch (https://github.com/rasbt/LLMs-from-scratch,
MIT License) 的章节实现，将其桥接到 YanZhiTi 的模型/分词/微调体系，用于：

* 精确分词（Ch2 BPE，替代 `len(bytes)/4` 估算）
* 从零 PyTorch GPT 模型后端（Ch4 `gpt.py`）
* 多头注意力 + KV-Cache / RoPE（Ch3 + Ch4 Bonus）
* 预训练 / 指令微调 / LoRA（Ch5 / Ch7 / 附录 E）
* DDP 多卡参考（附录 A）

所有代码均为教学/实验性质，默认不进入生产推理路径。
"""
