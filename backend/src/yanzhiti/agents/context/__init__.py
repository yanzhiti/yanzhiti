# -*- coding: utf-8 -*-
"""会话级分层滚动上下文（Scroll Context）。

向 QwenPaw v2.1.0 的 "Scroll Context" 能力学习：长对话不再依赖单一
summarize() 把历史压成一个摘要块（易丢细节），而是把一轮一轮的对话
持久化成分层结构：

    - 实时轮次 (live)：最近 N 轮，原样保留，保证对话连贯性；
    - 摘要轮次 (summary)：较早的轮次被折叠成周期性摘要；
    - 召回索引 (index)：每轮的关键词/向量召回索引，按需把"相关旧轮"
      重新注入上下文，实现长时对话连续性。

该模块与 ReMeLightMemoryManager 互补：ReMe 负责跨会话的"知识沉淀"，
ScrollContext 负责单会话内的"上下文窗口管理"。
"""
