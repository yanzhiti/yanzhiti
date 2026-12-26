/**
 * GPU 状态判定（parseGpuLogVerdict / verifyGpuBackendByProcess）的回归测试。
 *
 * 重点钉住两件事：
 * 1. 新旧版 llama.cpp 的日志措辞都要认（新版把 system_info/device_info 降到
 *    TRACE、CUDA init 带 Total VRAM 后缀、offload 统计改为 offloading 进行时）；
 * 2. **日志里没有任何 GPU 痕迹 ≠ CPU 回退**（verdict=unknown）——老代码单凭
 *    "日志没打"就判降级，把日志被过滤的 GPU 加速误标成"CPU（已降级）"，
 *    修复后 unknown 交给进程模块验证终判，不再定罪。
 */
import { describe, expect, test } from "bun:test";

import { parseGpuLogVerdict, verifyGpuBackendByProcess } from "./llama";

const OLD_CUDA_LOGS = [
  "ggml_cuda_init: found 1 CUDA devices:",
  "  Device 0: NVIDIA GeForce RTX 4090, compute capability 8.9",
  "load_tensors: offloaded 33/33 layers to GPU",
].join("\n");

// llama.cpp 2025+：init 带 Total VRAM 后缀，Device 行多出 VMM/VRAM 字段
const NEW_CUDA_LOGS = [
  "0.00.412.345 I ggml_cuda_init: found 1 CUDA devices (Total VRAM: 24564 MiB):",
  "0.00.412.521 I   Device 0: NVIDIA GeForce RTX 3090, compute capability 8.6, VMM: yes, VRAM: 24564 MiB",
].join("\n");

// 用户现场（2026-10）：verbosity=3 下只有 srv/cmn 层日志，一个 GPU 痕迹都没有，
// system_info/device_info 已降为 TRACE 不再打印。修复前这被误判成降级。
const QUIET_LOGS = [
  "0.00.466.166 I srv  llama_server: initializing ...",
  "0.00.466.175 I cmn  common_param: common_params_print_info: verbosity = 3 (adjust with the `-lv N` CLI arg)",
  "0.00.466.498 W srv  llama_server: security: no API key is set and CORS allows all origins",
  "0.00.470.364 I srv    load_model: loading model 'C:\\models\\LFM2.5-24B.Q4_K_S.gguf'",
  "0.17.919.641 I cmn          init: llama threadpool init, n_threads = 8",
  "0.18.065.407 I srv    load_model: initializing, n_slots = 1, n_ctx_slot = 512, kv_unified = 'false'",
  "0.18.079.610 I srv  llama_server: model loaded",
  "0.18.079.621 I srv  llama_server: listening on http://127.0.0.1:18080",
].join("\n");

describe("parseGpuLogVerdict", () => {
  test("旧版 CUDA 成功日志 → cuda + 设备名", () => {
    const r = parseGpuLogVerdict(OLD_CUDA_LOGS);
    expect(r.verdict).toBe("cuda");
    expect(r.device).toBe("NVIDIA GeForce RTX 4090");
  });

  test("新版 CUDA 成功日志（Total VRAM 后缀 / VMM 字段）→ cuda + 设备名", () => {
    const r = parseGpuLogVerdict(NEW_CUDA_LOGS);
    expect(r.verdict).toBe("cuda");
    expect(r.device).toBe("NVIDIA GeForce RTX 3090");
  });

  test("CUDA 初始化失败 → cpu（有明确负面证据才降级）", () => {
    const r = parseGpuLogVerdict(
      "ggml_cuda_init: failed to initialize CUDA: driver version too old",
    );
    expect(r.verdict).toBe("cpu");
  });

  test("Vulkan 设备行 → vulkan + 设备名", () => {
    const r = parseGpuLogVerdict(
      "ggml_vulkan: 0 = Intel(R) UHD Graphics (Intel Corporation) | uma: 1 | fp16: 1",
    );
    expect(r.verdict).toBe("vulkan");
    expect(r.device).toBe("Intel(R) UHD Graphics");
  });

  test("新版设备行 `- CUDA0 : Quadro P2000 (...)` → cuda + 设备名", () => {
    const r = parseGpuLogVerdict(
      "I cmn common_param:   - CUDA0   : Quadro P2000 (5119 MiB, 4201 MiB free)",
    );
    expect(r.verdict).toBe("cuda");
    expect(r.device).toBe("Quadro P2000");
  });

  test("新版 Vulkan 设备行 `- Vulkan0 : ...` → vulkan + 设备名", () => {
    const r = parseGpuLogVerdict(
      "I cmn common_param:   - Vulkan0 : Quadro P2000 (5223 MiB, 4471 MiB free)",
    );
    expect(r.verdict).toBe("vulkan");
    expect(r.device).toBe("Quadro P2000");
  });

  test("CUDA 与 Vulkan 设备行共存（双后端构建）→ cuda 优先", () => {
    const logs = [
      "I cmn common_param:   - CUDA0   : Quadro P2000 (5119 MiB, 4201 MiB free)",
      "I cmn common_param:   - Vulkan0 : Quadro P2000 (5223 MiB, 4471 MiB free)",
    ].join("\n");
    expect(parseGpuLogVerdict(logs).verdict).toBe("cuda");
  });

  test("Metal 设备行 → metal + 设备名", () => {
    const r = parseGpuLogVerdict("ggml_metal_init: found device: Apple M2 Pro");
    expect(r.verdict).toBe("metal");
    expect(r.device).toBe("Apple M2 Pro");
  });

  test("旧版卸载统计 offloaded N/M → offload（init 日志缺失时的硬证据）", () => {
    expect(parseGpuLogVerdict("load_tensors: offloaded 33/33 layers to GPU").verdict).toBe(
      "offload",
    );
  });

  test("新版卸载统计 offloading ... layers to GPU → offload", () => {
    expect(
      parseGpuLogVerdict("llm_load_tensors: offloading 32 repeating layers to GPU").verdict,
    ).toBe("offload");
    expect(
      parseGpuLogVerdict("llm_load_tensors: offloading non-repeating layers to GPU").verdict,
    ).toBe("offload");
  });

  test("无任何 GPU 痕迹的安静日志 → unknown（不再误判降级）", () => {
    expect(parseGpuLogVerdict(QUIET_LOGS).verdict).toBe("unknown");
    expect(parseGpuLogVerdict("").verdict).toBe("unknown");
    expect(parseGpuLogVerdict("some unrelated stdout noise").verdict).toBe("unknown");
  });
});

describe("verifyGpuBackendByProcess", () => {
  test("进程不存在 / 非 Windows → unknown（不得据此定罪）", () => {
    // 4194303 是 Windows 上的保留空闲 pid 段，正常不存在
    expect(verifyGpuBackendByProcess(4194303)).toBe("unknown");
  });
});
