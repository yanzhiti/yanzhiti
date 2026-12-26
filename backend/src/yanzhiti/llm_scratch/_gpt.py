# -*- coding: utf-8 -*-
"""从零实现的 GPT 模型（复用 LLMs-from-scratch Ch3 + Ch4）。

复刻 rasbt/LLMs-from-scratch 的：
* Ch3 自注意力 / 因果掩码 / 多头注意力
* Ch4 Bonus：KV-Cache（增量解码）、RoPE（旋转位置编码，可选）

仅依赖 ``torch``，无任何 transformers 依赖。可直接用于：
* 教学 demo（跑通一个小模型）
* 预训练 / 微调实验（配合 trainer.py）
* 作为 ``FromScratchChatModel`` 的后端（见 backend.py）

来源参考：rasbt/LLMs-from-scratch Ch3/Ch4（MIT）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import torch
import torch.nn as nn


@dataclass
class GPTConfig:
    """GPT 配置（对应 Ch4 ``GPT_CONFIG_124M`` 结构）。"""

    vocab_size: int = 50257
    context_length: int = 1024
    emb_dim: int = 768
    n_heads: int = 12
    n_layers: int = 12
    drop_rate: float = 0.0
    qkv_bias: bool = False
    # 是否使用 RoPE 替代绝对位置编码（Ch4 Bonus）
    use_rope: bool = False


# ---------------------------------------------------------------------------
# Ch3：注意力机制
# ---------------------------------------------------------------------------
class SelfAttention(nn.Module):
    """单头自注意力（Ch3.4）。"""

    def __init__(
        self,
        d_in: int,
        d_out: int,
        context_length: int,
        dropout: float = 0.0,
        qkv_bias: bool = False,
    ) -> None:
        super().__init__()
        self.d_out = d_out
        self.W_query = nn.Linear(d_in, d_out, bias=qkv_bias)
        self.W_key = nn.Linear(d_in, d_out, bias=qkv_bias)
        self.W_value = nn.Linear(d_in, d_out, bias=qkv_bias)
        self.dropout = nn.Dropout(dropout)
        self.register_buffer(
            "mask",
            torch.triu(
                torch.ones(context_length, context_length),
                diagonal=1,
            ).bool(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, num_tokens, d_in = x.shape
        keys = self.W_key(x)
        queries = self.W_query(x)
        values = self.W_value(x)

        attn_scores = queries @ keys.transpose(1, 2)
        attn_scores.masked_fill_(
            self.mask.bool()[:num_tokens, :num_tokens], -torch.inf,
        )
        attn_weights = torch.softmax(
            attn_scores / keys.shape[-1] ** 0.5, dim=-1,
        )
        return attn_weights @ values


class CausalAttention(nn.Module):
    """带因果掩码的多头注意力单元（Ch3.5 / Ch3.6）。

    支持 KV-Cache（``use_cache`` / ``past_kv``）用于增量解码。
    """

    def __init__(
        self,
        d_in: int,
        d_out: int,
        context_length: int,
        dropout: float = 0.0,
        qkv_bias: bool = False,
        use_rope: bool = False,
    ) -> None:
        super().__init__()
        self.d_out = d_out
        self.use_rope = use_rope
        self.W_query = nn.Linear(d_in, d_out, bias=qkv_bias)
        self.W_key = nn.Linear(d_in, d_out, bias=qkv_bias)
        self.W_value = nn.Linear(d_in, d_out, bias=qkv_bias)
        self.dropout = nn.Dropout(dropout)
        self.register_buffer(
            "mask",
            torch.triu(torch.ones(context_length, context_length), diagonal=1).bool(),
        )
        if use_rope:
            self.rope = RotaryPositionalEmbedding(d_out, context_length)

    def forward(
        self,
        x: torch.Tensor,
        past_kv: Optional[tuple[torch.Tensor, torch.Tensor]] = None,
        use_cache: bool = False,
    ) -> tuple[torch.Tensor, Optional[tuple[torch.Tensor, torch.Tensor]]]:
        b, num_tokens, d_in = x.shape
        keys = self.W_key(x)
        queries = self.W_query(x)
        values = self.W_value(x)

        if self.use_rope:
            queries, keys = self.rope(queries, keys)

        if past_kv is not None:
            past_k, past_v = past_kv
            keys = torch.cat((past_k, keys), dim=1)
            values = torch.cat((past_v, values), dim=1)

        attn_scores = queries @ keys.transpose(1, 2)
        # 注意力窗口 = 当前序列 + 历史 KV
        total_tokens = keys.shape[1]
        # 动态生成因果掩码（KV-Cache 下 total_tokens 可能 > context_length）
        mask = torch.triu(
            torch.ones(total_tokens, total_tokens, device=attn_scores.device),
            diagonal=1,
        ).bool()
        attn_scores.masked_fill_(
            mask[:num_tokens, :total_tokens], -torch.inf,
        )
        attn_weights = torch.softmax(
            attn_scores / keys.shape[-1] ** 0.5, dim=-1,
        )
        attn_weights = self.dropout(attn_weights)
        context_vec = attn_weights @ values

        if use_cache:
            return context_vec, (keys, values)
        return context_vec, None


class MultiHeadAttention(nn.Module):
    """多头注意力（Ch3.6），包装多个 CausalAttention。"""

    def __init__(
        self,
        d_in: int,
        d_out: int,
        context_length: int,
        num_heads: int,
        dropout: float = 0.0,
        qkv_bias: bool = False,
        use_rope: bool = False,
    ) -> None:
        super().__init__()
        assert d_out % num_heads == 0
        self.num_heads = num_heads
        self.head_dim = d_out // num_heads
        self.d_out = d_out
        self.use_rope = use_rope
        self.heads = nn.ModuleList(
            [
                CausalAttention(
                    d_in, self.head_dim, context_length,
                    dropout, qkv_bias, use_rope,
                )
                for _ in range(num_heads)
            ]
        )
        self.out_proj = nn.Linear(d_out, d_out)
        self.dropout = nn.Dropout(dropout)

    def forward(
        self,
        x: torch.Tensor,
        past_kv: Optional[list] = None,
        use_cache: bool = False,
    ) -> tuple[torch.Tensor, Optional[list]]:
        new_kv = [] if use_cache else None
        out_heads = []
        for i, head in enumerate(self.heads):
            pk = past_kv[i] if past_kv is not None else None
            o, kv = head(x, pk, use_cache)
            out_heads.append(o)
            if use_cache:
                new_kv.append(kv)
        concat = torch.cat(out_heads, dim=-1)
        concat = self.dropout(concat)
        return self.out_proj(concat), new_kv


class RotaryPositionalEmbedding(nn.Module):
    """旋转位置编码 RoPE（Ch4 Bonus）。"""

    def __init__(self, dim: int, max_seq_len: int) -> None:
        super().__init__()
        inv_freq = 1.0 / (
            10000 ** (torch.arange(0, dim, 2).float() / dim)
        )
        t = torch.arange(max_seq_len, dtype=inv_freq.dtype)
        freqs = torch.outer(t, inv_freq)
        emb = torch.cat((freqs, freqs), dim=-1)
        self.register_buffer("cos", emb.cos()[None, :, :])
        self.register_buffer("sin", emb.sin()[None, :, :])

    def _rotate_half(self, x: torch.Tensor) -> torch.Tensor:
        x1, x2 = x.chunk(2, dim=-1)
        return torch.cat((-x2, x1), dim=-1)

    def forward(
        self, q: torch.Tensor, k: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        q_len = q.shape[1]
        cos = self.cos[:, :q_len, :]
        sin = self.sin[:, :q_len, :]
        q_rot = q * cos + self._rotate_half(q) * sin
        k_rot = k * cos + self._rotate_half(k) * sin
        return q_rot, k_rot


# ---------------------------------------------------------------------------
# Ch3：前馈 / 层归一化 / 残差
# ---------------------------------------------------------------------------
class FeedForward(nn.Module):
    """位置前馈网络（Ch3.3）。"""

    def __init__(self, cfg: GPTConfig) -> None:
        super().__init__()
        self.layers = nn.Sequential(
            nn.Linear(cfg.emb_dim, 4 * cfg.emb_dim),
            nn.GELU(),
            nn.Linear(4 * cfg.emb_dim, cfg.emb_dim),
            nn.Dropout(cfg.drop_rate),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.layers(x)


class LayerNorm(nn.Module):
    """简易 LayerNorm（Ch3.2，不含 bias 的 affine）。"""

    def __init__(self, emb_dim: int, eps: float = 1e-5) -> None:
        super().__init__()
        self.eps = eps
        self.scale = nn.Parameter(torch.ones(emb_dim))
        self.shift = nn.Parameter(torch.zeros(emb_dim))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        mean = x.mean(dim=-1, keepdim=True)
        var = x.var(dim=-1, keepdim=True, unbiased=False)
        return self.scale * (x - mean) / torch.sqrt(var + self.eps) + self.shift


class TransformerBlock(nn.Module):
    """Transformer 解码块（Ch4.2）。"""

    def __init__(self, cfg: GPTConfig) -> None:
        super().__init__()
        self.att = MultiHeadAttention(
            d_in=cfg.emb_dim,
            d_out=cfg.emb_dim,
            context_length=cfg.context_length,
            num_heads=cfg.n_heads,
            dropout=cfg.drop_rate,
            qkv_bias=cfg.qkv_bias,
            use_rope=cfg.use_rope,
        )
        self.ff = FeedForward(cfg)
        self.norm1 = LayerNorm(cfg.emb_dim)
        self.norm2 = LayerNorm(cfg.emb_dim)
        self.drop_shortcut = nn.Dropout(cfg.drop_rate)

    def forward(
        self,
        x: torch.Tensor,
        past_kv: Optional[list] = None,
        use_cache: bool = False,
    ) -> tuple[torch.Tensor, Optional[list]]:
        new_kv = [] if use_cache else None
        att_out, kv = self.att(self.norm1(x), past_kv, use_cache)
        if use_cache:
            new_kv = kv
        x = x + self.drop_shortcut(att_out)
        x = x + self.drop_shortcut(self.ff(self.norm2(x)))
        return x, new_kv


# ---------------------------------------------------------------------------
# Ch4：完整 GPT
# ---------------------------------------------------------------------------
class GPTModel(nn.Module):
    """从零实现的 GPT（Ch4.4）。"""

    def __init__(self, cfg: GPTConfig) -> None:
        super().__init__()
        self.cfg = cfg
        self.tok_emb = nn.Embedding(cfg.vocab_size, cfg.emb_dim)
        if not cfg.use_rope:
            self.pos_emb = nn.Embedding(cfg.context_length, cfg.emb_dim)
        else:
            self.pos_emb = None
        self.drop_emb = nn.Dropout(cfg.drop_rate)
        self.trf_blocks = nn.Sequential(
            *[TransformerBlock(cfg) for _ in range(cfg.n_layers)]
        )
        self.final_norm = LayerNorm(cfg.emb_dim)
        self.out_head = nn.Linear(cfg.emb_dim, cfg.vocab_size, bias=False)

    def forward(
        self,
        in_idx: torch.Tensor,
        past_kv: Optional[list] = None,
        use_cache: bool = False,
    ) -> tuple[torch.Tensor, Optional[list]]:
        batch_size, seq_len = in_idx.shape
        tok_emb = self.tok_emb(in_idx)
        if self.pos_emb is not None:
            pos_emb = self.pos_emb(
                torch.arange(seq_len, device=in_idx.device),
            )
            x = tok_emb + pos_emb
        else:
            x = tok_emb
        x = self.drop_emb(x)

        new_kv = [] if use_cache else None
        for i, block in enumerate(self.trf_blocks):
            pk = past_kv[i] if past_kv is not None else None
            x, kv = block(x, pk, use_cache)
            if use_cache:
                new_kv.append(kv)

        x = self.final_norm(x)
        logits = self.out_head(x)
        return logits, new_kv


def generate(
    model: GPTModel,
    idx: torch.Tensor,
    max_new_tokens: int,
    context_size: int,
    temperature: float = 0.0,
) -> torch.Tensor:
    """贪心/采样式自回归生成（Ch5.2），带 KV-Cache 增量解码。"""
    model.eval()
    past_kv = None
    generated = idx
    for _ in range(max_new_tokens):
        # 仅取最后 context_size 个 token 位置编码
        idx_cond = idx[:, -context_size:]
        with torch.no_grad():
            logits, past_kv = model(idx_cond, past_kv, use_cache=True)
        logits = logits[:, -1, :]
        if temperature == 0.0:
            idx_next = torch.argmax(logits, dim=-1, keepdim=True)
        else:
            probs = torch.softmax(logits / temperature, dim=-1)
            idx_next = torch.multinomial(probs, num_samples=1)
        generated = torch.cat((generated, idx_next), dim=1)
        idx = idx_next
    return generated
