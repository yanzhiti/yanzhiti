/**
 * 能力总览（Capability Overview）：一次聚合「Agent 能干什么」的五项能力三态。
 *
 * 用途：Agent 首屏空态的能力总览卡 —— 新用户第一眼看到「它会听 / 会说 / 会看 /
 * 会画 / 会动」，每行一个状态点（本地=绿 / 在线=蓝 / 未配置=灰），3 秒知道现在
 * 能干什么、还差什么。
 *
 * 口径刻意与各功能页的实际判定一致（不引入第二套真相）：
 * - 听 = 语音页 ASR：whisper 引擎装好 → local；远程厂商配了 → cloud；
 * - 说 = 通话合成回退链口径：audio.cpp 引擎+模型真实可用 → local（callTtsLocalReady，
 *   不读设置开关——那个会与实际错位）；厂商 → cloud；Edge 永远兜底 → cloud；
 * - 看 = OCR：tesseract / PaddleOCR 任一装好 → local；VLM/厂商 → cloud；
 * - 画 = 生图：mlx 后端且引擎装好 → local；ComfyUI/云端厂商 → cloud；
 * - 动 = 生视频：ComfyUI/云端厂商 → cloud（本地视频生成暂无）。
 *
 * 只回 {id, tier}，文案由前端 i18n 渲染（后端不掺中文，双语才不会漏）。
 */
import { getAsrStatus, getASRProviderConfig } from "./asr";
import { callTtsLocalReady } from "./tts-local";
import { getTTSProviderConfig } from "./voice";
import { getOcrStatus, getOcrProviderConfig } from "./ocr";
import { getPpOcrStatus } from "./ppocr";
import { getImageGenConfig } from "./image-gen";
import { getVideoGenConfig } from "./video-gen";
import { getMlxGenStatus } from "./mlx-gen";
import { getDiffusersGenStatus } from "./diffusers-gen";

export type CapabilityTier = "local" | "cloud" | "none";

export type CapabilityId = "listen" | "speak" | "see" | "draw" | "move";

export type CapabilityItem = {
  id: CapabilityId;
  tier: CapabilityTier;
};

export type CapabilityOverview = CapabilityItem[];

export async function getCapabilityOverview(): Promise<CapabilityOverview> {
  // 单引擎探测失败不应让整张能力总览卡失败（首屏空白）：任一探测抛错时降级为"未安装"，
  // 其余探测正常聚合。探测函数本应只读，抛错说明引擎/数据目录异常，降级比整体 500 更稳。
  // probe 在失败时返回 null，聚合侧对 null 统一按"未安装"处理，避免手写完整降级对象。
  const probe = async <T>(fn: () => Promise<T> | T): Promise<T | null> => {
    try {
      return await fn();
    } catch {
      return null;
    }
  };

  const [asr, ttsLocal, ocr, ppocr, mlx, diffusers] = await Promise.all([
    probe(getAsrStatus),
    probe(callTtsLocalReady),
    probe(getOcrStatus),
    probe(getPpOcrStatus),
    probe(getMlxGenStatus),
    probe(getDiffusersGenStatus),
  ]);
  // 设置读取是纯同步读取，但仍兜底，避免单字段异常拖垮整张卡。
  const readSetting = <T>(fn: () => T): T | null => {
    try {
      return fn();
    } catch {
      return null;
    }
  };
  const asrProvider = readSetting(getASRProviderConfig);
  const ttsProvider = readSetting(getTTSProviderConfig);
  const ocrProvider = readSetting(getOcrProviderConfig);
  const img = readSetting(getImageGenConfig);
  const vid = readSetting(getVideoGenConfig);

  // 聚合：探测失败（null）一律视为"未安装 / 未配置"，读不到就按空值兜底。
  const asrInstalled = asr?.engineInstalled ?? false;
  const asrBase = asrProvider?.base ?? "";
  const ttsLocalReady = ttsLocal?.ready ?? false;
  const ttsBase = ttsProvider?.base ?? "";
  const ocrLocal = (ocr?.tesseractInstalled ?? false) || (ppocr?.engineInstalled ?? false);
  const ocrCloud = (ocrProvider?.providerId ?? "") || ocr?.engine === "vlm";
  const mlxInstalled = mlx?.engineInstalled ?? false;
  const diffusersInstalled = diffusers?.engineInstalled ?? false;
  const imgBackend = img?.backend ?? "mlx";
  const imgProviderId = img?.providerId ?? "";
  const vidBackend = vid?.backend ?? "";
  const vidProviderId = vid?.providerId ?? "";

  const listen: CapabilityItem = asrInstalled
    ? { id: "listen", tier: "local" }
    : asrBase
      ? { id: "listen", tier: "cloud" }
      : { id: "listen", tier: "none" };

  // 说：Edge 免密钥永远兜底（与 synthesizeCallSpeech 同口径），最差也是 cloud。
  const speak: CapabilityItem = ttsLocalReady
    ? { id: "speak", tier: "local" }
    : ttsBase
      ? { id: "speak", tier: "cloud" }
      : { id: "speak", tier: "cloud" };

  const see: CapabilityItem = ocrLocal
    ? { id: "see", tier: "local" }
    : ocrCloud
      ? { id: "see", tier: "cloud" }
      : { id: "see", tier: "none" };

  const draw: CapabilityItem =
    (imgBackend === "mlx" && mlxInstalled) || (imgBackend === "diffusers" && diffusersInstalled)
      ? { id: "draw", tier: "local" }
      : imgBackend === "comfyui" || imgProviderId
        ? { id: "draw", tier: "cloud" }
        : { id: "draw", tier: "none" };

  const move: CapabilityItem =
    vidBackend === "comfyui" || vidProviderId
      ? { id: "move", tier: "cloud" }
      : { id: "move", tier: "none" };

  return [listen, speak, see, draw, move];
}
