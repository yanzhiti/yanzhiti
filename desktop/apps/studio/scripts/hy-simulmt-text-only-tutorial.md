# 制作 Hy-SimulMT text-only GGUF 教程

> 通俗版：把官方 GGUF 里"听不懂音频"的那部分权重删掉，只留"会翻译的文字大脑"，让 llama.cpp 能轻装上阵。

---

## 一、为什么要自己造这个文件？

官方提供的 `Hy-SimulMT-30B-A3B-Interleave-GGUF` 是一个"全家桶"GGUF，里面同时打包了两样东西：

| 部分             | 张量名前缀                                | 作用                         | 大小占比              |
| ---------------- | ----------------------------------------- | ---------------------------- | --------------------- |
| **LLM 文字大脑** | `token_embd` / `blk.*` / `output_norm` 等 | 真正做翻译推理的语言模型     | 主体（约 766 个张量） |
| **音频编码器**   | `a.*`、`mm.a.*`、`clip.*`                 | 把语音波形变成模型能懂的向量 | 一部分                |

**问题来了**：llama.cpp 官方目前**不原生支持** Hy-SimulMT 的音频前端（官方 PR #31198 还没合并）。如果你直接把全家桶喂给 llama.cpp，它会：

- 要么报错不认识 `a.*` 张量；
- 要么硬塞进显存，白白占几个 GB，却根本用不上音频部分。

**我们的解法**：把音频编码器张量从 GGUF 里**裁掉**，只留 LLM 文字大脑 → 这就是 `*-text-only.gguf`。音频部分改用我们自己写的 `AudioTower`（跑在 Intel XPU 上）单独加载，推理时把音频向量手动"塞进"LLM 的 embedding 序列里。

所以 `text-only.gguf` **网上下载不到**，只能本地造。

---

## 二、造之前要准备什么

### 1. 下载官方原版 GGUF

从 HuggingFace 镜像站下载（国内访问 hf-mirror.com 更快）：

```
https://hf-mirror.com/tencent/Hy-SimulMT-30B-A3B-Interleave-GGUF
```

需要的文件：`Hy-SimulMT-30B-A3B-Interleave-Q4_K_M.gguf`（Q4_K_M 量化，约 18GB）

放到 LM Studio 的模型目录（脚本默认路径）：

```
Windows: C:\Users\<你的用户名>\.lmstudio\models\tencent\Hy-SimulMT-30B-A3B-Interleave-GGUF\
Linux:   ~/.lmstudio/models/tencent/Hy-SimulMT-30B-A3B-Interleave-GGUF/
```

> 也可以放别处，但要同步修改脚本第 11-14 行的 `SRC` 路径。

### 2. 装两个 Python 包

```bash
pip install gguf numpy
```

- `gguf`：读写 GGUF 二进制格式的库（llama.cpp 官方包）
- `numpy`：处理张量数据

### 3. 确认磁盘空间

原版 ~18GB + 裁剪产物 ~16GB，临时需要 ~34GB 可用空间。C 盘紧张的话把模型目录放 D 盘或 Z 盘，改脚本路径即可。

---

## 三、动手造（一步到位）

### 方式 A：直接跑现成脚本

脚本位置：`apps/studio/scripts/hy-simulmt-make-text-only.py`

```bash
python apps/studio/scripts/hy-simulmt-make-text-only.py
```

预期输出：

```
1. 读取原始 GGUF: Hy-SimulMT-30B-A3B-Interleave-Q4_K_M.gguf
   8xx tensors, xx fields (xx.xs)
   LLM tensors: 766
   non-clip fields: xx

2. 构建并写入 text-only GGUF: Hy-SimulMT-30B-A3B-Interleave-Q4_K_M-text-only.gguf
     100/766...
     200/766...
     ...
   完成 (xx.xs), 大小: xx.xx GB
```

跑完在同目录下得到 `Hy-SimulMT-30B-A3B-Interleave-Q4_K_M-text-only.gguf`。

### 方式 B：想换量化或换模型

脚本第 11-18 行改两个路径即可：

```python
SRC = "你的原版 GGUF 路径"
DST = "你想输出的 text-only 路径"
```

裁剪逻辑是通用的：只要张量名以 `a.` / `mm.a.` 开头就当成音频删掉，以 `clip.` / `GGUF.` 开头的元数据字段也删掉，其余全留。换 Q8、Q5_K_M 量化都一样适用。

---

## 四、脚本到底干了什么（通俗图解）

```
原版 GGUF（全家桶）
┌─────────────────────────────────────┐
│ 文件头: "GGUF" + 版本号              │
│ 张量个数 / 元数据字段个数             │
│ 元数据区:                            │
│   ├─ general.* (模型通用信息)  ← 保留 │
│   ├─ tokenizer.* (分词器)      ← 保留 │
│   ├─ clip.* (音频编码器配置)   ← 删除 │
│   └─ GGUF.* (内部统计)         ← 删除 │
│ 张量信息区:                          │
│   ├─ token_embd.weight        ← 保留 │
│   ├─ blk.0.* ~ blk.N.* (LLM层)← 保留 │
│   ├─ a.* (音频编码器权重)      ← 删除 │
│   └─ mm.a.* (多模态适配器)     ← 删除 │
│ 张量数据区: (同上，只留 LLM 的)       │
└─────────────────────────────────────┘
                ↓ 裁剪
text-only GGUF（纯文字大脑）
┌─────────────────────────────────────┐
│ 文件头: "GGUF" + 版本号 3            │
│ 张量个数 = 766 / 元数据字段个数       │
│ 元数据区: 只剩 general.* + tokenizer.*│
│ 张量信息区: 只剩 LLM 的 766 个        │
│ 张量数据区: 只剩 LLM 的权重           │
└─────────────────────────────────────┘
```

**关键三步**（对应脚本 `main()` 函数）：

1. **读原版**（第 80 行）：`gguf.GGUFReader` 打开原文件，列出全部张量和元数据。
2. **挑 LLM 张量**（第 83-88 行）：遍历所有张量，名字以 `a.` 或 `mm.a.` 开头的跳过，其余收进 `llm_tensors` 列表。
3. **写新文件**（第 132-153 行）：
   - 写文件头 `GGUF` + 版本 3 + 张量数 + 字段数；
   - 写元数据（排序后逐个写 key+类型+值）；
   - 写每个张量的信息（名字+形状+类型+数据偏移）；
   - 写张量数据本体，**分块 64MB 写**（避免 Windows 上 memmap 的 tofile 坑）；
   - 每个张量之间按 `GGUF_DEFAULT_ALIGNMENT`（通常 32 字节）补零对齐。

---

## 五、验证造出来的文件能用

### 1. 看文件头对不对

```bash
python -c "import gguf; r=gguf.GGUFReader(r'你的text-only路径'); print('tensors:', len(r.tensors)); print('fields:', len(r.fields)); print('前5个张量:', [t.name for t in r.tensors[:5]])"
```

正常应该看到 766 个张量，且**没有** `a.` / `mm.a.` 开头的。

### 2. 用 llama-cpp-python 加载

```bash
python -c "from llama_cpp import Llama; m=Llama(model_path=r'你的text-only路径', n_ctx=4096, n_gpu_layers=40); print('OK, embd=', m.n_embd(), 'vocab=', m._n_vocab)"
```

能正常打印 embedding 维度和词表大小就说明文件结构没坏。

### 3. 接入同传 worker 端到端

把 `simul-audio-worker.py` 的 `load` 消息里 `gguf` 字段指向新造的 text-only 路径，跑一次 `translate` 消息，能出译文就全通了。

---

## 六、常见坑

| 现象                                          | 原因                        | 解决                                                                          |
| --------------------------------------------- | --------------------------- | ----------------------------------------------------------------------------- |
| `ModuleNotFoundError: gguf`                   | 没装 gguf 包                | `pip install gguf`                                                            |
| 写到一半报 `NoSpaceLeft`                      | 磁盘满                      | 清 Temp 或换盘，改脚本 `DST` 路径                                             |
| 写出来的文件 llama.cpp 加载报 `invalid magic` | 文件头写坏了                | 确认脚本第 133-136 行写的是 `b"GGUF"` + 版本3 + 张量数 + 字段数，没改过就别动 |
| 张量数不是 766                                | 原版量化不同，张量数会略变  | 正常，只要确认没有 `a.` 开头的就行                                            |
| Windows 上 `tofile` 卡死或崩                  | memmap 大文件 tofile 有 bug | 脚本已用 64MB 分块 write 规避，别改回 tofile                                  |
| 裁剪后显存没明显下降                          | 音频张量本就不大            | 主要省的是加载时间和避免 llama.cpp 报错，不是显存                             |

---

## 七、和官方路径的关系

| 路径                     | 用什么 GGUF                        | 音频怎么处理                                  |
| ------------------------ | ---------------------------------- | --------------------------------------------- |
| 官方 vLLM                | 不用 GGUF，用 BF16/FP8 safetensors | vLLM 原生多模态，模型内部自动跑音频编码器     |
| 官方 llama.cpp（未合并） | 用原版全家桶 GGUF                  | llama.cpp 内部跑音频编码器（PR 合并后）       |
| **我们这条路**           | **用 text-only GGUF**              | **AudioTower 单独跑在 XPU，手动拼 embedding** |

所以这个裁剪步骤是"自研绕过官方后端"路线的专属产物。如果将来官方 llama.cpp PR 合并了，或你改用华为云 NVIDIA + vLLM，就不需要造这个文件了。

---

## 八、相关文件速查

| 文件                                   | 作用                                              |
| -------------------------------------- | ------------------------------------------------- |
| `scripts/hy-simulmt-make-text-only.py` | 裁剪脚本（本教程主角）                            |
| `src/bun/simul-audio-worker.py`        | 同传推理 worker，加载 text-only GGUF + AudioTower |
| `scripts/hy-simulmt-embd-test.py`      | 验证 embedding 拼接正确性                         |
| `scripts/hy-simulmt-e2e-test.py`       | 端到端同传测试                                    |
| `scripts/hy-simulmt-audio-test.py`     | 音频前端单独测试                                  |
| `scripts/start-simul-mt-30b.ts`        | 一键启动 30B 同传的脚本，默认路径就是 text-only   |
