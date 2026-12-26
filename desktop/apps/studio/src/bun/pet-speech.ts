/**
 * 岛宠一体 B8：白泽开口（docs/dynamic-island-pet-design.md B8 行）。
 *
 * 设计拍板：默认关（PET_TTS_ENABLED）；深夜静音（22–08 点，isPetQuietHour）；
 * 全屏静音（与岛/宠物窗同一套前台全屏感知）；只绑定低频事件——当前唯一
 * 触发点是「回合完成」。
 *
 * 话术 = 确定性预置模板（shared/pet.ts TURN_COMPLETED_LINES），不走模型：
 * 没有用户数据进 prompt，也就没有协议泄漏，不需要 Loomy 那套策略过滤；
 * 失败链路只有一条——合成超时/失败 → audioB64 = null → 渲染层只出气泡
 * （哑巴开口降级），绝不阻塞、绝不重试轰炸。
 *
 * 依赖方向：本模块 import pet-window（isPetAway + 推送）与 island-native，
 * **不** import island-window / island-state（避免 island-state → 本模块 →
 * island-window → island-state 成环）；岛窗扬声器由 island-window 启动时
 * 经 setIslandPetSpeaker 注入，与 pet-window 的 getIslandFrame 同一套手法。
 */

import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { isForegroundFullscreen } from "./island-native";
import { isPetAway, pushPetSpeech } from "./pet-window";
import { synthesizeCallSpeech } from "./voice";
import { PET_TTS, isPetQuietHour, pickTurnCompletedLine, type PetSpeech } from "../shared/pet";

/** 岛窗扬声器（island-window 注入）：宠物在家时白泽在岛上说话。 */
let islandSpeaker: ((speech: PetSpeech) => void) | null = null;

export function setIslandPetSpeaker(fn: ((speech: PetSpeech) => void) | null): void {
  islandSpeaker = fn;
}

function petTtsEnabled(): boolean {
  return getSetting("PET_TTS_ENABLED") === "1";
}

/** 单飞：上一句话还没说完时，新事件直接丢弃（低频事件的防抖闸）。 */
let speaking = false;

/**
 * 回合完成 → 白泽开口。fire-and-forget：门控不满足直接返回 false，
 * 门控通过也只做一次合成尝试（超时 PET_TTS.synthesizeTimeoutMs）。
 */
export function petSpeakTurnCompleted(args: { title: string | null }): boolean {
  if (speaking) return false;
  if (!petTtsEnabled()) return false;
  if (isPetQuietHour(new Date().getHours())) return false;
  // 全屏静音：与岛/宠物窗同一套感知（isForegroundFullscreen null = 判不了，
  // 不静音——宁可开口也别吞掉用户明确开启的功能）。
  if (isForegroundFullscreen() === true) return false;

  const text = pickTurnCompletedLine(args.title);
  speaking = true;
  void deliver({ text }).finally(() => {
    speaking = false;
  });
  return true;
}

/**
 * 系统/Agent 状态提醒 → 白泽开口（**纯气泡**，不走 TTS 合成）。
 *
 * 与回合完成（petSpeakTurnCompleted）的差异：
 * - 不做 TTS：磁盘警告这类状态播报要的是「立即看见」，合成的延迟与失败
 *   路径只会拖累它；气泡总能立即显示。
 * - 不受 TTS 开关与静音时段限制：气泡不出声，深夜也不扰人；PET_TTS_ENABLED
 *   关的是「说话的声音」，不是「看见消息」。
 * - 仍尊重全屏（isForegroundFullscreen === true 跳过）：用户在演示/看片时
 *   不弹气泡——反正通知中心兜底。
 *
 * 返回是否送达了推送调用（目标窗不存在时两端各自静默忽略，返回 true）。
 */
export function petSpeakStatusNotice(text: string): boolean {
  if (isForegroundFullscreen() === true) return false;
  const payload: PetSpeech = { text, audioB64: null };
  try {
    // 宠物在家说给岛、离家说给宠物窗；目标窗不存在时发送端各自静默忽略。
    if (isPetAway()) pushPetSpeech(payload);
    else islandSpeaker?.(payload);
  } catch {
    return false;
  }
  logEvent({
    level: "info",
    source: "app",
    event: "pet.spoke",
    message: "白泽开口（状态提醒，纯气泡）",
    detail: { chars: text.length },
  });
  return true;
}

async function deliver(args: { text: string }): Promise<void> {
  let audioB64: string | null = null;
  try {
    const raced = await Promise.race([
      synthesizeCallSpeech(args.text, { language: "zh" }),
      new Promise<null>((resolve) => setTimeout(() => resolve(null), PET_TTS.synthesizeTimeoutMs)),
    ]);
    if (raced) audioB64 = raced.buffer.toString("base64");
  } catch {
    // 合成失败 → 哑巴开口降级（气泡照出）。
  }
  const payload: PetSpeech = { text: args.text, audioB64 };
  // 宠物在家说给岛、离家说给宠物窗；目标窗不存在时发送端各自静默忽略。
  try {
    if (isPetAway()) pushPetSpeech(payload);
    else islandSpeaker?.(payload);
  } catch {
    // 推送失败不影响主流程。
  }
  logEvent({
    level: "info",
    source: "app",
    event: "pet.spoke",
    message: "白泽开口（回合完成）",
    detail: { audio: audioB64 != null, chars: args.text.length },
  });
}
