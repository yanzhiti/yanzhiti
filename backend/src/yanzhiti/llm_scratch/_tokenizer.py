# -*- coding: utf-8 -*-
"""精确 BPE 分词器（复用 LLMs-from-scratch Ch2）。

YanZhiTi 自带的 ``yanzhiti/tokenizer/`` 目录已包含 Qwen2 的
``tokenizer.json`` / ``vocab.json`` / ``merges.txt``（BPE 格式）。
这里基于 Ch2 的 BPE 算法（`ch02/01_main-chapter-code/...`）实现
一个零额外依赖的编码器，供 `ChatModelBase.count_tokens` 精确计数使用，
替代基类 ``len(bytes)/4`` 的粗略估算。

来源参考：rasbt/LLMs-from-scratch Ch2（MIT）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable


def _load_merges(merges_path: str | Path) -> list[tuple[str, str]]:
    """读取 BPE merges 文件（每行 ``a b`` 形式，跳过首行版本号）。"""
    merges: list[tuple[str, str]] = []
    with open(merges_path, "r", encoding="utf-8") as f:
        for i, line in enumerate(f):
            line = line.rstrip("\n")
            if not line:
                continue
            # 首行可能是 "#version ..." 元信息
            if i == 0 and line.startswith("#"):
                continue
            parts = line.split(" ")
            if len(parts) != 2:
                continue
            merges.append((parts[0], parts[1]))
    return merges


def _bytes_to_unicode() -> dict[int, str]:
    """GPT-2 字节到 unicode 的映射（与 Qwen2/BPE 通用）。"""
    bs = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    cs = [chr(n) for n in cs]
    return dict(zip(bs, cs))


class BPETokenizer:
    """极简 BPE 分词器（从零实现，参考 LLMs-from-scratch Ch2）。

    不依赖 ``tokenizers`` / ``transformers``，仅用标准库。
    支持：
    * ``encode(text) -> list[int]``
    * ``decode(ids) -> str``
    * ``count_tokens(text) -> int``
    """

    def __init__(
        self,
        vocab_path: str | Path,
        merges_path: str | Path,
    ) -> None:
        self.byte_encoder = _bytes_to_unicode()
        self.byte_decoder = {v: k for k, v in self.byte_encoder.items()}

        with open(vocab_path, "r", encoding="utf-8") as f:
            self.vocab: dict[str, int] = json.load(f)

        self.merges = _load_merges(merges_path)
        # 合并优先级：rank 越小越早合并
        self.bpe_ranks = {pair: i for i, pair in enumerate(self.merges)}
        self.encoder = self.vocab
        self.decoder = {v: k for k, v in self.vocab.items()}
        # 自适应字节映射模式（见 _from_tokenizer_json）
        self._byte_mode = any("Ġ" in k or "Ċ" in k for k in self.vocab)

    @classmethod
    def from_yanzhiti_tokenizer(
        cls,
        tokenizer_dir: str | Path | None = None,
    ) -> "BPETokenizer":
        """从 YanZhiTi 自带 tokenizer 目录加载（默认 ``yanzhiti/tokenizer``）。"""
        if tokenizer_dir is None:
            tokenizer_dir = Path(__file__).resolve().parent.parent / "tokenizer"
        tokenizer_dir = Path(tokenizer_dir)
        vocab_path = tokenizer_dir / "vocab.json"
        merges_path = tokenizer_dir / "merges.txt"
        # 优先使用完整 tokenizer.json（含 vocab+merges），否则回退 vocab/merges
        if (tokenizer_dir / "tokenizer.json").exists():
            return cls._from_tokenizer_json(tokenizer_dir / "tokenizer.json")
        return cls(vocab_path=vocab_path, merges_path=merges_path)

    @classmethod
    def _from_tokenizer_json(cls, tokenizer_json_path: str | Path) -> "BPETokenizer":
        """从 HuggingFace ``tokenizer.json`` 解析出 vocab 与 merges。"""
        with open(tokenizer_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        model = data.get("model", {})
        vocab = model.get("vocab", {})
        # tokenizer.json 中 merges 为 ``"a b"`` 字符串列表
        merges = [tuple(m.split(" ")) for m in model.get("merges", [])]
        inst = cls.__new__(cls)
        inst.byte_encoder = _bytes_to_unicode()
        inst.byte_decoder = {v: k for k, v in inst.byte_encoder.items()}
        inst.vocab = vocab
        inst.merges = merges
        inst.bpe_ranks = {pair: i for i, pair in enumerate(merges)}
        inst.encoder = vocab
        inst.decoder = {v: k for k, v in vocab.items()}
        # 自适应检测：GPT-2 类 vocab 用 byte_encoder 产物字符（如空格→"Ġ"），
        # 多语言 vocab（Qwen2 等）直接用原始 unicode 字符（含中文）。
        # 若 vocab 中存在 "Ġ" 等 byte_encoder 特征字符，则启用字节映射模式。
        inst._byte_mode = any("Ġ" in k or "Ċ" in k for k in vocab)
        return inst

    def _get_pairs(self, word: tuple[str, ...]) -> set[tuple[str, str]]:
        return {(word[i], word[i + 1]) for i in range(len(word) - 1)}

    def _bpe(self, token: str) -> list[str]:
        """对单个被空格/正则切出的 token 做 BPE 合并。"""
        word = tuple(token)
        if len(word) <= 1:
            return list(word)
        pairs = self._get_pairs(word)
        while True:
            bigram = min(
                pairs,
                key=lambda p: self.bpe_ranks.get(p, float("inf")),
            )
            if bigram not in self.bpe_ranks:
                break
            first, second = bigram
            new_word: list[str] = []
            i = 0
            while i < len(word):
                try:
                    j = word.index(first, i)
                    new_word.extend(word[i:j])
                    i = j
                except ValueError:
                    new_word.extend(word[i:])
                    break
                if word[i] == first and i < len(word) - 1 and word[i + 1] == second:
                    new_word.append(first + second)
                    i += 2
                else:
                    new_word.append(word[i])
                    i += 1
            word = tuple(new_word)
            if len(word) == 1:
                break
            pairs = self._get_pairs(word)
        return list(word)

    def encode(self, text: str) -> list[int]:
        """将文本编码为 token id 列表（基于 GPT-2 风格的预切分）。

        自适应两种 vocab：
        * ``_byte_mode=True``（GPT-2 类，含 ``Ġ`` 等 byte_encoder 字符）：
          按字节经 ``byte_encoder`` 映射后做 BPE。
        * ``_byte_mode=False``（Qwen2 等多语言类，vocab 含原始 unicode）：
          直接以字符为单元做 BPE，空格/Zh 等保留原样。
        """
        import regex as re  # 与 GPT-2 一致的切词正则

        pat = re.compile(
            r"""'s|'t|'re|'ve|'m|'ll|'d|"""
            r""" ?\p{L}+|"""
            r""" ?\p{N}+|"""
            r""" ?[^\s\p{L}\p{N}]+|"""
            r"""\s+(?!\S)|"""
            r"""\s+"""
        )
        ids: list[int] = []
        unk = self.encoder.get("<|endoftext|>", 0)
        for token in re.findall(pat, text):
            if self._byte_mode:
                token_bytes = token.encode("utf-8")
                mapped = "".join(self.byte_encoder[b] for b in token_bytes)
                pieces = self._bpe(mapped)
            else:
                # 多语言模式：以字符为 BPE 单元，未登录字符逐字节兜底
                pieces = self._bpe(token)
                if not all(p in self.encoder for p in pieces):
                    pieces = []
                    for ch in token:
                        if ch in self.encoder:
                            pieces.append(ch)
                        else:
                            for b in ch.encode("utf-8"):
                                pieces.append(self.byte_encoder[b])
            for piece in pieces:
                ids.append(self.encoder.get(piece, unk))
        return ids

    def decode(self, ids: Iterable[int]) -> str:
        """将 token id 列表解码为文本。"""
        text = "".join(self.decoder.get(i, "") for i in ids)
        if self._byte_mode:
            out_bytes = bytearray(
                self.byte_decoder.get(c, ord(c)) for c in text
            )
            return out_bytes.decode("utf-8", errors="replace")
        # 多语言模式：直接拼接原始字符（vocab 已是原始 unicode）
        return text

    def count_tokens(self, text: str) -> int:
        """返回文本的精确 token 数。"""
        return len(self.encode(text))
