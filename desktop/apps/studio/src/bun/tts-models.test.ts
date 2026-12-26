import { afterAll, afterEach, beforeAll, describe, expect, test } from "bun:test";
import { chmodSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "fs";
import os from "os";
import path from "path";

import { updateSettings } from "./db/settings";
import { getDataDir } from "./paths";
import {
  cancelTTSModelDownload,
  clearTTSFileListCache,
  downloadTTSModel,
  filesFromGitLsTree,
  filesFromHfTree,
  isTTSModelDownloaded,
  resolveTTSFileList,
  TTS_MODEL_CATALOG,
  type TTSCatalogEntry,
} from "./tts-models";
import { rmTree } from "./test-support/rm-tree";

const tmpRoot = path.join(os.tmpdir(), `yanzhiti-tts-models-test-${Date.now()}`);

/** 读取临时数据目录里的 tts 日志（用于断言取消事件的阶段）。 */
function ttsLogEntries(): { event: string; detail?: Record<string, unknown> }[] {
  const p = path.join(getDataDir(), "logs", "app.log");
  if (!existsSync(p)) return [];
  return readFileSync(p, "utf8")
    .split("\n")
    .filter(Boolean)
    .flatMap((line) => {
      try {
        const o = JSON.parse(line) as {
          source?: string;
          event: string;
          detail?: Record<string, unknown>;
        };
        return o.source === "tts" ? [o] : [];
      } catch {
        return [];
      }
    });
}

function makeEntry(
  id: string,
  opts: { keyFiles?: string[]; expectedFiles?: string[]; heuristic?: boolean; repo?: string } = {},
): TTSCatalogEntry {
  return {
    id,
    name: id,
    description: id,
    source: "vllm",
    hfRepo: opts.repo ?? "org/repo",
    languages: [],
    keyFiles: opts.keyFiles,
    expectedFiles: opts.expectedFiles,
    heuristic: opts.heuristic,
  };
}

/** 造一个模型目录：files 里给字节数，0 表示不创建；支持子目录。 */
function seed(id: string, files: Record<string, number>): void {
  const dir = path.join(tmpRoot, id);
  mkdirSync(dir, { recursive: true });
  for (const [name, size] of Object.entries(files)) {
    if (size <= 0) continue;
    const full = path.join(dir, name);
    mkdirSync(path.dirname(full), { recursive: true });
    writeFileSync(full, Buffer.alloc(size));
  }
}

/** 写入一个真正的 git-lfs 指针文件（百字节级，内容以 version https://git-lfs 开头）。 */
function seedPointer(id: string, name: string, oid = "a".repeat(64)): void {
  const full = path.join(tmpRoot, id, name);
  mkdirSync(path.dirname(full), { recursive: true });
  writeFileSync(
    full,
    `version https://git-lfs.github.com/spec/v1\noid sha256:${oid}\nsize 123456789\n`,
  );
}

beforeAll(() => {
  mkdirSync(tmpRoot, { recursive: true });
  updateSettings({ TTS_MODELS_DIR: tmpRoot });
});

afterAll(async () => {
  try {
    await rmTree(tmpRoot);
  } catch {
    // ignore
  }
});

afterEach(() => clearTTSFileListCache());

describe("TTS 模型完成判定（catalog 关键文件）", () => {
  test("每个 vllm 模型都声明了关键元数据文件，且能确定完整清单（否则标启发式）", () => {
    const vllm = TTS_MODEL_CATALOG.filter((e) => e.source === "vllm");
    expect(vllm.length).toBeGreaterThan(0);
    for (const entry of vllm) {
      expect(entry.keyFiles?.length).toBeGreaterThan(0);
      // 关键文件必须是期望清单的子集：清单存在时两者都要逐一真实存在。
      for (const f of entry.keyFiles ?? []) {
        expect(entry.expectedFiles).toContain(f);
      }
      expect(entry.expectedFiles?.length ?? 0).toBeGreaterThan(0);
    }
  });

  test("只有权重、缺 catalog 关键文件 → 未完成", () => {
    const entry = makeEntry("only-weights", { keyFiles: ["config.json"] });
    seed("only-weights", { "model.safetensors": 2 * 1024 * 1024 });
    expect(isTTSModelDownloaded(entry)).toBe(false);
  });

  test("关键文件 + 真实权重 → 完成", () => {
    const entry = makeEntry("complete", { keyFiles: ["config.json"] });
    seed("complete", { "config.json": 4096, "model.safetensors": 2 * 1024 * 1024 });
    expect(isTTSModelDownloaded(entry)).toBe(true);
  });

  test("权重只是 git-lfs 指针（很小）→ 未完成", () => {
    const entry = makeEntry("lfs-only", { keyFiles: ["config.json"] });
    seed("lfs-only", { "config.json": 4096, "model.safetensors": 130 });
    expect(isTTSModelDownloaded(entry)).toBe(false);
  });

  test("声明的多个关键文件必须全部存在（不再「任一存在即可」）", () => {
    const entry = makeEntry("all-key-files", { keyFiles: ["a.yaml", "b.yaml", "config.json"] });
    seed("all-key-files", { "b.yaml": 2048, "llm.pt": 2 * 1024 * 1024 });
    expect(isTTSModelDownloaded(entry)).toBe(false);
    seed("all-key-files", { "a.yaml": 2048, "config.json": 2048 });
    expect(isTTSModelDownloaded(entry)).toBe(true);
  });
});

describe("TTS 期望文件清单与 LFS 指针", () => {
  test("只下了一半分片（s2-pro 缺第二个 shard）→ 未完成", () => {
    const entry = TTS_MODEL_CATALOG.find((e) => e.id === "s2-pro")!;
    rmSync(path.join(tmpRoot, "s2-pro"), { recursive: true, force: true });
    const files: Record<string, number> = {
      "config.json": 4096,
      "tokenizer_config.json": 4096,
      "model-00001-of-00002.safetensors": 2 * 1024 * 1024,
    };
    seed("s2-pro", files);
    expect(isTTSModelDownloaded(entry)).toBe(false);
  });

  test("分片与元数据齐全 → 完成", () => {
    const entry = TTS_MODEL_CATALOG.find((e) => e.id === "s2-pro")!;
    rmSync(path.join(tmpRoot, "s2-pro"), { recursive: true, force: true });
    const files: Record<string, number> = {};
    for (const f of entry.expectedFiles ?? []) files[f] = 4096;
    files["model-00001-of-00002.safetensors"] = 2 * 1024 * 1024;
    files["model-00002-of-00002.safetensors"] = 2 * 1024 * 1024;
    seed("s2-pro", files);
    expect(isTTSModelDownloaded(entry)).toBe(true);
  });

  test("期望文件仍是 LFS 指针（没跑成 lfs pull）→ 未完成", () => {
    const entry = makeEntry("lfs-pointer", {
      keyFiles: ["config.json"],
      expectedFiles: ["config.json", "model.safetensors"],
    });
    seed("lfs-pointer", { "config.json": 4096 });
    seedPointer("lfs-pointer", "model.safetensors");
    expect(isTTSModelDownloaded(entry)).toBe(false);
  });

  test("目录里任何残留的 LFS 指针都会让判定失败", () => {
    const entry = makeEntry("lfs-extra", {
      keyFiles: ["config.json"],
      expectedFiles: ["config.json", "model.safetensors"],
    });
    seed("lfs-extra", { "config.json": 4096, "model.safetensors": 2 * 1024 * 1024 });
    expect(isTTSModelDownloaded(entry)).toBe(true);
    // 多出来一个分片只下到指针 —— 目录整体就是残缺的。
    seedPointer("lfs-extra", "model-00002-of-00002.safetensors");
    expect(isTTSModelDownloaded(entry)).toBe(false);
  });

  test("启发式模型：无完整清单时靠「关键文件全在 + 无指针 + 真实权重」通过", () => {
    const entry = makeEntry("heuristic", {
      keyFiles: ["config.json"],
      heuristic: true,
    });
    seed("heuristic", { "config.json": 4096, "model.safetensors": 2 * 1024 * 1024 });
    expect(isTTSModelDownloaded(entry)).toBe(true);
    // 只要多出一个指针就失败，启发式不放松这条硬判据。
    seedPointer("heuristic", "extra.safetensors");
    expect(isTTSModelDownloaded(entry)).toBe(false);
  });
});

describe("远端文件清单解析与回退", () => {
  const hash = "ab".repeat(32);

  test("HF tree：过滤目录项，lfs.oid 作为内容 sha256", () => {
    const files = filesFromHfTree([
      { type: "directory", path: "speech_tokenizer", size: 0, oid: "deadbeef" },
      { type: "file", path: ".gitattributes", size: 1519 },
      { type: "file", path: "config.json", size: 4908 },
      { type: "file", path: "model.safetensors", size: 100, lfs: { oid: hash, size: 100 } },
    ]);
    expect(files?.map((f) => f.path)).toEqual([
      ".gitattributes",
      "config.json",
      "model.safetensors",
    ]);
    expect(files?.find((f) => f.path === "model.safetensors")?.sha256).toBe(hash);
    expect(files?.find((f) => f.path === "config.json")?.sha256).toBeNull();
  });

  test("git ls-tree：只收 blob，带路径与大小", () => {
    const text = [
      "100644 blob 1111111111111111111111111111111111111111 4908\tconfig.json",
      "100644 blob 2222222222222222222222222222222222222222 100\tmodel.safetensors",
      "160000 commit 3333333333333333333333333333333333333333 -\tsubmodule",
    ].join("\n");
    const files = filesFromGitLsTree(text);
    expect(files?.map((f) => f.path)).toEqual(["config.json", "model.safetensors"]);
    expect(files?.[0]?.size).toBe(4908);
  });

  test("远端清单多了一个本地没有的文件 → 未完成", () => {
    const entry = makeEntry("remote-extra", { keyFiles: ["config.json"] });
    seed("remote-extra", { "config.json": 4096, "model.safetensors": 2 * 1024 * 1024 });
    expect(isTTSModelDownloaded(entry, ["config.json", "model.safetensors", "extra.bin"])).toBe(
      false,
    );
  });

  test("远端清单比 catalog 少一个文件（本地也没有）→ 判定以远端为准，完成", () => {
    const entry = makeEntry("remote-fewer", {
      keyFiles: ["config.json"],
      expectedFiles: ["config.json", "model.safetensors", "removed.bin"],
    });
    seed("remote-fewer", { "config.json": 4096, "model.safetensors": 2 * 1024 * 1024 });
    expect(isTTSModelDownloaded(entry, ["config.json", "model.safetensors"])).toBe(true);
  });

  test("远端不可用 → 回退 catalog 常量并标 heuristic", async () => {
    const entry = makeEntry("offline", {
      keyFiles: ["config.json"],
      expectedFiles: ["config.json", "model.safetensors"],
    });
    const failingFetch = (async () => {
      throw new Error("offline");
    }) as unknown as typeof fetch;
    const result = await resolveTTSFileList(entry, { fetchImpl: failingFetch, timeoutMs: 10 });
    expect(result.source).toBe("catalog");
    expect(result.heuristic).toBe(true);
    expect(result.files?.map((f) => f.path)).toEqual(["config.json", "model.safetensors"]);
  });

  test("远端清单解析成功后进内存缓存，第二次不再发请求", async () => {
    const entry = makeEntry("cached", {
      expectedFiles: ["config.json", "model.safetensors"],
      repo: "org/cached-repo",
    });
    let calls = 0;
    const okFetch = (async () => {
      calls += 1;
      return new Response(
        JSON.stringify([
          { type: "file", path: "config.json", size: 4096 },
          { type: "file", path: "model.safetensors", size: 100, lfs: { oid: hash } },
        ]),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    }) as unknown as typeof fetch;
    const first = await resolveTTSFileList(entry, { fetchImpl: okFetch, timeoutMs: 10 });
    expect(first.source).toBe("hf-api");
    expect(first.files?.length).toBe(2);
    expect(calls).toBe(1);

    const failingFetch = (async () => {
      throw new Error("should not be called");
    }) as unknown as typeof fetch;
    const second = await resolveTTSFileList(entry, { fetchImpl: failingFetch, timeoutMs: 10 });
    expect(second.source).toBe("hf-api");
    expect(calls).toBe(1);
  });
});

// ---------------------------------------------------------------------------
// 取消句柄生命周期：clone 与 `git lfs pull` 必须共用同一个进行中记录，
// 否则最长的 lfs 阶段取消会恒返回 false。这里用假 git 复现真实时序。
// ---------------------------------------------------------------------------

type FakeGitFile = { path: string; size: number; pointer?: boolean };

const fakeBinDir = path.join(tmpRoot, "fake-git-bin");
const fakeGitStateDir = path.join(tmpRoot, "fake-git-state");
const fakeGitScriptPath = path.join(fakeBinDir, "fake-git.js");

/** 无 `$` 插值的假 git 脚本：只实现下载流程真正用到的子命令。 */
const FAKE_GIT_SCRIPT = `import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from "fs";
import path from "path";

const args = process.argv.slice(2);
const mode = process.env.FAKE_GIT_MODE;
const stateDir = process.env.FAKE_GIT_STATE;
// detectGitLfs 用 spawnSync 且不显式传 env，可能拿不到测试注入的环境变量 —— 这里必须容错。
if (stateDir) appendFileSync(path.join(stateDir, "invoked.log"), args.join(" ") + "\\n");

function files() {
  return JSON.parse(readFileSync(path.join(stateDir, "files.json"), "utf8"));
}
function writePointer(dir, f) {
  const full = path.join(dir, f.path);
  mkdirSync(path.dirname(full), { recursive: true });
  writeFileSync(full, ["version https://git-lfs.github.com/spec/v1", "oid sha256:" + "0".repeat(64), "size " + f.size, ""].join("\\n"));
}
function writeReal(dir, f) {
  const full = path.join(dir, f.path);
  mkdirSync(path.dirname(full), { recursive: true });
  writeFileSync(full, Buffer.alloc(f.size));
}

if (args[0] === "lfs" && args[1] === "version") {
  process.stdout.write("git-lfs/3.4.0 (fake)\\n");
  process.exit(0);
}

if (args[0] === "clone") {
  const dest = args[args.length - 1];
  mkdirSync(path.join(dest, ".git"), { recursive: true });
  if (mode === "hang-clone") {
    const hb = path.join(stateDir, "clone.heartbeat");
    writeFileSync(hb, String(Date.now()));
    writeFileSync(path.join(stateDir, "clone.started"), String(Date.now()));
    const timer = setInterval(() => {
      try {
        writeFileSync(hb, String(Date.now()));
      } catch {}
    }, 50);
    // 永远挂住，直到被 cancel 杀掉（心跳用于证明进程真的死了）。
    await new Promise(() => {});
  } else {
    for (const f of files()) {
      if (f.pointer) writePointer(dest, f);
      else writeReal(dest, f);
    }
    process.exit(0);
  }
}

const ci = args.indexOf("-C");
const dir = ci >= 0 ? args[ci + 1] : process.cwd();
const sub = ci >= 0 ? args[ci + 2] : args[0];
const sub2 = ci >= 0 ? args[ci + 3] : args[1];

if (sub === "ls-tree") process.exit(0);
if (sub === "lfs" && sub2 === "ls-files") process.exit(0);

if (sub === "lfs" && sub2 === "pull") {
  const hb = path.join(stateDir, "lfs-pull.heartbeat");
  writeFileSync(hb, String(Date.now()));
  writeFileSync(path.join(stateDir, "lfs-pull.started"), String(Date.now()));
  const timer = setInterval(() => {
    try {
      writeFileSync(hb, String(Date.now()));
    } catch {}
  }, 50);
  if (mode === "hang-lfs") {
    // 挂住等取消；不能落到脚本末尾的 process.exit(0)，否则会假装 lfs pull 已完成。
    await new Promise(() => {});
  } else {
    for (const f of files()) writeReal(dir, f);
    clearInterval(timer);
    writeFileSync(path.join(stateDir, "lfs-pull.done"), String(Date.now()));
    process.exit(0);
  }
}

process.exit(0);
`;

/** 在 PATH 最前面放一个假 git（Windows 用 .cmd 转发给 bun），跑完恢复环境。 */
async function withFakeGit<T>(
  mode: "success" | "hang-lfs" | "hang-clone",
  files: FakeGitFile[],
  fn: () => Promise<T>,
): Promise<T> {
  rmSync(fakeBinDir, { recursive: true, force: true });
  rmSync(fakeGitStateDir, { recursive: true, force: true });
  mkdirSync(fakeBinDir, { recursive: true });
  mkdirSync(fakeGitStateDir, { recursive: true });
  writeFileSync(path.join(fakeGitStateDir, "files.json"), JSON.stringify(files));
  writeFileSync(fakeGitScriptPath, FAKE_GIT_SCRIPT);
  const bun = process.execPath;
  if (process.platform === "win32") {
    writeFileSync(
      path.join(fakeBinDir, "git.cmd"),
      `@echo off\r\n"${bun}" "${fakeGitScriptPath}" %*\r\n`,
    );
  } else {
    const shim = path.join(fakeBinDir, "git");
    writeFileSync(shim, `#!/bin/sh\nexec "${bun}" "${fakeGitScriptPath}" "$@"\n`);
    chmodSync(shim, 0o755);
  }
  const saved = {
    PATH: process.env.PATH,
    FAKE_GIT_MODE: process.env.FAKE_GIT_MODE,
    FAKE_GIT_STATE: process.env.FAKE_GIT_STATE,
  };
  process.env.PATH = fakeBinDir + path.delimiter + (saved.PATH ?? "");
  process.env.FAKE_GIT_MODE = mode;
  process.env.FAKE_GIT_STATE = fakeGitStateDir;
  try {
    return await fn();
  } finally {
    for (const [k, v] of Object.entries(saved)) {
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
  }
}

async function waitForFile(file: string, timeoutMs = 10_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!existsSync(file)) {
    if (Date.now() > deadline) throw new Error(`等待超时：${file}`);
    await Bun.sleep(20);
  }
}

describe("TTS 下载取消覆盖整个生命周期", () => {
  const entry = TTS_MODEL_CATALOG.find((e) => e.id === "s2-pro")!;

  function fakeFiles(pointerWeights: boolean): FakeGitFile[] {
    return (entry.expectedFiles ?? []).map((p) => ({
      path: p,
      size: p.endsWith(".safetensors") ? 2 * 1024 * 1024 : 4096,
      pointer: pointerWeights && p.endsWith(".safetensors"),
    }));
  }

  test("clone 已完成、正在 git lfs pull 时取消：返回 true、子进程被收掉、状态回到未下载", async () => {
    rmSync(path.join(tmpRoot, "s2-pro"), { recursive: true, force: true });
    const logStart = ttsLogEntries().length;

    await withFakeGit("hang-lfs", fakeFiles(true), async () => {
      const run = downloadTTSModel("s2-pro");
      // marker 由假 git 在 clone 退出后才写：等到它出现，就说明已进入最长的 lfs 阶段。
      await waitForFile(path.join(fakeGitStateDir, "lfs-pull.started"));

      // 旧实现在 clone 结束时就删掉了取消句柄，这里会返回 false。
      expect(cancelTTSModelDownload("s2-pro")).toBe(true);

      const result = await run;
      expect(result.ok).toBe(false);
      expect(result.error ?? "").toContain("取消");
    });

    // 取消是预期行为：记取消事件（阶段 lfs_pull），不记 lfs 失败。
    const entries = ttsLogEntries().slice(logStart);
    const canceled = entries.find((e) => e.event === "tts.model_download_canceled");
    expect(canceled?.detail?.phase).toBe("lfs_pull");
    expect(entries.some((e) => e.event === "tts.model_lfs_pull_failed")).toBe(false);

    // 取消后残留目录被清掉 → 判定回到「未下载」。
    expect(existsSync(path.join(tmpRoot, "s2-pro"))).toBe(false);
    expect(isTTSModelDownloaded(entry)).toBe(false);
    // 句柄已经随流程结束清理，再次取消不再命中。
    expect(cancelTTSModelDownload("s2-pro")).toBe(false);

    // 子进程真的被杀了：心跳文件不再更新。
    const hb = path.join(fakeGitStateDir, "lfs-pull.heartbeat");
    expect(existsSync(hb)).toBe(true);
    const frozen = readFileSync(hb, "utf8");
    await Bun.sleep(300);
    expect(readFileSync(hb, "utf8")).toBe(frozen);
  });

  function clearMarkers(): void {
    for (const name of [
      "clone.started",
      "clone.heartbeat",
      "lfs-pull.started",
      "lfs-pull.heartbeat",
      "lfs-pull.done",
      "invoked.log",
    ]) {
      rmSync(path.join(fakeGitStateDir, name), { force: true });
    }
  }

  test("clone 正在跑时取消：返回 true、子进程被收掉、目录清理、判定回未下载", async () => {
    rmSync(path.join(tmpRoot, "s2-pro"), { recursive: true, force: true });
    const logStart = ttsLogEntries().length;

    await withFakeGit("hang-clone", fakeFiles(true), async () => {
      const run = downloadTTSModel("s2-pro");
      await waitForFile(path.join(fakeGitStateDir, "clone.started"));

      expect(cancelTTSModelDownload("s2-pro")).toBe(true);

      const result = await run;
      expect(result.ok).toBe(false);
      expect(result.error ?? "").toContain("取消");
    });

    // clone 阶段取消：记取消事件（阶段 clone），不应出现 clone_failed / download_failed。
    const entries = ttsLogEntries().slice(logStart);
    const canceled = entries.find((e) => e.event === "tts.model_download_canceled");
    expect(canceled?.detail?.phase).toBe("clone");
    expect(entries.some((e) => e.event === "tts.model_clone_failed")).toBe(false);
    expect(entries.some((e) => e.event === "tts.model_download_failed")).toBe(false);

    expect(existsSync(path.join(tmpRoot, "s2-pro"))).toBe(false);
    expect(isTTSModelDownloaded(entry)).toBe(false);
    expect(cancelTTSModelDownload("s2-pro")).toBe(false);

    const hb = path.join(fakeGitStateDir, "clone.heartbeat");
    expect(existsSync(hb)).toBe(true);
    const frozen = readFileSync(hb, "utf8");
    await Bun.sleep(300);
    expect(readFileSync(hb, "utf8")).toBe(frozen);
  });

  test("同 id 并发：第二次被拒，第一次结束后可以重新开始", async () => {
    rmSync(path.join(tmpRoot, "s2-pro"), { recursive: true, force: true });

    await withFakeGit("hang-lfs", fakeFiles(true), async () => {
      const first = downloadTTSModel("s2-pro");
      await waitForFile(path.join(fakeGitStateDir, "lfs-pull.started"));

      const second = await downloadTTSModel("s2-pro");
      expect(second.ok).toBe(false);
      expect(second.error ?? "").toContain("正在下载");

      expect(cancelTTSModelDownload("s2-pro")).toBe(true);
      const firstResult = await first;
      expect(firstResult.ok).toBe(false);

      // 第一次真正结束后（finally 已清理），同一 id 可以重新开始。
      clearMarkers();
      const third = downloadTTSModel("s2-pro");
      await waitForFile(path.join(fakeGitStateDir, "lfs-pull.started"));
      expect(cancelTTSModelDownload("s2-pro")).toBe(true);
      const thirdResult = await third;
      expect(thirdResult.ok).toBe(false);
      expect(thirdResult.error ?? "").toContain("取消");
    });

    expect(cancelTTSModelDownload("s2-pro")).toBe(false);
    expect(isTTSModelDownloaded(entry)).toBe(false);
  });

  test("传入已 abort 的 signal：入口直接返回取消，不启动任何子进程", async () => {
    rmSync(path.join(tmpRoot, "s2-pro"), { recursive: true, force: true });

    await withFakeGit("success", fakeFiles(true), async () => {
      const ac = new AbortController();
      ac.abort();
      const result = await downloadTTSModel("s2-pro", undefined, ac.signal);
      expect(result.ok).toBe(false);
      expect(result.error ?? "").toContain("取消");
      // 假 git 一次都没被调用，目录也没建。
      expect(existsSync(path.join(fakeGitStateDir, "invoked.log"))).toBe(false);
      expect(existsSync(path.join(tmpRoot, "s2-pro"))).toBe(false);
    });
  });

  test("流程正常结束后取消句柄被清理（再次 cancel 返回 false）", async () => {
    rmSync(path.join(tmpRoot, "s2-pro"), { recursive: true, force: true });
    const remote = entry.expectedFiles ?? [];
    // 预热远端清单缓存：下载流程里的 resolveTTSFileList 只用缓存，不发真实请求。
    const fetchOk = (async () =>
      new Response(JSON.stringify(remote.map((p) => ({ type: "file", path: p, size: 4096 }))), {
        status: 200,
        headers: { "content-type": "application/json" },
      })) as unknown as typeof fetch;
    await resolveTTSFileList(entry, { fetchImpl: fetchOk, timeoutMs: 10 });

    await withFakeGit("success", fakeFiles(true), async () => {
      const result = await downloadTTSModel("s2-pro");
      expect(result.ok).toBe(true);
      expect(isTTSModelDownloaded(entry)).toBe(true);
    });

    expect(cancelTTSModelDownload("s2-pro")).toBe(false);
  });
});

describe("TTS 下载入口守卫", () => {
  test("没有在下载时取消返回 false", () => {
    expect(cancelTTSModelDownload("complete")).toBe(false);
  });

  test("缺 git 时明确报错（而不是拖到所有镜像超时）", async () => {
    // 前面的用例可能已经把 s2-pro 造「完整」了；这里必须从「未下载」开始，
    // 否则入口会直接返回 ok 而走不到 git 检测。
    rmSync(path.join(tmpRoot, "s2-pro"), { recursive: true, force: true });
    const originalPath = process.env.PATH;
    process.env.PATH = "";
    try {
      const r = await downloadTTSModel("s2-pro");
      expect(r.ok).toBe(false);
      expect(r.error ?? "").toContain("git");
    } finally {
      process.env.PATH = originalPath;
    }
  });
});
