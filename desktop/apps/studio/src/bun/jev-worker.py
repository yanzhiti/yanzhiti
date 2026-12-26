#!/usr/bin/env python3
"""JEV（校准评估引擎）常驻 worker —— 把开源 reward model 变成「封闭选择题概率分布」服务。

为什么会有这个文件：YANZHITI DESK 的浏览器操作决策器（Policy Facade）与 MoA 进度
验证器都需要一个「给定上下文 + 候选集 → 校准概率分布」的评估器（原型为闭源 JEV
System One API）。这里用开源 Skywork-Reward-V2（Qwen3 序列分类头 reward model，
本仓库默认内置 Skywork/Skywork-Reward-V2-Qwen3-0.6B）在本地完整复刻该能力：
每个候选构造成一条 (user=prompt, assistant=candidate) 对话，RM 对每条各打一个
标量分数（reward head 单 token 前向），softmax 后即概率分布 —— 概率校准性正是
reward model 的训练目标，天然适合做决策置信度。

协议（stdout 逐行 JSON；stderr 保留 transformers/torch 日志，主进程转发）：
  <- load {"modelDir":"/abs/path/to/model"}
     -> {"type":"phase","phase":"loading","seconds":N}     # 每 2s 上报
     -> {"type":"loaded","seconds":N}
  <- score {"id":1,"prompt":"...","candidates":["...","..."]}
     -> {"type":"phase","phase":"scoring"}
     -> {"type":"scored","id":1,"scores":[1.2,-0.3,...],"seconds":0.8}
  <- status {"id":2}
     -> {"type":"status","id":2,"ready":true}
  <- quit

模型由主进程自行下载到本地目录（safetensors + tokenizer 全家桶），worker 只按
目录加载，不触发 transformers 内部任何联网下载（HF_HUB_OFFLINE=1），完全离线。
"""

import json
import os
import sys
import threading
import time

# 完全离线：transformers 在缺文件时宁可报错也不允许其回源下载。
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
# CPU 上避免 torch 抢占全部核导致主进程卡顿。
os.environ.setdefault("OMP_NUM_THREADS", "4")


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


_model = None
_tokenizer = None
_model_dir = None


def _load_model(req):
    global _model, _tokenizer, _model_dir
    model_dir = str(req.get("modelDir") or "")
    if not model_dir:
        raise ValueError("modelDir 未指定，请先下载 JEV 模型")
    if not os.path.isfile(os.path.join(model_dir, "config.json")):
        raise ValueError(f"JEV 模型未下载完成：{model_dir}（缺少 config.json）")
    weights = [f for f in os.listdir(model_dir) if f.endswith(".safetensors")]
    if not weights:
        raise ValueError(f"JEV 模型未下载完成：{model_dir}（缺少 safetensors 权重）")

    if _model is not None and _model_dir == model_dir:
        emit({"type": "loaded", "seconds": 0})
        return

    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    stop = threading.Event()

    def ticker():
        t0 = time.time()
        while not stop.wait(2.0):
            emit({"type": "phase", "phase": "loading", "seconds": round(time.time() - t0, 1)})

    threading.Thread(target=ticker, daemon=True).start()
    t0 = time.time()
    try:
        stop.set()
        # 序列分类头 RM（Qwen3ForSequenceClassification，num_labels=1）：
        # fp32 加载 —— CPU 上 bf16 matmul 在部分旧 torch 上会回退慢路径，0.6B 的
        # 内存代价（~2.4GB）桌面可接受，换数值稳定。
        _tokenizer = AutoTokenizer.from_pretrained(model_dir)
        _model = AutoModelForSequenceClassification.from_pretrained(
            model_dir, dtype=torch.float32
        )
        _model.eval()
        _model_dir = model_dir
        emit({"type": "loaded", "seconds": round(time.time() - t0, 1)})
    except Exception as e:
        _model = None
        _model_dir = None
        raise


def _score(req):
    global _model, _tokenizer
    if _model is None or _tokenizer is None:
        raise ValueError("模型未加载，请先发送 load")
    rid = req.get("id")
    prompt = str(req.get("prompt") or "")
    candidates = req.get("candidates") or []
    if not prompt:
        raise ValueError("prompt 不能为空")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("candidates 不能为空")

    import torch

    emit({"type": "phase", "phase": "scoring"})
    t0 = time.time()
    # 每个候选一条 (user, assistant) 对话 → RM chat template → pad 成一个 batch。
    # RM 是逐候选独立打分（无生成式模型的位置/顺序偏置），一次 batch 前向即可。
    tokenized = [
        _tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}, {"role": "assistant", "content": str(c)}],
            tokenize=True,
        )
        for c in candidates
    ]
    batch = _tokenizer.pad(
        [{"input_ids": ids} for ids in tokenized],
        padding=True,
        return_tensors="pt",
    )
    with torch.no_grad():
        logits = _model(**batch).logits
    # reward head 输出形状 (batch, 1)：取每行的标量分数。
    scores = [float(x) for x in logits.reshape(-1).tolist()]
    if len(scores) != len(candidates):
        raise ValueError(f"评分数量不匹配：{len(scores)} != {len(candidates)}")
    emit({"type": "scored", "id": rid, "scores": scores, "seconds": round(time.time() - t0, 2)})


def main():
    emit({"type": "boot"})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            emit({"type": "error", "message": f"无法解析指令：{line[:200]}"})
            continue
        msg = req.get("msg")
        try:
            if msg == "load":
                _load_model(req)
            elif msg == "score":
                _score(req)
            elif msg == "status":
                emit({
                    "type": "status",
                    "id": req.get("id"),
                    "ready": _model is not None,
                    "modelDir": _model_dir,
                })
            elif msg == "quit":
                emit({"type": "bye"})
                return
            else:
                emit({"type": "error", "message": f"未知指令：{msg}"})
        except Exception as e:
            # 单条指令失败不退出 worker（对齐 ppocr-worker 的容错约定）。
            emit({"type": "error", "id": req.get("id"), "message": str(e)[:500]})


if __name__ == "__main__":
    main()