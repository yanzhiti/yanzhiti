/**
 * Inkling-2-Mini 专属提速的回归测试。
 *
 * 现场：Arc 130V 16GB 核显跑 Q4_K_M，默认 32K ctx / q8_0 KV 会在 compute pp
 * buffer 分配失败；调参后 pp512 69.5→193.5 t/s。这里钉住三件事：
 * 1. 只对 Inkling-2-Mini 生效，别的模型一律不动；
 * 2. SERVER_EXTRA_ARGS 里显式写的参数优先，不能被内置值覆盖；
 * 3. DFlash2 默认不启用，启用时走 draft-dflash2 而不是 draft-dspark。
 */
import { describe, expect, test } from "bun:test";
import { mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir, totalmem } from "os";
import path from "path";

import { getModelProfile } from "../../shared/model-profiles";
import { isDraftFileName } from "../../shared/modelscope";
import {
  draftSpecArgs,
  draftSpecFor,
  inklingFastArgs,
  inklingFastCtxSize,
  inklingFastCtxTier,
  isInklingMiniModel,
  selectDraftFile,
} from "./llama-inkling-speedup";
import { LlamaRuntime, resolveDraftFor } from "./llama";

describe("isInklingMiniModel", () => {
  test("识别大小写/分隔符不同的文件名，路径目录名不误判", () => {
    expect(isInklingMiniModel("D:/models/inkling/Inkling-2-Mini-UD-Q4_K_M.gguf")).toBe(true);
    expect(isInklingMiniModel("C:\\foo\\INKLING_2_MINI_Q4.gguf")).toBe(true);
    expect(isInklingMiniModel("inkling-2mini.gguf")).toBe(true);
    expect(isInklingMiniModel("D:/inkling-2-mini-cache/other-model.gguf")).toBe(false);
  });

  test("其他模型不受影响", () => {
    for (const name of ["MiniCPM5-15B-A2.5B-Q4_K_M.gguf", "Hy-MT3-7B-Q4_K_M.gguf", "model.gguf"]) {
      expect(isInklingMiniModel(name)).toBe(false);
    }
  });
});

describe("inklingFastArgs", () => {
  const base = {
    modelPathOrRef: "D:/models/inkling/Inkling-2-Mini-UD-Q4_K_M.gguf",
    enabled: true,
    extra: "",
    totalMemBytes: 16 * 2 ** 30,
  };

  test("非 Inkling 模型 / 关闭开关：一个参数都不注入", () => {
    expect(inklingFastArgs({ ...base, modelPathOrRef: "Qwen3-8B-Q4.gguf" })).toEqual([]);
    expect(inklingFastArgs({ ...base, enabled: false })).toEqual([]);
  });

  test("注入实测最优档的核心参数", () => {
    const args = inklingFastArgs(base);
    expect(args).toContain("--fit");
    expect(args).toContain("-fitt");
    expect(args).toEqual(expect.arrayContaining(["--ctx-size", "8192", "--batch-size", "512"]));
    expect(args).toEqual(expect.arrayContaining(["--ubatch-size", "512", "--cache-ram", "0"]));
    expect(args).toEqual(expect.arrayContaining(["--cache-type-k", "q4_0", "--cache-type-v", "q4_0"]));
    expect(args).toEqual(expect.arrayContaining(["--min-p", "0", "--temp", "1.0"]));
    expect(args).toContain("--no-reasoning-preserve");
    expect(args).toEqual(expect.arrayContaining(["--reasoning-effort", "low"]));
  });

  test("extra 里显式写的同名参数优先（长名、短名、= 形式都算）", () => {
    const args = inklingFastArgs({
      ...base,
      extra: "--ctx-size 8192 -b 256 -ub 128 --cache-type-k=q8_0 --cache-type-v f16 --reasoning-effort high",
    });
    expect(args).not.toContain("--ctx-size");
    expect(args).not.toContain("--batch-size");
    expect(args).not.toContain("--ubatch-size");
    expect(args).not.toContain("8192");
    expect(args).not.toContain("q4_0");
    expect(args).not.toContain("low");
    expect(args).not.toContain("512");
    expect(args).toContain("--fit");
  });

  test("路径里含 flag 字样的字符串不算显式覆盖", () => {
    const args = inklingFastArgs({ ...base, extra: "--model /tmp/my_--ctx-size_model.gguf" });
    expect(args).toContain("8192");
  });
});

describe("inklingFastCtxSize / inklingFastCtxTier", () => {
  const base = {
    modelPathOrRef: "D:/models/inkling/Inkling-2-Mini-UD-Q4_K_M.gguf",
    enabled: true,
    extra: "",
  };

  test("档位按总内存分档：16GB→8K，32GB→16K，大内存→32K，未知→8K 下限", () => {
    expect(inklingFastCtxTier(16 * 2 ** 30)).toBe(8192);
    expect(inklingFastCtxTier(20 * 2 ** 30)).toBe(16384);
    expect(inklingFastCtxTier(32 * 2 ** 30)).toBe(16384);
    expect(inklingFastCtxTier(64 * 2 ** 30)).toBe(32768);
    expect(inklingFastCtxTier(0)).toBe(8192);
  });

  test("命中条件与 inklingFastArgs 一致：关/非命中/显式 ctx 都返回 null", () => {
    expect(inklingFastCtxSize({ ...base, totalMemBytes: 16 * 2 ** 30 })).toBe(8192);
    expect(inklingFastCtxSize({ ...base, enabled: false })).toBeNull();
    expect(inklingFastCtxSize({ ...base, modelPathOrRef: "Qwen3-8B-Q4.gguf" })).toBeNull();
    expect(inklingFastCtxSize({ ...base, extra: "--ctx-size 65536" })).toBeNull();
    expect(inklingFastCtxSize({ ...base, extra: "-c 4096" })).toBeNull();
    // 路径里的同名子串不算显式覆盖
    expect(
      inklingFastCtxSize({ ...base, totalMemBytes: 16 * 2 ** 30, extra: "--model /tmp/my_--ctx-size_model.gguf" }),
    ).toBe(8192);
  });

  test("与 inklingFastArgs 注入的值同源（记账与服务器参数不分叉）", () => {
    const ctx = inklingFastCtxSize({ ...base, totalMemBytes: 16 * 2 ** 30 });
    const args = inklingFastArgs({ ...base, totalMemBytes: 16 * 2 ** 30 });
    expect(args).toEqual(expect.arrayContaining(["--ctx-size", String(ctx)]));
  });
});

describe("草稿选择与 spec 参数", () => {
  test("DFlash2 默认不选；开启后优先于 DSpark", () => {
    const files = ["dspark-minicpm.gguf", "Inkling-2-Mini-DFlash2-Draft-Q4_K_M.gguf"];
    expect(selectDraftFile(files, false)).toBe("dspark-minicpm.gguf");
    expect(selectDraftFile(files, true)).toBe("Inkling-2-Mini-DFlash2-Draft-Q4_K_M.gguf");
    expect(draftSpecFor("Inkling-2-Mini-DFlash2-Draft-Q4_K_M.gguf")).toBe("draft-dflash2");
    expect(draftSpecFor("dspark-minicpm.gguf")).toBe("draft-dspark");
  });

  test("两类草稿文件都从模型列表里隐藏", () => {
    expect(isDraftFileName("dspark-MiniCPM-Q8_0.gguf")).toBe(true);
    expect(isDraftFileName("Inkling-2-Mini-DFlash2-Draft-Q4_K_M.gguf")).toBe(true);
    expect(isDraftFileName("Inkling-2-Mini-UD-Q4_K_M.gguf")).toBe(false);
  });

  test("DFlash2 用 n_max=7 / n_min=0 + Q4 草稿 KV，DSpark 保持 15", () => {
    expect(draftSpecArgs("draft-dflash2", "")).toEqual([
      "--spec-draft-n-max", "7",
      "--spec-draft-n-min", "0",
      "-ngld", "99",
      "-ctkd", "q4_0",
      "-ctvd", "q4_0",
    ]);
    expect(draftSpecArgs("draft-dspark", "")).toEqual(["--spec-draft-n-max", "15"]);
    expect(draftSpecArgs("draft-dflash2", "--spec-draft-n-max 3 -ctkd f16")).not.toContain("7");
  });

  test("buildArgs 集成：Inkling 自动带最优档，且内置值晚于基础值（后者生效）", () => {
    const runtime = new LlamaRuntime();
    const buildArgs = (
      runtime as unknown as {
        buildArgs: (model: unknown, args: unknown) => string[];
      }
    ).buildArgs.bind(runtime);
    const profile = getModelProfile("chandra");
    expect(profile).toBeDefined();
    const args = buildArgs(
      { kind: "local", path: "/tmp/Inkling-2-Mini-UD-Q4_K_M.gguf", alias: "inkling" },
      profile!.serverArgs,
    );
    expect(args).toEqual(expect.arrayContaining(["--ctx-size", String(inklingFastCtxTier(totalmem())), "--batch-size", "512"]));
    expect(args.indexOf("512")).toBeGreaterThan(args.indexOf("256"));
    expect(args.indexOf("q4_0")).toBeGreaterThan(args.indexOf("q8_0"));
  });

  test("目录配对返回文件与 spec（GGUF 魔数校验通过才算）", () => {
    const dir = mkdtempSync(path.join(tmpdir(), "inkling-draft-"));
    try {
      writeFileSync(path.join(dir, "Inkling-2-Mini-UD-Q4_K_M.gguf"), "GGUF-fake-main");
      writeFileSync(path.join(dir, "Inkling-2-Mini-DFlash2-Draft-Q4_K_M.gguf"), "GGUF-fake-draft");
      const main = path.join(dir, "Inkling-2-Mini-UD-Q4_K_M.gguf");
      expect(resolveDraftFor(main, false)).toBeNull();
      expect(resolveDraftFor(main, true)).toEqual({
        file: path.join(dir, "Inkling-2-Mini-DFlash2-Draft-Q4_K_M.gguf"),
        spec: "draft-dflash2",
      });
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
