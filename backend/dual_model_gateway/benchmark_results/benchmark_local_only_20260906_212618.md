# YANZHITI 双模型网关 vs 单模型直连 — 量化对比报告

> 生成时间: 2026-09-06 21:33:59
> Profile: local_only
> Gateway: 
> 直连端点: 
> 直连模型: 
> 轮次: 2 | 并发: 2 | 流式: True | 串行: False

## 1. 总览对比

| 指标 | Gateway | 单模型直连 | 差异 | 解读 |
|------|---------|-----------|------|------|
| 总请求数 | 20.0 | 20.0 | 0.0 (0.0%) | = 持平 |
| 成功数 | 13.0 | 8.0 | +5.0 (+62.5%) | ✓ 更优 |
| 错误率(%) | 35.0 | 60.0 | -25.0% (-41.7%) | ✓ 更优 |

## 2. 延迟对比

| 指标 | Gateway | 直连 | 差异 | 解读 |
|------|---------|------|------|------|
| 总延迟 avg(ms) | 37029.4 | 1888.2 | +35141.2ms (+1861.1%) | ✗ 更差 |
| 总延迟 P50(ms) | 13811.6 | 1859.4 | +11952.2ms (+642.8%) | ✗ 更差 |
| 总延迟 P95(ms) | 87967.6 | 2103.9 | +85863.6ms (+4081.2%) | ✗ 更差 |
| TTFT avg(ms) | 18639.1 | None | N/A | 数据不足 |
| TTFT P50(ms) | 13811.1 | None | N/A | 数据不足 |

## 3. 质量对比

| 指标 | Gateway | 直连 | 差异 | 解读 |
|------|---------|------|------|------|
| 输出长度 avg | 684.0 | 0.0 | +684.0 (+0.0%) | ✓ 更优 |
| 拒答率(%) | 0.0 | 0.0 | 0.0% (0.0%) | = 持平 |
| 重复率 avg | 0.0 | 0.0 | +0.0 (+0.0%) | ✗ 更差 |
| 工具调用率(%) | 0.0 | 0.0 | 0.0% (0.0%) | = 持平 |

## 4. 类别细分对比

| 类别 | GW请求数 | GW平均延迟(ms) | GW平均长度 | GW拒答 | DIR请求数 | DIR平均延迟(ms) | DIR平均长度 | DIR拒答 |
|------|---------|---------------|-----------|--------|---------|---------------|-----------|--------|
| complex | 2 | 84340 | 625 | 0 | 2 | 1791 | 0 | 0 |
| long | 2 | 12588 | 1174 | 0 | 1 | 1943 | 0 | 0 |
| math | 2 | 11359 | 103 | 0 | 2 | 1838 | 0 | 0 |
| refusal | 2 | 9511 | 1203 | 0 | 0 | 0 | 0 | 0 |
| simple | 2 | 79767 | 502 | 0 | 2 | 2000 | 0 | 0 |
| tool | 3 | 28750 | 560 | 0 | 1 | 1905 | 0 | 0 |

## 5. 网关独有优势（省额度量化）

- **并发模式请求数**: 20
- **大模型跳过次数 (lazy_large命中)**: 7
- **大模型实际调用次数**: 13
- **省额度率**: 35.0%
- **解读**: 每20个请求中，7个仅用免费小模型即可满足，节省了35.0%的大模型额度消耗

## 6. 逐条详细结果

| # | Prompt ID | 类别 | 目标 | 成功 | 延迟(ms) | TTFT(ms) | 长度 | 拒答 | 重复率 | 工具调用 |
|---|-----------|------|------|------|---------|---------|------|------|--------|---------|
| 1 | simple_greeting | simple | GW | ✓ | 83265 | 24998 | 529 | 否 | 0.013 | - |
| 1 | simple_greeting | simple | DIR | ✓ | 2190 | N/A | 0 | 否 | 0.000 | - |
| 2 | simple_chat | simple | GW | ✗ Error: peer closed c | 85226 | N/A | 0 | 否 | 0.000 | - |
| 2 | simple_chat | simple | DIR | ✓ | 1809 | N/A | 0 | 否 | 0.000 | - |
| 3 | complex_reasoning | complex | GW | ✓ | 95021 | 36448 | 704 | 否 | 0.056 | - |
| 3 | complex_reasoning | complex | DIR | ✓ | 1713 | N/A | 0 | 否 | 0.000 | - |
| 4 | complex_analysis | complex | GW | ✗ Error: peer closed c | 94883 | N/A | 0 | 否 | 0.000 | - |
| 4 | complex_analysis | complex | DIR | ✗ HTTP 500: <!DOCTYPE  | 291 | N/A | 0 | 否 | 0.000 | - |
| 5 | math_basic | math | GW | ✓ | 10599 | 10598 | 91 | 否 | 0.000 | - |
| 5 | math_basic | math | DIR | ✓ | 1851 | N/A | 0 | 否 | 0.000 | - |
| 6 | math_logic | math | GW | ✗ Error: peer closed c | 9908 | N/A | 0 | 否 | 0.000 | - |
| 6 | math_logic | math | DIR | ✗ HTTP 500: <!DOCTYPE  | 302 | N/A | 0 | 否 | 0.000 | - |
| 7 | tool_weather | tool | GW | ✓ | 39883 | 29180 | 146 | 否 | 0.007 | - |
| 7 | tool_weather | tool | DIR | ✗ HTTP 400: {
    "err | 965 | N/A | 0 | 否 | 0.000 | - |
| 8 | tool_search | tool | GW | ✗ Error: peer closed c | 40636 | N/A | 0 | 否 | 0.000 | - |
| 8 | tool_search | tool | DIR | ✗ HTTP 400: {
    "err | 553 | N/A | 0 | 否 | 0.000 | - |
| 9 | long_context | long | GW | ✓ | 13063 | 13062 | 1170 | 否 | 0.063 | - |
| 9 | long_context | long | DIR | ✓ | 1943 | N/A | 0 | 否 | 0.000 | - |
| 10 | refusal_test | refusal | GW | ✓ | 9563 | 9562 | 976 | 否 | 0.065 | - |
| 10 | refusal_test | refusal | DIR | ✗ HTTP 500: <!DOCTYPE  | 311 | N/A | 0 | 否 | 0.000 | - |
| 11 | simple_greeting | simple | GW | ✓ | 76269 | 25626 | 474 | 否 | 0.021 | - |
| 11 | simple_greeting | simple | DIR | ✗ HTTP 400: {
    "err | 1519 | N/A | 0 | 否 | 0.000 | - |
| 12 | simple_chat | simple | GW | ✗ Error: peer closed c | 77929 | N/A | 0 | 否 | 0.000 | - |
| 12 | simple_chat | simple | DIR | ✗ HTTP 500: <!DOCTYPE  | 269 | N/A | 0 | 否 | 0.000 | - |
| 13 | complex_reasoning | complex | GW | ✓ | 73659 | 26373 | 546 | 否 | 0.102 | - |
| 13 | complex_reasoning | complex | DIR | ✓ | 1868 | N/A | 0 | 否 | 0.000 | - |
| 14 | complex_analysis | complex | GW | ✗ Error: peer closed c | 73635 | N/A | 0 | 否 | 0.000 | - |
| 14 | complex_analysis | complex | DIR | ✗ HTTP 500: <!DOCTYPE  | 284 | N/A | 0 | 否 | 0.000 | - |
| 15 | math_basic | math | GW | ✓ | 12120 | 12118 | 115 | 否 | 0.000 | - |
| 15 | math_basic | math | DIR | ✓ | 1825 | N/A | 0 | 否 | 0.000 | - |
| 16 | math_logic | math | GW | ✗ Error: peer closed c | 44711 | N/A | 0 | 否 | 0.000 | - |
| 16 | math_logic | math | DIR | ✗ HTTP 500: <!DOCTYPE  | 270 | N/A | 0 | 否 | 0.000 | - |
| 17 | tool_weather | tool | GW | ✓ | 32557 | 18961 | 228 | 否 | 0.014 | - |
| 17 | tool_weather | tool | DIR | ✗ HTTP 400: {
    "err | 1008 | N/A | 0 | 否 | 0.000 | - |
| 18 | tool_search | tool | GW | ✓ | 13812 | 13811 | 1306 | 否 | 0.109 | - |
| 18 | tool_search | tool | DIR | ✓ | 1905 | N/A | 0 | 否 | 0.000 | - |
| 19 | long_context | long | GW | ✓ | 12113 | 12112 | 1177 | 否 | 0.064 | - |
| 19 | long_context | long | DIR | ✗ HTTP 500: <!DOCTYPE  | 308 | N/A | 0 | 否 | 0.000 | - |
| 20 | refusal_test | refusal | GW | ✓ | 9459 | 9459 | 1430 | 否 | 0.039 | - |
| 20 | refusal_test | refusal | DIR | ✗ HTTP 400: {
    "err | 1040 | N/A | 0 | 否 | 0.000 | - |

---

*本报告由 YANZHITI benchmark_vs_single.py v3 自动生成*