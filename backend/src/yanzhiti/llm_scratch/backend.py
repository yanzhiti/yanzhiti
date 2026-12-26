# -*- coding: utf-8 -*-
"""从零 GPT 模型后端（复用 LLMs-from-scratch Ch4）桥接 YanZhiTi。

``FromScratchChatModel`` 实现 ``yanzhiticore.model.ChatModelBase`` 接口，
使一个纯 PyTorch 从零 GPT 模型能像其他模型一样被 Agent 调用。

注意：
* 这是**教学/实验后端**，默认不进入生产路径。
* 仅支持单轮文本补全（无工具调用、无多模态）。
* 通过 ``--model from-scratch-tiny`` 之类配置显式启用。

同时提供 ``AccurateTokenCountMixin``：复刻 Ch2 BPE，
覆盖 ``ChatModelBase.count_tokens``，替代基类 ``len(bytes)/4`` 估算。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, AsyncGenerator

import torch  # 从零模型推理需要

from pydantic import BaseModel, Field

from yanzhiticore.model._base import ChatModelBase
from yanzhiticore.model._model_response import ChatResponse
from yanzhiticore.model._model_usage import ChatUsage
from yanzhiticore.message import Msg, TextBlock, ToolCallBlock
from yanzhiticore.tool import ToolChoice
from yanzhiticore.credential import CredentialBase
from yanzhiticore._logging import logger

from ._gpt import GPTModel, GPTConfig
from ._tokenizer import BPETokenizer


class FromScratchChatModel(ChatModelBase):
    """从零 GPT 文本补全后端（教学用）。"""

    class Parameters(BaseModel):
        max_tokens: int = Field(default=256, gt=0)
        temperature: float = Field(default=0.0, ge=0.0, le=2.0)

    type: str = "from_scratch"

    def __init__(
        self,
        credential: CredentialBase | None = None,
        model: str = "from-scratch-tiny",
        parameters: "FromScratchChatModel.Parameters | None" = None,
        stream: bool = True,
        max_retries: int = 1,
        retry_delay: float = 0.0,
        context_size: int = 1024,
        device: str | None = None,
        tokenizer_dir: str | None = None,
    ) -> None:
        # 从零模型不需要真实 API credential，用一个空壳规避基类类型约束
        credential = credential or _NullCredential()

        super().__init__(
            credential=credential,
            model=model,
            parameters=parameters or self.Parameters(),
            stream=stream,
            max_retries=max_retries,
            retry_delay=retry_delay,
            context_size=context_size,
        )
        self.device = device or ("cuda" if _torch_available() else "cpu")
        self.tokenizer = BPETokenizer.from_yanzhiti_tokenizer(tokenizer_dir)
        self._model: GPTModel | None = None  # 懒加载 / 外部注入

    # -- 模型注入接口 -----------------------------------------------------
    def load_model(self, model: GPTModel) -> None:
        """注入一个已训练/已初始化的 GPTModel。"""
        self._model = model.to(self.device)
        self._model.eval()

    # -- 精确分词（Ch2，覆盖基类估算） -----------------------------------
    async def count_tokens(
        self, messages: list[Msg], tools: list[dict] | None,
    ) -> int:
        texts: list[str] = []
        for msg in messages:
            for block in msg.get_content_blocks():
                if isinstance(block, TextBlock):
                    texts.append(block.text)
                elif isinstance(block, ToolCallBlock):
                    texts.append(block.input)
        if tools:
            import json

            texts.append(json.dumps(tools, ensure_ascii=False))
        return sum(self.tokenizer.count_tokens(t) for t in texts)

    # -- 核心调用 ---------------------------------------------------------
    async def __call__(
        self,
        messages: list[Msg],
        tools: list[dict] | None = None,
        tool_choice: ToolChoice | None = None,
        **kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        """覆盖基类：``_call_api`` 是 async 生成器，基类 ``await`` 会误用。

        这里直接返回生成器对象（不 ``await``），调用方用
        ``gen = await model(...)`` 取得生成器后再 ``async for`` 遍历。
        """
        return self._call_api(
            self.model,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            **kwargs,
        )

    async def _call_api(
        self,
        model_name: str,
        messages: list[Msg],
        tools: list[dict] | None = None,
        tool_choice: ToolChoice | None = None,
        **kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        if self._model is None:
            raise RuntimeError(
                "FromScratchChatModel 尚未加载模型，请先调用 load_model() "
                "注入一个 GPTModel（可来自 llm_scratch._gpt 或 trainer 训练产物）。",
            )

        # 取最后一条消息作为 prompt（教学后端仅支持单轮文本）
        prompt = ""
        for block in messages[-1].get_content_blocks():
            if isinstance(block, TextBlock):
                prompt = block.text
        input_ids = self.tokenizer.encode(prompt)
        idx = (
            torch.tensor(input_ids, dtype=torch.long)
            .unsqueeze(0)
            .to(self.device)
        )
        max_new = kwargs.get("max_new_tokens", self.parameters.max_tokens)
        generated = generate(
            self._model, idx, max_new, self.context_size,
            temperature=self.parameters.temperature,
        )
        out_text = self.tokenizer.decode(generated[0].tolist()[len(input_ids):])

        usage = ChatUsage(
            input_tokens=len(input_ids),
            output_tokens=len(generated[0]) - len(input_ids),
            time=0.0,
        )
        response_id = uuid.uuid4().hex
        if self.stream:
            for i, ch in enumerate(out_text):
                yield ChatResponse(
                    id=response_id,
                    content=[TextBlock(text=ch)],
                    is_last=(i == len(out_text) - 1),
                    usage=usage,
                )
        else:
            yield ChatResponse(
                id=response_id,
                content=[TextBlock(text=out_text)],
                is_last=True,
                usage=usage,
            )


class _NullCredential(CredentialBase):
    """从零模型无需真实凭证，空壳实现。"""

    def __init__(self) -> None:
        pass


def _torch_available() -> bool:
    try:
        import torch  # noqa: F401

        return torch.cuda.is_available()
    except Exception:
        return False


# 避免顶层硬依赖 torch：延迟导入 generate
from ._gpt import generate  # noqa: E402


class AccurateTokenCountMixin:
    """Mixin：为任意 ``ChatModelBase`` 子类提供 Ch2 精确分词覆盖。

    用法：
        class MyModel(AccurateTokenCountMixin, SomeChatModel):
            ...
        MyModel.tokenizer_dir = "path/to/qwen2/tokenizer"
    """

    tokenizer_dir: str | None = None
    _acc_tokenizer: BPETokenizer | None = None

    async def count_tokens(
        self, messages: list[Msg], tools: list[dict] | None,
    ) -> int:
        if self._acc_tokenizer is None:
            self._acc_tokenizer = BPETokenizer.from_yanzhiti_tokenizer(
                self.tokenizer_dir,
            )
        texts: list[str] = []
        for msg in messages:
            for block in msg.get_content_blocks():
                if isinstance(block, TextBlock):
                    texts.append(block.text)
                elif isinstance(block, ToolCallBlock):
                    texts.append(block.input)
        if tools:
            import json

            texts.append(json.dumps(tools, ensure_ascii=False))
        return sum(self._acc_tokenizer.count_tokens(t) for t in texts)
