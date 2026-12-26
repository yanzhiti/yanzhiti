"""
TDD测试: KVCacheCompressor KV缓存压缩器

灵感来源: FlashAccel论文 + KIVI/GearKV等KV缓存压缩研究
- 量化(Quantization): float32→float16/int8，减少内存占用
- 剪枝(Pruning): 移除注意力权重低的token对应KV
- 合并(Merge): 相邻相似token的KV合并
- 压缩率追踪和统计

测试覆盖:
1. 量化压缩: float32→float16/int8
2. 剪枝压缩: 基于注意力权重的token剪枝
3. 合并压缩: 相邻相似token合并
4. 压缩/解压往返测试
5. 压缩率统计
"""

import struct
import tempfile
import shutil
import pytest

from dual_model_gateway.kv_cache_compressor import KVCacheCompressor


class TestKVCacheCompressorQuantization:
    """量化压缩测试"""

    def setup_method(self):
        self.compressor = KVCacheCompressor()

    def test_quantize_float16_roundtrip(self):
        """float32→float16量化+解压往返"""
        # 创建float32数据
        original = struct.pack("4f", 1.0, 2.5, -3.7, 0.0)
        compressed = self.compressor.quantize(original, target_dtype="float16")
        decompressed = self.compressor.dequantize(compressed, source_dtype="float16")

        # float16精度约3位有效数字
        original_vals = struct.unpack("4f", original)
        decompressed_vals = struct.unpack("4f", decompressed)
        for orig, decomp in zip(original_vals, decompressed_vals):
            assert orig == pytest.approx(decomp, abs=0.01)

    def test_quantize_int8_roundtrip(self):
        """float32→int8量化+解压往返"""
        # 创建float32数据（范围[-1, 1]）
        original = struct.pack("4f", 0.5, -0.3, 0.8, -1.0)
        compressed = self.compressor.quantize(original, target_dtype="int8")
        decompressed = self.compressor.dequantize(compressed, source_dtype="int8")

        # int8精度较低，允许较大误差
        original_vals = struct.unpack("4f", original)
        decompressed_vals = struct.unpack("4f", decompressed)
        for orig, decomp in zip(original_vals, decompressed_vals):
            assert orig == pytest.approx(decomp, abs=0.05)

    def test_quantize_float16_reduces_size(self):
        """float16量化减少50%大小"""
        original = struct.pack("8f", *[1.0] * 8)  # 32 bytes
        compressed = self.compressor.quantize(original, target_dtype="float16")
        assert len(compressed) < len(original)
        # float16 = 原始50%大小
        assert len(compressed) == len(original) // 2

    def test_quantize_int8_reduces_size(self):
        """int8量化减少75%大小"""
        original = struct.pack("8f", *[0.5] * 8)  # 32 bytes
        compressed = self.compressor.quantize(original, target_dtype="int8")
        assert len(compressed) < len(original)
        # int8 = 原始25%大小
        assert len(compressed) == len(original) // 4

    def test_quantize_empty_data(self):
        """空数据量化返回空"""
        result = self.compressor.quantize(b"", target_dtype="float16")
        assert result == b""

    def test_quantize_unsupported_dtype_raises(self):
        """不支持的dtype抛出ValueError"""
        original = struct.pack("4f", 1.0, 2.0, 3.0, 4.0)
        with pytest.raises(ValueError, match="Unsupported target_dtype"):
            self.compressor.quantize(original, target_dtype="float64")


class TestKVCacheCompressorPruning:
    """剪枝压缩测试"""

    def setup_method(self):
        self.compressor = KVCacheCompressor()

    def test_prune_by_attention_weights(self):
        """基于注意力权重的token剪枝"""
        # 8个token的KV数据，每个token 4字节
        kv_data = struct.pack("8f", 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0)
        # 注意力权重：前4个token权重高，后4个低
        attention_weights = [0.9, 0.8, 0.7, 0.6, 0.1, 0.05, 0.02, 0.01]

        pruned = self.compressor.prune(
            kv_data=kv_data,
            attention_weights=attention_weights,
            token_size=4,  # 每token 4字节
            prune_ratio=0.5,  # 剪掉50%（4个token）
        )
        # 应保留4个高权重token
        assert len(pruned) < len(kv_data)
        # 保留的token数 = 4
        remaining_tokens = len(pruned) // 4
        assert remaining_tokens == 4

    def test_prune_preserves_high_weight_tokens(self):
        """剪枝保留高权重token"""
        kv_data = struct.pack("4f", 10.0, 20.0, 30.0, 40.0)
        attention_weights = [0.1, 0.9, 0.2, 0.8]

        pruned = self.compressor.prune(
            kv_data=kv_data,
            attention_weights=attention_weights,
            token_size=4,
            prune_ratio=0.5,  # 剪掉2个
        )
        # 保留的应是权重0.9和0.8的token
        pruned_vals = struct.unpack(f"{len(pruned)//4}f", pruned)
        assert 20.0 in pruned_vals  # 权重0.9
        assert 40.0 in pruned_vals  # 权重0.8

    def test_prune_zero_ratio_returns_original(self):
        """prune_ratio=0返回原始数据"""
        kv_data = struct.pack("4f", 1.0, 2.0, 3.0, 4.0)
        attention_weights = [0.5, 0.5, 0.5, 0.5]

        pruned = self.compressor.prune(
            kv_data=kv_data,
            attention_weights=attention_weights,
            token_size=4,
            prune_ratio=0.0,
        )
        assert pruned == kv_data

    def test_prune_mismatched_lengths_raises(self):
        """token数与权重数不匹配抛出ValueError"""
        kv_data = struct.pack("4f", 1.0, 2.0, 3.0, 4.0)
        attention_weights = [0.5, 0.5]  # 只有2个权重

        with pytest.raises(ValueError, match="Mismatch"):
            self.compressor.prune(
                kv_data=kv_data,
                attention_weights=attention_weights,
                token_size=4,
                prune_ratio=0.5,
            )


class TestKVCacheCompressorMerge:
    """合并压缩测试"""

    def setup_method(self):
        self.compressor = KVCacheCompressor()

    def test_merge_similar_adjacent_tokens(self):
        """合并相邻相似token"""
        # 4个token，前两个相似，后两个相似
        kv_data = struct.pack("4f", 1.0, 1.01, 5.0, 5.01)
        merged = self.compressor.merge(
            kv_data=kv_data,
            token_size=4,
            similarity_threshold=0.05,  # 5%相似度阈值
        )
        # 前两个合并为1个，后两个合并为1个 → 2个token
        assert len(merged) == 8  # 2 tokens * 4 bytes

    def test_merge_no_similar_tokens(self):
        """无相似token时不合并"""
        kv_data = struct.pack("4f", 1.0, 10.0, 100.0, 1000.0)
        merged = self.compressor.merge(
            kv_data=kv_data,
            token_size=4,
            similarity_threshold=0.05,
        )
        # 差异太大，不合并
        assert len(merged) == len(kv_data)

    def test_merge_empty_data(self):
        """空数据合并返回空"""
        result = self.compressor.merge(b"", token_size=4, similarity_threshold=0.05)
        assert result == b""


class TestKVCacheCompressorStats:
    """压缩统计测试"""

    def setup_method(self):
        self.compressor = KVCacheCompressor()

    def test_compression_stats_tracking(self):
        """压缩统计追踪"""
        original = struct.pack("8f", *[0.5] * 8)
        compressed = self.compressor.quantize(original, target_dtype="int8")

        stats = self.compressor.get_stats()
        assert stats["total_compressions"] >= 1
        assert stats["total_original_bytes"] >= len(original)
        assert stats["total_compressed_bytes"] >= len(compressed)
        assert 0 < stats["avg_compression_ratio"] <= 1.0

    def test_compression_ratio_calculation(self):
        """压缩率计算"""
        original = struct.pack("8f", *[0.5] * 8)  # 32 bytes
        self.compressor.quantize(original, target_dtype="int8")  # 8 bytes

        stats = self.compressor.get_stats()
        # int8: 8/32 = 0.25
        assert stats["avg_compression_ratio"] == pytest.approx(0.25, abs=0.01)

    def test_stats_structure(self):
        """统计结构完整"""
        stats = self.compressor.get_stats()
        expected_keys = [
            "total_compressions",
            "total_original_bytes",
            "total_compressed_bytes",
            "avg_compression_ratio",
        ]
        for key in expected_keys:
            assert key in stats, f"Missing key: {key}"