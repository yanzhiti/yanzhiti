/**
 * GPU 硬件探测决策与运行时回退决策的全硬件矩阵回归测试。
 *
 * 钉住"兼容所有主流显卡"的两层决策：
 * 1. pickBackendFromGpuProbe：启动前按硬件事实选后端 —— NVIDIA 新/老驱动、
 *    Intel 核显/Arc、AMD Radeon、双卡、虚拟机、探测失败；
 * 2. shouldFallbackToVulkan：启动后 CUDA 运行时失败时的自动回退门槛 ——
 *    六个条件缺一不可（尤其：显式设置不越权、一次为限防循环）。
 *
 * 真实链路的验证（探测→选包→安装→--list-devices→加载模型）在真机
 * （Quadro P2000 / driver 582.78）上手动跑过，见 llama-engine.test.ts 与
 * llama-gpu-status.test.ts 的说明。
 */
import { describe, expect, test } from "bun:test";

import { parseDriverMajor, pickBackendFromGpuProbe, type GpuProbe } from "../llama-engine";
import { shouldFallbackToVulkan } from "./llama";

// ---------------------------------------------------------------------------
// 驱动版本解析
// ---------------------------------------------------------------------------

describe("parseDriverMajor（nvidia-smi 驱动版本 → 主版本号）", () => {
  test("常规版本：582.78 → 582；566.36 → 566；472.08 → 472", () => {
    expect(parseDriverMajor("582.78")).toBe(582);
    expect(parseDriverMajor("566.36")).toBe(566);
    expect(parseDriverMajor("472.08")).toBe(472);
  });

  test("Windows 驱动五位号（528.xx / 531.xx）：528.89 → 528", () => {
    expect(parseDriverMajor("528.89")).toBe(528);
  });

  test("null / 空串 / 非版本文本 → null", () => {
    expect(parseDriverMajor(null)).toBeNull();
    expect(parseDriverMajor("")).toBeNull();
    expect(parseDriverMajor("N/A")).toBeNull();
    expect(parseDriverMajor("[Insufficient Permissions]")).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// 启动前决策：全硬件矩阵
// ---------------------------------------------------------------------------

describe("pickBackendFromGpuProbe（硬件矩阵 → 后端）", () => {
  const noGpu: GpuProbe = { nvidiaSmi: false, nvidiaDriver: null, adapterNames: null };

  test("NVIDIA 新驱动（≥525，CUDA 12 minor compat 门槛）→ cuda", () => {
    expect(
      pickBackendFromGpuProbe({ nvidiaSmi: true, nvidiaDriver: "582.78", adapterNames: null }),
    ).toBe("cuda");
    expect(
      pickBackendFromGpuProbe({ nvidiaSmi: true, nvidiaDriver: "525.60", adapterNames: null }),
    ).toBe("cuda");
    expect(
      pickBackendFromGpuProbe({ nvidiaSmi: true, nvidiaDriver: "550.54", adapterNames: null }),
    ).toBe("cuda");
  });

  test("NVIDIA 老驱动（<525 跑不动 CUDA 12 运行时）→ vulkan（老驱动基本都带 Vulkan ICD）", () => {
    expect(
      pickBackendFromGpuProbe({ nvidiaSmi: true, nvidiaDriver: "472.08", adapterNames: null }),
    ).toBe("vulkan");
    expect(
      pickBackendFromGpuProbe({ nvidiaSmi: true, nvidiaDriver: "426.xx", adapterNames: null }),
    ).toBe("vulkan");
    expect(
      pickBackendFromGpuProbe({ nvidiaSmi: true, nvidiaDriver: "391.35", adapterNames: null }),
    ).toBe("vulkan");
  });

  test("NVIDIA 但驱动版本读不到（nvidia-smi 输出异常）→ 保守 cuda（运行时回退兜底）", () => {
    expect(
      pickBackendFromGpuProbe({ nvidiaSmi: true, nvidiaDriver: null, adapterNames: null }),
    ).toBe("cuda");
  });

  test("无 nvidia-smi 但适配器名里有 NVIDIA（驱动装一半/PATH 异常）→ cuda", () => {
    expect(
      pickBackendFromGpuProbe({
        nvidiaSmi: false,
        nvidiaDriver: null,
        adapterNames: "NVIDIA GeForce RTX 3060",
      }),
    ).toBe("cuda");
  });

  test("Intel 核显（UHD/Iris/Xe）→ vulkan", () => {
    for (const name of [
      "Intel(R) UHD Graphics 630",
      "Intel(R) Iris(R) Xe Graphics",
      "Intel(R) UHD Graphics 770",
    ]) {
      expect(pickBackendFromGpuProbe({ ...noGpu, adapterNames: name })).toBe("vulkan");
    }
  });

  test("Intel Arc 独显 → vulkan", () => {
    expect(
      pickBackendFromGpuProbe({ ...noGpu, adapterNames: "Intel(R) Arc(TM) A770 Graphics" }),
    ).toBe("vulkan");
  });

  test("AMD Radeon（核显与独显、RX 系列）→ vulkan", () => {
    for (const name of ["AMD Radeon(TM) Graphics", "AMD Radeon RX 6700 XT", "Radeon RX 7600"]) {
      expect(pickBackendFromGpuProbe({ ...noGpu, adapterNames: name })).toBe("vulkan");
    }
  });

  test("NVIDIA + Intel 双卡（nvidia-smi 在）→ cuda（独显优先）", () => {
    expect(
      pickBackendFromGpuProbe({
        nvidiaSmi: true,
        nvidiaDriver: "582.78",
        adapterNames: "Intel(R) UHD Graphics 630|NVIDIA GeForce RTX 4050",
      }),
    ).toBe("cuda");
  });

  test("Microsoft 基本显示适配器 / 虚拟机 / 远程桌面 → cpu（保守可用）", () => {
    expect(
      pickBackendFromGpuProbe({ ...noGpu, adapterNames: "Microsoft Basic Display Adapter" }),
    ).toBe("cpu");
    expect(pickBackendFromGpuProbe({ ...noGpu, adapterNames: "Hyper-V Video" })).toBe("cpu");
    expect(pickBackendFromGpuProbe({ ...noGpu, adapterNames: "" })).toBe("cpu");
  });

  test("全空探测（枚举失败）→ cpu", () => {
    expect(pickBackendFromGpuProbe(noGpu)).toBe("cpu");
    expect(
      pickBackendFromGpuProbe({ nvidiaSmi: false, nvidiaDriver: null, adapterNames: null }),
    ).toBe("cpu");
  });
});

// ---------------------------------------------------------------------------
// 启动后决策：运行时 CUDA 失败自动回退
// ---------------------------------------------------------------------------

describe("shouldFallbackToVulkan（运行时回退门槛矩阵）", () => {
  const base = {
    started: true,
    platform: "win32" as NodeJS.Platform,
    wanted: "cuda",
    actual: "cpu",
    cudaFailInLogs: true,
    alreadyTried: false,
    backendSetting: "auto",
  };

  test("auto 模式 + CUDA 明确失败 → 回退", () => {
    expect(shouldFallbackToVulkan(base)).toBe(true);
  });

  test("用户显式指定 cuda → 不越权回退（尊重明确选择）", () => {
    expect(shouldFallbackToVulkan({ ...base, backendSetting: "cuda" })).toBe(false);
  });

  test("显式 auto 大小写/空白变体 → 仍是自动模式，回退", () => {
    expect(shouldFallbackToVulkan({ ...base, backendSetting: "Auto" })).toBe(true);
    expect(shouldFallbackToVulkan({ ...base, backendSetting: " auto " })).toBe(true);
    expect(shouldFallbackToVulkan({ ...base, backendSetting: "" })).toBe(true);
  });

  test("已经试过一次 → 不再回退（防循环）", () => {
    expect(shouldFallbackToVulkan({ ...base, alreadyTried: true })).toBe(false);
  });

  test("日志里没有明确 CUDA 失败（可能只是探测误判）→ 不回退", () => {
    expect(shouldFallbackToVulkan({ ...base, cudaFailInLogs: false })).toBe(false);
  });

  test("server 没起来 / 非 cuda 期望 / 实际不是 CPU → 不回退", () => {
    expect(shouldFallbackToVulkan({ ...base, started: false })).toBe(false);
    expect(shouldFallbackToVulkan({ ...base, wanted: "vulkan" })).toBe(false);
    expect(shouldFallbackToVulkan({ ...base, actual: "cuda" })).toBe(false);
  });

  test("非 Windows（macOS Metal / Linux）→ 不回退（无多构建之分）", () => {
    expect(shouldFallbackToVulkan({ ...base, platform: "darwin" })).toBe(false);
    expect(shouldFallbackToVulkan({ ...base, platform: "linux" })).toBe(false);
  });
});
