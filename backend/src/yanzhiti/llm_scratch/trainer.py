# -*- coding: utf-8 -*-
"""预训练 / 指令微调 / LoRA 训练器（复用 LLMs-from-scratch Ch5 / Ch7 / 附录 E）。

提供三类训练入口，全部基于 ``_gpt.GPTModel``：
* ``pretrain``：继续预训练（Ch5 ``gpt_train.py``）
* ``sft``：指令微调（Ch7 ``gpt_instruction_finetuning.py``）
* ``lora``：LoRA 参数高效微调（附录 E）

训练产物（state_dict）可经 ``save_checkpoint`` 落盘，
或由 ``FromScratchChatModel.load_model`` 加载做推理。

来源参考：rasbt/LLMs-from-scratch Ch5/Ch7/附录E（MIT）。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Iterable, Iterator

import torch
import torch.nn as nn

from ._gpt import GPTModel, GPTConfig


# ---------------------------------------------------------------------------
# 数据工具（Ch2 数据加载器 / Ch5 文本切片）
# ---------------------------------------------------------------------------
class DataLoader:
    """极简按 token 切片的训练数据加载器（Ch5 ``create_dataloader_v1``）。"""

    def __init__(
        self,
        token_ids: list[int],
        batch_size: int,
        context_length: int,
        stride: int,
        drop_last: bool = True,
    ) -> None:
        self.token_ids = token_ids
        self.batch_size = batch_size
        self.context_length = context_length
        self.stride = stride
        self.drop_last = drop_last
        self.current_pos = 0

    def __iter__(self) -> Iterator[tuple[torch.Tensor, torch.Tensor]]:
        while True:
            if self.current_pos + self.context_length + 1 > len(self.token_ids):
                # epoch 结束：重置游标并结束本次迭代（PEP 479 用 return）
                self.current_pos = 0
                return
            xs: list[torch.Tensor] = []
            ys: list[torch.Tensor] = []
            for _ in range(self.batch_size):
                if self.current_pos + self.context_length + 1 > len(self.token_ids):
                    break
                buf = self.token_ids[
                    self.current_pos : self.current_pos + self.context_length + 1
                ]
                xs.append(torch.tensor(buf[:-1]))
                ys.append(torch.tensor(buf[1:]))
                self.current_pos += self.stride
            if not xs:
                self.current_pos = 0
                return
            yield torch.stack(xs), torch.stack(ys)

    def __len__(self) -> int:
        n_seqs = max(
            0, (len(self.token_ids) - self.context_length) // self.stride,
        )
        return max(1, n_seqs // self.batch_size)


def calc_loss_batch(
    model: GPTModel,
    in_idx: torch.Tensor,
    target_idx: torch.Tensor,
    device: torch.device,
) -> torch.Tensor:
    """单 batch 交叉熵损失（Ch5）。"""
    in_idx, target_idx = in_idx.to(device), target_idx.to(device)
    logits, _ = model(in_idx)
    return torch.nn.functional.cross_entropy(
        logits.flatten(0, 1), target_idx.flatten(0, 1),
    )


@torch.no_grad()
def calc_loss_loader(
    model: GPTModel,
    loader: Iterable,
    device: torch.device,
    num_batches: int | None = None,
) -> float:
    """多个 batch 平均损失。"""
    total = 0.0
    count = 0
    for i, (x, y) in enumerate(loader):
        if num_batches is not None and i >= num_batches:
            break
        total += calc_loss_batch(model, x, y, device).item()
        count += 1
    return total / count if count else float("nan")


# ---------------------------------------------------------------------------
# LoRA（附录 E）
# ---------------------------------------------------------------------------
class LoRALinear(nn.Module):
    """用 LoRA 包装一个 Linear（冻结原权重，训练 A·B 低秩增量）。"""

    def __init__(
        self, base: nn.Linear, rank: int = 8, alpha: float = 16.0,
    ) -> None:
        super().__init__()
        self.base = base
        for p in self.base.parameters():
            p.requires_grad = False
        in_f, out_f = base.weight.shape
        self.rank = rank
        self.scale = alpha / rank
        self.lora_a = nn.Parameter(torch.empty(rank, in_f))
        self.lora_b = nn.Parameter(torch.zeros(out_f, rank))
        nn.init.kaiming_uniform_(self.lora_a, a=math.sqrt(5))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.base(x) + (x @ self.lora_a.T @ self.lora_b.T) * self.scale


def inject_lora(model: GPTModel, rank: int = 8, alpha: float = 16.0) -> list[str]:
    """将模型内所有 Linear 替换为 LoRALinear，返回被替换的模块名。"""
    replaced: list[str] = []
    for name, module in model.named_modules():
        if isinstance(module, nn.Linear) and "out_head" not in name:
            parent = model
            *path, leaf = name.split(".")
            for p in path:
                parent = getattr(parent, p)
            setattr(parent, leaf, LoRALinear(module, rank, alpha))
            replaced.append(name)
    return replaced


def lora_param_count(model: GPTModel) -> tuple[int, int]:
    """返回 (可训练参数量, 总参数量)。"""
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    return trainable, total


# ---------------------------------------------------------------------------
# 通用训练循环（Ch5 / Ch7 共用）
# ---------------------------------------------------------------------------
def train(
    model: GPTModel,
    train_loader: Iterable,
    val_loader: Iterable | None,
    device: str | torch.device = "cpu",
    n_epochs: int = 1,
    learning_rate: float = 5e-4,
    weight_decay: float = 0.1,
    log_every: int = 10,
) -> dict[str, float]:
    """通用训练循环，返回训练历史指标。"""
    device = torch.device(device)
    model.to(device)
    optimizer = torch.optim.AdamW(
        filter(lambda p: p.requires_grad, model.parameters()),
        lr=learning_rate,
        weight_decay=weight_decay,
    )
    history: dict[str, float] = {"train_loss": 0.0, "val_loss": float("nan")}
    global_step = 0
    for epoch in range(n_epochs):
        model.train()
        for step, (x, y) in enumerate(train_loader):
            optimizer.zero_grad()
            loss = calc_loss_batch(model, x, y, device)
            loss.backward()
            optimizer.step()
            if step % log_every == 0:
                logger_info(
                    f"[epoch {epoch}] step {step} train_loss={loss.item():.4f}",
                )
            global_step += 1
        # 验证
        if val_loader is not None:
            model.eval()
            val_loss = calc_loss_loader(model, val_loader, device)
            history["val_loss"] = val_loss
            history["train_loss"] = loss.item()
            logger_info(f"[epoch {epoch}] val_loss={val_loss:.4f}")
    return history


def logger_info(msg: str) -> None:
    try:
        from yanzhiticore._logging import logger

        logger.info(msg)
    except Exception:
        print(msg)


# ---------------------------------------------------------------------------
# 保存 / 加载
# ---------------------------------------------------------------------------
def save_checkpoint(model: GPTModel, path: str | Path) -> None:
    """保存模型权重 + 配置。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {"state_dict": model.state_dict(), "config": model.cfg.__dict__},
        path,
    )


def load_checkpoint(path: str | Path, config: GPTConfig | None = None) -> GPTModel:
    """加载模型权重。"""
    path = Path(path)
    ckpt = torch.load(path, map_location="cpu")
    cfg = config or GPTConfig(**ckpt["config"])
    model = GPTModel(cfg)
    model.load_state_dict(ckpt["state_dict"])
    return model
