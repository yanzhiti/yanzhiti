import { describe, expect, test } from "bun:test";
import path from "path";

import { getModelsBaseDir, lfsSha256FromApi, modelDestPath } from "./modelscope";

/**
 * 落盘路径的穿越防线：repo / fileName 都来自 RPC 与控制套接字。
 * `repo=".."` 曾让 base 变成数据目录，cancel/remove 便能删掉数据目录根下的任意文件。
 */
describe("modelDestPath 穿越防线", () => {
  test("repo 为点段时直接拒绝，绝不落到数据目录", () => {
    expect(modelDestPath("..", "yanzhiti-desk.db")).toBeNull();
    expect(modelDestPath(".", "x")).toBeNull();
    expect(modelDestPath("a/..", "x")).toBeNull();
    expect(modelDestPath("a\\..", "x")).toBeNull();
  });

  test("fileName 仍然不能穿越", () => {
    expect(modelDestPath("Qwen/Qwen3.5-4B", "../../yanzhiti-desk.db")).toBeNull();
    expect(modelDestPath("Qwen/Qwen3.5-4B", "a/b/../../../../x")).toBeNull();
  });

  test("正常仓库的落盘路径严格位于 models 根目录内", () => {
    const dest = modelDestPath("Qwen/Qwen3.5-4B", "model.safetensors");
    expect(dest).not.toBeNull();
    const rel = path.relative(getModelsBaseDir(), dest!);
    expect(rel.startsWith("..")).toBe(false);
    expect(path.isAbsolute(rel)).toBe(false);
  });
});

describe("HF LFS 摘要解析", () => {
  const hash = "ab".repeat(32);

  test("hf-mirror 的 lfs.sha256（/api/models?blobs=true 实测形状）", () => {
    expect(
      lfsSha256FromApi(
        {
          siblings: [
            { rfilename: "model.safetensors", lfs: { sha256: hash, size: 123, pointerSize: 135 } },
          ],
        },
        "model.safetensors",
      ),
    ).toBe(hash);
  });

  test("tree API 的 lfs.oid（/tree/main 实测形状）同样可用", () => {
    expect(
      lfsSha256FromApi(
        { siblings: [{ rfilename: "model.safetensors", lfs: { oid: hash, size: 123 } }] },
        "model.safetensors",
      ),
    ).toBe(hash);
  });

  test("只有 lfs.size、没有摘要 → 没有校验源", () => {
    expect(
      lfsSha256FromApi(
        { siblings: [{ rfilename: "model.safetensors", lfs: { size: 123 } }] },
        "model.safetensors",
      ),
    ).toBeNull();
  });

  test("文件不存在 / 返回结构异常 → null", () => {
    expect(
      lfsSha256FromApi(
        { siblings: [{ rfilename: "other.bin", lfs: { sha256: hash } }] },
        "model.safetensors",
      ),
    ).toBeNull();
    expect(lfsSha256FromApi(null, "model.safetensors")).toBeNull();
    expect(
      lfsSha256FromApi({ siblings: [{ rfilename: "x", lfs: { sha256: "not-a-hash" } }] }, "x"),
    ).toBeNull();
  });
});
