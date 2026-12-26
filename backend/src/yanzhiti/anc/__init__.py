# -*- coding: utf-8 -*-
"""ANC（Agent-Native Cloud）客户端 —— 本实例接入组织云的通道。

设计原则（不可动摇）：

* **Local-First。** 云端不可达时一切照常工作，同步只是增强。本模块的每个
  公开方法都保证不抛异常到调用方——同步失败绝不能让用户的一次对话失败。
* **传增量不传原始。** 上行的是语义化的经验统计与原则断言，**代码、文件
  内容、对话原文永不出机**。脱敏在本地完成，见 :mod:`.privacy`。
* **云端建议，本地裁决。** 同伴知识必须过本地门禁才能采纳。
"""

from .client import ANCClient, get_anc_client
from .config import ANCConfig, get_anc_config

__all__ = [
    "ANCClient",
    "get_anc_client",
    "ANCConfig",
    "get_anc_config",
]
