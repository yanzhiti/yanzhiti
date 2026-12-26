/**
 * Pixelle-Video 接入冒烟测试（Phase 1：feature flag 关闭态）。
 *
 * 不启动 Python worker、不连外网 —— 只验证宿主侧接线：
 *   1. vendor 目录完整性（worker.py / pixelle_video 包 / 模板 / bgm / config）
 *   2. getPixelleStatus 在无 venv 环境下返回合理状态
 *   3. stopPixelleWorker 无 worker 时安全返回
 *   4. submitVideoGeneration pixelle 分支：创建 processing 记录（backend=pixelle）
 *   5. fire-and-forget 失败路径：引擎未安装 → 记录回填 failed + 错误信息
 *   6. VIDEO_PIXELLE_* settings 默认值
 *   7. 记录删除
 *
 * 跑法：bun scripts/pixelle-smoke.ts
 *
 * 注意：项目模块（含 db）必须在 YANZHITI_DATA_DIR 设置之后再动态 import，
 * 否则静态 import 被提升、env 未生效时会连到真实应用数据库。
 */
import { existsSync, mkdtempSync } from "fs";
import { tmpdir } from "os";
import path from "path";
import { cleanupDataDir } from "./cleanup-data-dir";
import type * as VideoGenT from "../src/bun/video-gen";
import type * as PixelleT from "../src/bun/video-pixelle";

process.env.YANZHITI_DATA_DIR = mkdtempSync(path.join(tmpdir(), "pixelle-smoke-"));
process.env.NODE_ENV = "production";

type VideoRecordRow = VideoGenT.VideoRecordRow;

let failed = 0;
function check(name: string, cond: boolean, detail?: string) {
  if (cond) {
    console.log(`  ✓ ${name}`);
  } else {
    failed++;
    console.error(`  ✗ ${name}${detail ? ` — ${detail}` : ""}`);
  }
}

async function pollUntilSettled(VideoGen: typeof VideoGenT, id: number): Promise<VideoRecordRow> {
  for (let i = 0; i < 60; i++) {
    const [row] = await VideoGen.pollVideoRecords([id]);
    if (row && row.status !== "processing") return row;
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`record ${id} still processing after timeout`);
}

async function main() {
  // env 就绪后再动态加载项目模块
  const VideoGen = (await import("../src/bun/video-gen")) as typeof VideoGenT;
  const Pixelle = (await import("../src/bun/video-pixelle")) as typeof PixelleT;
  const { getSetting } = await import("../src/bun/db/settings");

  // ---------- 1. vendor 目录完整性 ----------
  console.log("vendor 目录完整性：");
  {
    const vendorRoot = path.join(import.meta.dir, "..", "src", "bun", "pixelle-lite");
    const mustExist = [
      "worker.py",
      "config.yaml",
      "LICENSE",
      "pixelle_video/__init__.py",
      "pixelle_video/pipelines/standard.py",
      "pixelle_video/services/frame_processor.py",
      "pixelle_video/services/llm_service.py",
      "pixelle_video/services/tts_service.py",
      "templates/1080x1920/static_default.html",
      "templates/1920x1080/image_full.html",
      "templates/1080x1080/image_minimal_framed.html",
      "bgm/default.mp3",
    ];
    for (const rel of mustExist) {
      check(`存在 ${rel}`, existsSync(path.join(vendorRoot, rel)));
    }
  }

  // ---------- 2. getPixelleStatus（无 venv） ----------
  console.log("引擎状态（未安装环境）：");
  {
    const st = await Pixelle.getPixelleStatus();
    check("engineInstalled=false（venv 不存在）", st.engineInstalled === false);
    check("workerRunning=false", st.workerRunning === false);
    check("phase=idle", st.phase === "idle", st.phase);
    check("version 为空串", st.version === "");
  }

  // ---------- 3. stopPixelleWorker（无 worker） ----------
  console.log("停止 worker（空操作）：");
  {
    const r = await Pixelle.stopPixelleWorker();
    check("返回 ok", r.ok === true);
  }

  // ---------- 4. settings 默认值 ----------
  console.log("VIDEO_PIXELLE_* 默认值：");
  {
    check(
      "TTS_VOICE 默认 zh-CN-YunjianNeural",
      getSetting("VIDEO_PIXELLE_TTS_VOICE") === "zh-CN-YunjianNeural",
      getSetting("VIDEO_PIXELLE_TTS_VOICE"),
    );
    check(
      "TTS_SPEED 默认 1.2",
      getSetting("VIDEO_PIXELLE_TTS_SPEED") === "1.2",
      getSetting("VIDEO_PIXELLE_TTS_SPEED"),
    );
    check("LLM_PROVIDER_ID 默认空", getSetting("VIDEO_PIXELLE_LLM_PROVIDER_ID") === "");
    check("LLM_MODEL 默认空", getSetting("VIDEO_PIXELLE_LLM_MODEL") === "");
  }

  // ---------- 5. submit pixelle 分支 + 失败回填 ----------
  console.log("pixelle 提交 + 失败回填：");
  {
    const r = await VideoGen.submitVideoGeneration({
      prompt: "人工智能的未来：从工具到伙伴",
      ratio: "9:16",
      config: { backend: "pixelle" },
    });
    check(
      "提交成功并返回 processing 记录",
      !!r.record && r.record.status === "processing",
      r.error,
    );
    check("记录 backend=pixelle", r.record?.backend === "pixelle", r.record?.backend ?? "");
    const row = await pollUntilSettled(VideoGen, r.record!.id);
    // 引擎未安装 → drivePixelleTask 的 ensureWorker 抛错 → 记录回填 failed
    check("引擎未安装 → 记录 failed", row.status === "failed", `got ${row.status}`);
    check("错误信息包含「未安装」", (row.error ?? "").includes("未安装"), row.error ?? "");
  }

  // ---------- 6. 记录删除 ----------
  console.log("记录管理：");
  {
    const list = VideoGen.listVideoRecords();
    check(
      "列表包含 1 条 pixelle 记录",
      list.length === 1 && list[0]!.backend === "pixelle",
      String(list.length),
    );
    VideoGen.deleteVideoRecord(list[0]!.id);
    check("删除后列表为空", VideoGen.listVideoRecords().length === 0);
  }

  if (failed > 0) {
    console.error(`\n${failed} 项检查未通过`);
    process.exit(1);
  }
  console.log("\n全部通过 ✓");
  await cleanupDataDir();
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
