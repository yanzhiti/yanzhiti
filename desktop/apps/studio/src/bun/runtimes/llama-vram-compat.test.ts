/**
 * 新架构 VLM/MoE 启动兼容的回归测试。
 *
 * 现场：用户 16GB Intel Arc + Inkling-2-Mini Q4_K_M，LM Studio 能跑、这里不行。
 * 根因是 buildArgs 没注入 --flash-attn，prefill compute buffer 随 38K ctx 膨胀
 * 到 8.14GB，权重加载完后死在 graph_reserve；而 mmproj 那条降级日志是误报
 *（去掉投影重试仍死在同一行）。
 *
 * 修复由三个纯函数承担，测试钉全矩阵：
 * 1. compatFlagsForArgs —— 默认注入、显式覆盖、关闭开关；
 * 2. isVramOomFailure   —— 认真实 OOM 签名，不认泛化的 exiting due to error；
 * 3. reduceArgsForVram  —— 收敛幅度有下限、幂等、不动其它参数。
 */
import { describe, expect, test } from "bun:test";

import {
  compatFlagsForArgs,
  isProjectorFailure,
  isVramOomFailure,
  promptCacheArgs,
  reduceArgsForVram,
  sanitizeCtxSize,
} from "./llama";

describe("compatFlagsForArgs", () => {
  test("auto 兼容开启：注入 flash-attn on 与 jinja", () => {
    expect(compatFlagsForArgs("", true)).toEqual(["--flash-attn", "on", "--jinja"]);
  });

  test("关掉开关：一个都不注入", () => {
    expect(compatFlagsForArgs("", false)).toEqual([]);
  });

  test("用户在 extra 里显式写 --flash-attn off：尊重，不注入 flash-attn", () => {
    expect(compatFlagsForArgs("--flash-attn off", true)).toEqual(["--jinja"]);
  });

  test("短写 -fa on 也算显式，不重复注入", () => {
    expect(compatFlagsForArgs("-fa on --host 0.0.0.0", true)).toEqual(["--jinja"]);
  });

  test("两个都显式指定：全不注入", () => {
    expect(compatFlagsForArgs("--flash-attn off --jinja", true)).toEqual([]);
  });

  test("普通参数里含 jinja 字样的路径不会被误认成显式 flag", () => {
    const extra = "--cache-type-k q4_0 --model /tmp/my_jinja_model.gguf";
    expect(compatFlagsForArgs(extra, true)).toEqual(["--flash-attn", "on", "--jinja"]);
  });
});

describe("promptCacheArgs", () => {
  test("默认把 llama-server 的 prompt cache 压到 512 MiB（默认 8 GiB 会一直涨）", () => {
    expect(promptCacheArgs("")).toEqual(["--cache-ram", "512"]);
  });

  test("用户显式 --cache-ram 0 / 1024：尊重，不重复注入", () => {
    expect(promptCacheArgs("--cache-ram 0")).toEqual([]);
    expect(promptCacheArgs("--cache-ram=1024")).toEqual([]);
  });
});

describe("isVramOomFailure", () => {
  test("用户现场的 Vulkan 日志 → 命中", () => {
    const logs = [
      "ggml_vulkan: Device memory allocation of size 976748544 failed.",
      "ggml_vulkan: vk::Device::allocateMemory: ErrorOutOfDeviceMemory",
      "E ggml_gallocr_reserve_n_impl: failed to allocate Vulkan0 buffer of size 8739402752",
      "E graph_reserve: failed to allocate compute buffers",
      "E llama_init_from_model: failed to initialize the context: failed to allocate compute pp buffers",
    ].join("\n");
    expect(isVramOomFailure(logs)).toBe(true);
  });

  test("CUDA out of memory → 命中", () => {
    expect(isVramOomFailure("cudaMalloc failed: CUDA out of memory")).toBe(true);
  });

  test("fit_params 拒绝适配（ngl 被用户钉死）→ 命中（999 全量卸载在 5GB 卡上是典型超窗死法）", () => {
    expect(
      isVramOomFailure(
        "0.00.486.047 W common_fit_params: failed to fit params to free device memory: n_gpu_layers already set by user to 999, abort",
      ),
    ).toBe(true);
  });

  test("mmproj 不兼容导致的退出 → 不命中（不是降参能救的）", () => {
    const logs = [
      "E mtmd_init_from_file: error: Failed to load CLIP model from mmproj-f16.gguf",
      "E srv llama_server: exiting due to model loading error",
    ].join("\n");
    expect(isVramOomFailure(logs)).toBe(false);
  });

  test("草稿模型不兼容 → 不命中", () => {
    expect(isVramOomFailure("error: unknown argument --spec-type draft-dspark")).toBe(false);
  });

  test("CUDA 运行时初始化失败 → 不命中（那是换后端的条件，不是容量问题）", () => {
    expect(
      isVramOomFailure("ggml_cuda_init: failed to initialize CUDA: system has not been booted"),
    ).toBe(false);
  });
});

describe("isProjectorFailure", () => {
  test("命令行回显带 --mmproj 但死于显存 OOM → 不命中（不再白跑一次重载）", () => {
    const logs = [
      "$ llama-server -m inkling.gguf --mmproj mmproj-BF16.gguf --ctx-size 38192",
      "[推理服务器启动中] 已等待 16s（预计 2~3 分钟完成）",
      "E ggml_gallocr_reserve_n_impl: failed to allocate Vulkan0 buffer of size 8739402752",
      "E llama_init_from_model: failed to initialize the context: failed to allocate compute pp buffers",
      "E srv server_run_i: exiting due to model loading error",
      "[mmproj] 投影文件加载失败，已去掉它重试 —— app 自己的注解不算引擎证据",
    ].join("\n");
    expect(isProjectorFailure(logs)).toBe(false);
  });

  test("引擎真的报 CLIP/mmproj 加载失败 → 命中", () => {
    expect(
      isProjectorFailure(
        "E mtmd_init_from_file: error: Failed to load CLIP model from mmproj-f16.gguf",
      ),
    ).toBe(true);
    expect(
      isProjectorFailure("E srv load_model: failed to load multimodal model, 'x/mmproj.gguf'"),
    ).toBe(true);
  });
});

describe("reduceArgsForVram", () => {
  test("按 ctx/batch/ubatch/image 收敛并设下限", () => {
    const args = [
      "-m",
      "model.gguf",
      "--ctx-size",
      "38192",
      "--batch-size",
      "256",
      "--ubatch-size",
      "64",
      "--image-max-tokens",
      "2048",
      "--cache-type-k",
      "q4_0",
      "--cache-type-v",
      "q4_0",
    ];
    expect(reduceArgsForVram(args)).toEqual([
      "-m",
      "model.gguf",
      "--ctx-size",
      "16384",
      "--batch-size",
      "128",
      "--ubatch-size",
      "32",
      "--image-max-tokens",
      "1024",
      "--cache-type-k",
      "q4_0",
      "--cache-type-v",
      "q4_0",
    ]);
  });

  test("已经是安全值时不动（幂等）", () => {
    const args = [
      "--ctx-size",
      "8192",
      "--batch-size",
      "64",
      "--ubatch-size",
      "16",
      "--image-max-tokens",
      "512",
    ];
    expect(reduceArgsForVram(args)).toEqual(args);
  });

  test("低于下限的值不会被反向抬高", () => {
    const args = ["--ctx-size", "4096", "--ubatch-size", "8"];
    expect(reduceArgsForVram(args)).toEqual(args);
  });

  test("-1 译成的 999 层被钳到保守部分卸载值 24（减半对 999 无意义，会被钳回全量）", () => {
    const args = ["-m", "model.gguf", "--n-gpu-layers", "999"];
    expect(reduceArgsForVram(args)).toEqual(["-m", "model.gguf", "--n-gpu-layers", "24"]);
  });

  test("合理的小层数只做减半（8 → 4），不直接清零 GPU 加速", () => {
    const args = ["-m", "model.gguf", "--n-gpu-layers", "8"];
    expect(reduceArgsForVram(args)).toEqual(["-m", "model.gguf", "--n-gpu-layers", "4"]);
  });

  test("没写 --n-gpu-layers 时保持原样（不新增该参数）", () => {
    const args = ["-m", "model.gguf", "--ctx-size", "32768"];
    expect(reduceArgsForVram(args)).toEqual(["-m", "model.gguf", "--ctx-size", "16384"]);
  });

  test("缺 flag 时不凭空添加", () => {
    expect(reduceArgsForVram(["-m", "x.gguf"])).toEqual(["-m", "x.gguf"]);
  });

  test("不修改入参数组", () => {
    const args = ["--ctx-size", "38192"];
    reduceArgsForVram(args);
    expect(args).toEqual(["--ctx-size", "38192"]);
  });

  test("SERVER_EXTRA_ARGS 后写的同名 flag 一起收敛（生效的是最后一个）", () => {
    // buildArgs 顺序：基础 --ctx-size 32768，再追加用户 extra --ctx-size 65536。
    // llama.cpp 后者覆盖前者，旧实现只改第一个 → OOM 重试的有效值仍是 65536。
    const args = [
      "-m",
      "model.gguf",
      "--ctx-size",
      "32768",
      "--batch-size",
      "256",
      "--ctx-size",
      "65536",
      "--batch-size",
      "512",
    ];
    expect(reduceArgsForVram(args)).toEqual([
      "-m",
      "model.gguf",
      "--ctx-size",
      "16384",
      "--batch-size",
      "128",
      "--ctx-size",
      "16384",
      "--batch-size",
      "128",
    ]);
  });
});

describe("sanitizeCtxSize（上下文长度异常值防护）", () => {
  test("档位值原样返回（4K → 1M，都是 1024 整数倍）", () => {
    for (const v of [
      "4096",
      "8192",
      "16384",
      "32768",
      "65536",
      "131072",
      "262144",
      "524288",
      "1048576",
    ]) {
      expect(sanitizeCtxSize(v)).toBe(Number(v));
    }
  });

  test("现场手滑值 327678（32768 多打 78，非 1024 倍数）回退默认 —— 本次 OOM 根因", () => {
    expect(sanitizeCtxSize("327678")).toBe(32768);
    expect(sanitizeCtxSize("32767")).toBe(32768); // 差 1，非 1024 倍数
    expect(sanitizeCtxSize("32769")).toBe(32768);
    // 后端只做「规整性 + 范围」兜底，不跟前端档位列表强耦合：
    // 327680（320×1024）是合法规整值，放行由前端下拉保证用户选的是档位。
    expect(sanitizeCtxSize("327680")).toBe(327680);
  });

  test("空值 / 非法数字 / 超范围 → 回退默认或传入的 fallback", () => {
    expect(sanitizeCtxSize("")).toBe(32768);
    expect(sanitizeCtxSize(undefined)).toBe(32768);
    expect(sanitizeCtxSize("abc")).toBe(32768);
    expect(sanitizeCtxSize("0")).toBe(32768);
    expect(sanitizeCtxSize("-1")).toBe(32768);
    expect(sanitizeCtxSize("32768.5")).toBe(32768);
    expect(sanitizeCtxSize("2048")).toBe(2048); // 下限边界
    expect(sanitizeCtxSize("1048577")).toBe(32768); // 超 1M
    expect(sanitizeCtxSize("99999999")).toBe(32768);
    // 设置没填时保持 profile 的自定义默认值
    expect(sanitizeCtxSize(undefined, 8192)).toBe(8192);
    expect(sanitizeCtxSize("327678", 8192)).toBe(8192);
  });
});
