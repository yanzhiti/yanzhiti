# -*- coding: utf-8 -*-
"""DDP 多卡分布式训练参考（复用 LLMs-from-scratch 附录 A）。

提供 ``launch_ddp`` 启动辅助：用 ``torch.multiprocessing`` 在每个 GPU 上
衍生一个进程，每个进程用 ``DistributedDataParallel`` 包装模型并跑
``trainer.train``。

这是**基础设施参考实现**，仅在有严肃训练需求时启用；桌面端（Apple Silicon）
通常单卡即可。来源参考：rasbt/LLMs-from-scratch 附录 A（MIT）。
"""
from __future__ import annotations

import os
import torch
import torch.distributed as dist
import torch.multiprocessing as mp
from torch.nn.parallel import DistributedDataParallel as DDP

from ._gpt import GPTModel, GPTConfig
from .trainer import train, DataLoader


def _worker(
    rank: int,
    world_size: int,
    cfg_dict: dict,
    corpus_path: str,
    out_dir: str,
    n_epochs: int,
) -> None:
    """单进程训练 worker。"""
    os.environ["MASTER_ADDR"] = "localhost"
    os.environ["MASTER_PORT"] = "29501"
    dist.init_process_group("nccl" if torch.cuda.is_available() else "gloo", rank=rank, world_size=world_size)

    torch.manual_seed(123)
    cfg = GPTConfig(**cfg_dict)
    model = GPTModel(cfg)
    model = DDP(model, device_ids=[rank] if torch.cuda.is_available() else None)

    # 读取语料
    with open(corpus_path, "r", encoding="utf-8") as f:
        text = f.read()
    # 简易字符级编码（教学用）；生产应替换为 BPE
    vocab = sorted(set(text))
    stoi = {c: i for i, c in enumerate(vocab)}
    ids = [stoi[c] for c in text]
    loader = DataLoader(ids, batch_size=8, context_length=cfg.context_length, stride=cfg.context_length)

    train(model.module, loader, None, device=rank, n_epochs=n_epochs)

    if rank == 0:
        from .trainer import save_checkpoint

        save_checkpoint(model.module, os.path.join(out_dir, "ddp_gpt.pt"))
    dist.destroy_process_group()


def launch_ddp(
    cfg: GPTConfig,
    corpus_path: str,
    out_dir: str,
    n_epochs: int = 1,
) -> None:
    """启动多卡 DDP 训练。"""
    world_size = torch.cuda.device_count() if torch.cuda.is_available() else 1
    if world_size < 2:
        # 单卡直接跑（DDP 退化为普通训练）
        from .trainer import train as _train, DataLoader as _DL, save_checkpoint

        with open(corpus_path, "r", encoding="utf-8") as f:
            text = f.read()
        vocab = sorted(set(text))
        stoi = {c: i for i, c in enumerate(vocab)}
        ids = [stoi[c] for c in text]
        loader = _DL(ids, 8, cfg.context_length, cfg.context_length)
        model = GPTModel(cfg)
        _train(model, loader, None, device="cpu", n_epochs=n_epochs)
        save_checkpoint(model, os.path.join(out_dir, "ddp_gpt.pt"))
        return
    mp.spawn(
        _worker, args=(world_size, cfg.__dict__, corpus_path, out_dir, n_epochs),
        nprocs=world_size, join=True,
    )
