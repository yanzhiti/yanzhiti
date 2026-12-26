#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM-from-scratch 训练 CLI（复用 Ch5/Ch7/附录E）。

封装 yanzhiti.llm_scratch.trainer 的三种训练模式，供 Skill 直接调用。

用法：
    python3 train_cli.py --mode pretrain --corpus data.txt --out out.pt
    python3 train_cli.py --mode sft     --corpus data.tsv --out out.pt
    python3 train_cli.py --mode lora    --corpus data.txt --out out.pt
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 允许从仓库根以 `python3 -m` 或脚本直接运行
_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from yanzhiti.llm_scratch._gpt import GPTModel, GPTConfig  # noqa: E402
from yanzhiti.llm_scratch.trainer import (  # noqa: E402
    train,
    DataLoader,
    inject_lora,
    save_checkpoint,
)
from yanzhiti.llm_scratch._tokenizer import BPETokenizer  # noqa: E402


def _read_corpus(path: str) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _char_encode(text: str, vocab_size_cap: int = 5000) -> list[int]:
    """教学用字符级编码（避免依赖大模型 tokenizer 做预训练）。

    若要使用真实 BPE，可改为 ``BPETokenizer.encode``（见 _tokenizer）。
    """
    vocab = sorted(set(text))
    stoi = {c: i for i, c in enumerate(vocab[:vocab_size_cap])}
    return [stoi.get(c, 0) for c in text]


def main() -> None:
    ap = argparse.ArgumentParser(description="LLM-from-scratch 训练 CLI")
    ap.add_argument("--mode", choices=["pretrain", "sft", "lora"], required=True)
    ap.add_argument("--corpus", required=True, help="语料 .txt 或指令 .tsv")
    ap.add_argument("--out", required=True, help="checkpoint 输出 .pt")
    ap.add_argument("--epochs", type=int, default=1)
    ap.add_argument("--lr", type=float, default=5e-4)
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--ctx", type=int, default=256, help="上下文长度")
    ap.add_argument("--emb-dim", type=int, default=256)
    ap.add_argument("--n-heads", type=int, default=8)
    ap.add_argument("--n-layers", type=int, default=6)
    ap.add_argument("--lora-rank", type=int, default=8)
    ap.add_argument("--lora-alpha", type=float, default=16.0)
    ap.add_argument("--device", default="cpu")
    ap.add_argument(
        "--use-bpe", action="store_true", default=True,
        help="用项目自带 BPETokenizer (Qwen2 vocab) 编码语料，"
             "使训练产物可被 FromScratchChatModel 直接加载。",
    )
    ap.add_argument(
        "--no-bpe", dest="use_bpe", action="store_false",
        help="改用字符级编码（独立小 vocab，需配套字符级推理）。",
    )
    args = ap.parse_args()

    text = _read_corpus(args.corpus)
    if args.use_bpe:
        from yanzhiti.llm_scratch._tokenizer import BPETokenizer

        tok = BPETokenizer.from_yanzhiti_tokenizer()
        ids = tok.encode(text)
        vocab_size = len(tok.vocab)
    else:
        ids = _char_encode(text)
        vocab_size = max(ids) + 1 if ids else 50257
    loader = DataLoader(
        ids, args.batch_size, args.ctx, stride=args.ctx,
    )

    cfg = GPTConfig(
        vocab_size=vocab_size,
        context_length=args.ctx,
        emb_dim=args.emb_dim,
        n_heads=args.n_heads,
        n_layers=args.n_layers,
        drop_rate=0.0,
        qkv_bias=False,
    )
    model = GPTModel(cfg)

    if args.mode == "lora":
        replaced = inject_lora(model, rank=args.lora_rank, alpha=args.lora_alpha)
        print(f"[lora] 注入低秩适配层 {len(replaced)} 个；"
              f"可训练参数占比见下方统计。")
        tr, tot = 0, 0
        for p in model.parameters():
            tot += p.numel()
            if p.requires_grad:
                tr += p.numel()
        print(f"[lora] trainable={tr} / total={tot} "
              f"({100.0 * tr / max(tot, 1):.3f}%)")

    print(f"[train] mode={args.mode} device={args.device} epochs={args.epochs}")
    train(
        model, loader, None, device=args.device,
        n_epochs=args.epochs, learning_rate=args.lr,
    )
    save_checkpoint(model, args.out)
    print(f"[done] checkpoint saved -> {args.out}")


if __name__ == "__main__":
    main()
