"""
Hy-SimulMT-30B 音频编码器验证脚本。

验证：音频波形 → mel-spec → HYV3SpeechEncoder → embedding (2048-dim)。
不下载 60GB LLM，只验证音频编码器前向传播能否跑通。

用法：python hy-simulmt-audio-test.py [--device xpu|cpu]
"""
import argparse, json, math, os, sys, time

import torch
import torch.nn as nn
import torch.nn.functional as F
from safetensors import safe_open

HOME = os.path.expanduser("~")
AUDIO_TOWER = os.path.join(
    HOME, ".cache/hf-simulmt/models--tencent--Hy-SimulMT-30B-A3B-Interleave",
    "snapshots/e988e52e19ec4002e2763ec46fdff997c68fe859/model-audio-tower.safetensors",
)
CONFIG_CACHE = os.path.join(
    HOME, ".cache/hf-test/models--tencent--Hy-SimulMT-30B-A3B-Interleave",
    "snapshots/e988e52e19ec4002e2763ec46fdff997c68fe859/config.json",
)


def load_audio_config():
    with open(CONFIG_CACHE, encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg["audio_config"]


def load_weights(device):
    weights = {}
    with safe_open(AUDIO_TOWER, framework="pt") as st:
        for k in st.keys():
            weights[k] = st.get_tensor(k).to(device)
    return weights


class HYV3SpeechEncoder(nn.Module):
    """Hy-SimulMT 音频编码器：conv2d 前端 + Whisper 风格 Transformer + 投影。

    权重结构（来自 model-audio-tower.safetensors，403 张量，bfloat16）：
      speech_encoder.conv2d1/2/3   : Conv2d(3×3, stride 2 推断) 1→480→480→480
      speech_encoder.conv_out      : Linear(7680→1024)  # 7680 = 480 * 16
      speech_encoder.layers.0..23  : Whisper encoder layer (self_attn + ffn + 2×layernorm)
      speech_encoder.ln_post       : LayerNorm(1024)
      speech_encoder.proj1/proj2   : Linear(1024→1024) → Linear(1024→2048)
      speech_adapter.layers.0/3/4  : MLP(4096→2048→2048) + LayerNorm(2048)
    """

    def __init__(self, weights, audio_config):
        super().__init__()
        self.cfg = audio_config
        d = audio_config["d_model"]          # 1024
        n_heads = audio_config["encoder_attention_heads"]  # 16
        n_layers = audio_config["encoder_layers"]          # 24
        ffn_dim = audio_config["encoder_ffn_dim"]          # 4096
        out_dim = audio_config["output_dim"]   # 2048
        ds = audio_config["downsample_hidden_size"]  # 480
        self.n_heads = n_heads
        self.head_dim = d // n_heads

        se = "audio_tower.speech_encoder."
        self.conv2d1 = nn.Conv2d(1, ds, 3, stride=2, padding=1)
        self.conv2d2 = nn.Conv2d(ds, ds, 3, stride=2, padding=1)
        self.conv2d3 = nn.Conv2d(ds, ds, 3, stride=2, padding=1)
        self.conv2d1.weight.data = weights[se + "conv2d1.weight"]
        self.conv2d1.bias.data = weights[se + "conv2d1.bias"]
        self.conv2d2.weight.data = weights[se + "conv2d2.weight"]
        self.conv2d2.bias.data = weights[se + "conv2d2.bias"]
        self.conv2d3.weight.data = weights[se + "conv2d3.weight"]
        self.conv2d3.bias.data = weights[se + "conv2d3.bias"]
        self.conv_out = nn.Linear(ds * 16, d)  # 7680 → 1024
        self.conv_out.weight.data = weights[se + "conv_out.weight"]
        if (se + "conv_out.bias") in weights:
            self.conv_out.bias.data = weights[se + "conv_out.bias"]

        self.layers = nn.ModuleList()
        for i in range(n_layers):
            layer = {
                "q_proj": nn.Linear(d, d), "k_proj": nn.Linear(d, d),
                "v_proj": nn.Linear(d, d), "out_proj": nn.Linear(d, d),
                "self_attn_layer_norm": nn.LayerNorm(d),
                "fc1": nn.Linear(d, ffn_dim), "fc2": nn.Linear(ffn_dim, d),
                "final_layer_norm": nn.LayerNorm(d),
            }
            p = se + f"layers.{i}."
            attn_prefix = {"q_proj": "self_attn.", "k_proj": "self_attn.",
                           "v_proj": "self_attn.", "out_proj": "self_attn."}
            for name, mod in layer.items():
                prefix = attn_prefix.get(name, "")
                mod.weight.data = weights[p + prefix + name + ".weight"]
                mod.bias.data = weights[p + prefix + name + ".bias"]
            self.layers.append(nn.ModuleDict(layer))

        self.ln_post = nn.LayerNorm(d)
        self.ln_post.weight.data = weights[se + "ln_post.weight"]
        self.ln_post.bias.data = weights[se + "ln_post.bias"]
        self.proj1 = nn.Linear(d, d)
        self.proj1.weight.data = weights[se + "proj1.weight"]
        self.proj1.bias.data = weights[se + "proj1.bias"]
        self.proj2 = nn.Linear(d, out_dim)
        self.proj2.weight.data = weights[se + "proj2.weight"]
        self.proj2.bias.data = weights[se + "proj2.bias"]

        spe_key = se + "sinusoid_pos_embd"
        if spe_key in weights:
            self.register_buffer("pos_embd", weights[spe_key])
        else:
            max_pos = audio_config.get("max_source_positions", 1500)
            self.register_buffer("pos_embd", self._build_sinusoid(max_pos, d))

    @staticmethod
    def _build_sinusoid(max_pos, d):
        pe = torch.zeros(max_pos, d)
        position = torch.arange(0, max_pos, dtype=torch.float32).unsqueeze(1)
        div_term = torch.exp(torch.arange(0, d, 2, dtype=torch.float32) * (-math.log(10000.0) / d))
        pe[:, 0::2] = torch.sin(position * div_term)
        pe[:, 1::2] = torch.cos(position * div_term)
        return pe

    def forward(self, mel_spec):
        """mel_spec: (batch, 128, T_mel) → embedding (batch, T_out, 2048)."""
        b, n_mel, t = mel_spec.shape
        x = mel_spec.unsqueeze(1)  # (b, 1, 128, T)
        x = F.gelu(self.conv2d1(x))
        x = F.gelu(self.conv2d2(x))
        x = F.gelu(self.conv2d3(x))
        # x: (b, 480, mel', T') — mel' 应为 16
        x = x.permute(0, 3, 1, 2).reshape(b, -1, x.shape[1] * x.shape[2])
        x = self.conv_out(x)  # (b, T', 1024)

        t_out = x.shape[1]
        if t_out <= self.pos_embd.shape[0]:
            x = x + self.pos_embd[:t_out].unsqueeze(0).to(x.dtype).to(x.device)
        else:
            print(f"  WARN: t_out={t_out} > max_pos={self.pos_embd.shape[0]}, skipping pos embd")

        for layer in self.layers:
            h = layer["self_attn_layer_norm"](x)
            q = layer["q_proj"](h).view(b, t_out, self.n_heads, self.head_dim).transpose(1, 2)
            k = layer["k_proj"](h).view(b, t_out, self.n_heads, self.head_dim).transpose(1, 2)
            v = layer["v_proj"](h).view(b, t_out, self.n_heads, self.head_dim).transpose(1, 2)
            attn = F.scaled_dot_product_attention(q, k, v)
            attn = attn.transpose(1, 2).reshape(b, t_out, -1)
            x = x + layer["out_proj"](attn)
            h = layer["final_layer_norm"](x)
            x = x + layer["fc2"](F.gelu(layer["fc1"](h)))

        x = self.ln_post(x)
        x = self.proj2(F.gelu(self.proj1(x)))
        return x  # (b, T', 2048)


def make_test_audio(duration_s=3.0, sr=16000):
    """生成短测试音频（多频率正弦波模拟语音）。"""
    n = int(duration_s * sr)
    t = torch.arange(n, dtype=torch.float32) / sr
    audio = 0.3 * torch.sin(2 * math.pi * 200 * t)
    audio += 0.2 * torch.sin(2 * math.pi * 800 * t)
    audio += 0.1 * torch.sin(2 * math.pi * 2000 * t)
    envelope = torch.sin(math.pi * t / duration_s).clamp(min=0)
    return audio * envelope


def extract_mel(audio, device):
    """用 WhisperFeatureExtractor 提取 mel-spec。"""
    from transformers import WhisperFeatureExtractor
    fe = WhisperFeatureExtractor(
        feature_size=128, sampling_rate=16000, hop_length=160, n_fft=400,
        chunk_length=30, n_samples=480000, padding_value=0.0,
        return_attention_mask=True, dither=0.0, nb_max_frames=3000,
    )
    features = fe(audio.numpy(), sampling_rate=16000, return_tensors="pt")
    mel = features["input_features"].to(device)  # (1, 128, T_mel)
    return mel


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", default="xpu", choices=["xpu", "cpu"])
    args = parser.parse_args()

    device_name = args.device
    if device_name == "xpu" and not torch.xpu.is_available():
        print("XPU 不可用，回退到 CPU")
        device_name = "cpu"
    device = torch.device(device_name)
    print(f"设备: {device}")
    if device_name == "xpu":
        print(f"  {torch.xpu.get_device_name(0)}")

    print("\n1. 加载 audio_config...")
    audio_cfg = load_audio_config()
    print(f"  d_model={audio_cfg['d_model']} layers={audio_cfg['encoder_layers']} "
          f"heads={audio_cfg['encoder_attention_heads']} sample_rate={audio_cfg['sample_rate']}")

    print("\n2. 加载 audio-tower 权重...")
    t0 = time.time()
    weights = load_weights(device)
    print(f"  {len(weights)} 张量, {time.time()-t0:.1f}s")
    has_spe = "audio_tower.speech_encoder.sinusoid_pos_embd" in weights
    print(f"  sinusoid_pos_embd: {'存在' if has_spe else '不存在(将构建)'}")

    print("\n3. 构建 HYV3SpeechEncoder...")
    encoder = HYV3SpeechEncoder(weights, audio_cfg).to(device).to(torch.bfloat16)
    encoder.eval()
    n_params = sum(p.numel() for p in encoder.parameters())
    print(f"  参数量: {n_params/1e6:.1f}M")

    print("\n4. 生成测试音频 + 提取 mel-spec...")
    audio = make_test_audio(duration_s=3.0, sr=16000)
    print(f"  音频: {audio.shape[0]} samples ({audio.shape[0]/16000:.1f}s)")
    mel = extract_mel(audio, device)
    print(f"  mel-spec: {tuple(mel.shape)} dtype={mel.dtype}")

    print("\n5. 前向传播...")
    mel = mel.to(torch.bfloat16)
    t0 = time.time()
    with torch.no_grad():
        embedding = encoder(mel)
    elapsed = time.time() - t0
    print(f"  输出 embedding: {tuple(embedding.shape)} dtype={embedding.dtype}")
    print(f"  耗时: {elapsed:.3f}s")
    print(f"  值范围: min={embedding.float().min():.4f} max={embedding.float().max():.4f} "
          f"mean={embedding.float().mean():.4f} std={embedding.float().std():.4f}")
    print(f"  前 5 个值: {embedding.float().flatten()[:5].tolist()}")

    print("\n✅ 音频编码器前向传播成功！")
    print(f"  音频 {audio.shape[0]/16000:.1f}s → {embedding.shape[1]} 个 token × {embedding.shape[2]} 维")
    print(f"  下采样率: {audio.shape[0]/16000:.1f}s 音频 → {embedding.shape[1]} tokens "
          f"= {audio.shape[0]/embedding.shape[1]:.1f} samples/token "
          f"= {audio.shape[0]/16000/embedding.shape[1]*1000:.1f} ms/token")


if __name__ == "__main__":
    main()