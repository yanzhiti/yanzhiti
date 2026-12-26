# -*- coding: utf-8 -*-
"""数据集自动标注（DiffSynth-WebUI Auto-Caption 范式移植）。

对图像数据集批量生成描述，产出 DiffSynth 风格的 ``metadata.jsonl``
（每行 ``{"file": 相对路径, "caption": 描述}``），供下游训练任务直接
消费；标注模型为任意 OpenAI 兼容多模态端点（含本地 LM Studio /
Ollama / 云端 Provider）。

设计要点：

- 纯标准库 HTTP（与 ``auto_evolve.engine.llm_rsi.LlmClient`` 同款
  思路），不新增依赖；
- 并发受信号量限制，失败样本记录错误而非中断整批；
- 视频等暂不支持的多模态类型跳过并记入 skipped。
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

IMAGE_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
}

DEFAULT_PROMPT = (
    "用一句中文客观描述这张图片的主体、场景与风格，"
    "不超过 60 字，不要出现'图中'字样。"
)


class CaptionError(Exception):
    pass


class CaptionClient:
    """极简 OpenAI 兼容多模态标注客户端（阻塞式，配合线程池使用）。"""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout: float = 120,
        max_retries: int = 1,
        prompt: str = DEFAULT_PROMPT,
    ):
        if not base_url or not model:
            raise CaptionError("base_url and model are required")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key or "local"
        self.timeout = timeout
        self.max_retries = max_retries
        self.prompt = prompt

    def _data_url(self, path: Path) -> str:
        suffix = path.suffix.lower().lstrip(".")
        mime = "jpeg" if suffix in ("jpg", "jpeg") else suffix
        raw = path.read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        return f"data:image/{mime};base64,{b64}"

    def caption_image(self, path: Path) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": self.prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": self._data_url(path)},
                        },
                    ],
                },
            ],
            "max_tokens": 200,
            "temperature": 0.2,
        }
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                req = urllib.request.Request(url, data=data, headers=headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                content = body["choices"][0]["message"]["content"]
                text = str(content).strip()
                if text:
                    return text
                last_error = CaptionError("empty caption response")
            except (urllib.error.HTTPError, urllib.error.URLError,
                    KeyError, IndexError, ValueError) as exc:
                last_error = exc
        raise CaptionError(f"caption failed for {path.name}: {last_error}")


def from_env() -> tuple[str, str, str]:
    """Read caption provider config from environment variables."""
    return (
        os.environ.get("YANZHITI_CAPTION_BASE_URL", ""),
        os.environ.get("YANZHITI_CAPTION_MODEL", ""),
        os.environ.get("YANZHITI_CAPTION_API_KEY", ""),
    )


async def build_metadata_jsonl(
    input_dir: str | Path,
    out_path: str | Path,
    client: Optional[CaptionClient] = None,
    pattern: str = "**/*",
    concurrency: int = 4,
    limit: Optional[int] = None,
) -> dict:
    """批量标注 ``input_dir`` 下图片并写出 metadata.jsonl。

    未传 client 时从环境变量构造；环境变量缺失则抛 CaptionError。
    返回统计：{total, captioned, failed, skipped}。
    """
    input_dir = Path(input_dir)
    out_path = Path(out_path)
    if not input_dir.is_dir():
        raise CaptionError(f"input dir not found: {input_dir}")
    if client is None:
        base_url, model, api_key = from_env()
        client = CaptionClient(base_url=base_url, model=model, api_key=api_key)

    images = sorted(
        p
        for p in input_dir.glob(pattern)
        if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES
    )
    skipped = [
        str(p.relative_to(input_dir))
        for p in input_dir.glob(pattern)
        if p.is_file() and p.suffix.lower() not in IMAGE_SUFFIXES
    ]
    if limit is not None:
        images = images[:limit]

    sem = asyncio.Semaphore(max(1, concurrency))
    out_path.parent.mkdir(parents=True, exist_ok=True)

    results: list[tuple[str, str | None, str | None]] = []

    async def _one(path: Path) -> None:
        rel = str(path.relative_to(input_dir))
        async with sem:
            try:
                caption = await asyncio.to_thread(client.caption_image, path)
                results.append((rel, caption, None))
            except Exception as exc:  # 单样本失败不中断整批
                results.append((rel, None, str(exc)))

    await asyncio.gather(*(_one(p) for p in images))

    ok = [(r, c) for r, c, e in results if c]
    bad = [(r, e) for r, c, e in results if c is None]
    with out_path.open("w", encoding="utf-8") as fh:
        for rel, caption in sorted(ok):
            fh.write(
                json.dumps(
                    {"file": rel, "caption": caption},
                    ensure_ascii=False,
                )
                + "\n",
            )

    return {
        "total": len(results),
        "captioned": len(ok),
        "failed": [{"file": r, "error": e} for r, e in bad],
        "skipped_count": len(skipped),
        "out": str(out_path),
    }
