import { useCallback, useEffect, useRef, useState } from "react";
import { Electroview } from "electrobun/view";
import type { AppRPC } from "../../bun/rpc";
import {
  applyThemeAttrs,
  safeThemeMode,
  safeThemePack,
  safeThemeSurface,
  safeThemeStyle,
} from "../../shared/theme";
import {
  PET_DRAG_TIMEOUT_MS,
  PET_LONG_PRESS_MS,
  PET_NIGHT,
  PET_WANDER,
  isPetQuietHour,
  makePetState,
  nightWeights,
  pickWalkTarget,
  pickWanderBehavior,
  wanderDurationMs,
  type PetBehavior,
  type PetKind,
  type PetUiState,
} from "../../shared/pet";

/**
 * 独立宠物窗（岛宠一体 B6；B9 动作扩充，docs/dynamic-island-pet-design.md §1.5）。
 *
 * 职责只有两件：把主进程推来的形态/情绪画出来 + 把鼠标意图回报给主进程
 * （长按起拖 → petDragStart，松手 → petDragEnd，原地点一下 → 戳一戳气泡）。
 * 窗口几何全部在主进程（固定窗口模型 + 拖拽循环），这里不碰任何尺寸。
 *
 * B9 闲逛行为集（Shimeji 铁律「行为即生命」）：mood === "wander" 时渲染层
 * 自己跑一个行为循环（发呆/散步/张望/追蝴蝶/伸懒腰/甩尾巴加权轮换），
 * 调度纯逻辑在 shared/pet.ts。B29 起五个高表现力行为（散步/追蝴蝶扑击/
 * 蹦跳/伸懒腰/甩尾巴）改播 assets/frames/ 的逐帧精灵条（B28 的
 * transform 动画只兜底其余行为）；散步摆幅 ≤ PET_WANDER.walkSwing，
 * 白泽身体始终在精灵盒（命中区）内——「看得到就点得到」（phase0 §6.5）。
 *
 * 「闲逛不承担通知职责」：这里没有任何业务状态，气泡只有戳一戳的互动文案
 * （预置 fallback，不走模型）——任务完成/失败/授权照常在岛上报。
 */

const rpc = Electroview.defineRPC<AppRPC>({
  maxRequestTime: 30_000,
  handlers: {
    requests: {},
    messages: {
      petState: (state) => {
        for (const fn of stateListeners) fn(state);
      },
      // B8：白泽开口（回合完成）。宠物离家时语音从本窗播出。
      petSpeak: (speech) => {
        for (const fn of speechListeners) fn(speech);
      },
      // 主题换肤：直接改 <html> 的 data-* 属性，pet.css 的语义变量随之重算。
      themeChanged: (theme) => {
        applyThemeAttrs({
          mode: safeThemeMode(theme.mode),
          pack: safeThemePack(theme.pack),
          surface: safeThemeSurface(theme.surface),
          style: safeThemeStyle(theme.style),
        });
      },
    },
  },
});

const stateListeners = new Set<(state: PetUiState) => void>();
const speechListeners = new Set<(speech: { text: string; audioB64: string | null }) => void>();
const electrobun = new Electroview({ rpc });

if (!electrobun.rpc) {
  throw new Error("pet: Electroview RPC unavailable");
}

/**
 * 戳一戳的预置文案（设计稿 §1.5 Goose 铁律：有性格缺陷 > 完美可爱——
 * 语气里留一点傲娇）。预置不走模型 → 失败/被滤没有概念，本来就无过滤链。
 */
const POKE_LINES = [
  "别戳啦，我在散步～",
  "哼，再戳我就跑回岛上干活了。",
  "岛上见，我有活儿就回去。",
  "鲲鹏展翅，扶摇九万里。",
  "没看见我在看海吗？……好吧，看见了。",
  "主人忙你的，我自己玩。",
  "（用尾巴拍了拍你的手）",
  "戳够了没？知识库还没整理完呢。",
];

/** 连戳彩蛋（B9.6）：6 秒内戳满 3 次换傲娇升级文案。 */
const POKE_STREAK_LINES = ["再戳我就飞走啦！", "哼，不理你了！（背过身去）", "尾巴要被你戳秃了！"];

const NAP_AFTER_MS = 45_000;
/** 戳一戳的甩尾巴反应持续时长（傲娇但记吃不记打）。 */
const POKE_KICK_MS = 1600;

/** B9 行为 → 精灵类名（查表，勿用嵌套三元——行为池会继续扩）。 */
const BEHAVIOR_CLASS: Record<PetBehavior, string> = {
  idle: "",
  walk: " walking",
  look: " looking",
  chase: " pouncing",
  stretch: " stretching",
  tail: " tailing",
  hop: " hopping",
  roll: " rolling",
  yawn: " yawning",
  sniff: " sniffing",
  dig: " digging",
  turn: " turning",
  sneeze: " sneezing",
};

/* B28 形象升级：四只神兽改用概念图抠图精灵（厚涂质感，assets/sprite-*.png）。
   脸部/花纹已烘焙进图里，表情（开心/惊讶）改由整体动作动画表达；
   甩尾巴/眨眼/抖角等局部动画随平涂 SVG 一起退役。 */
import spriteBaize from "./assets/sprite-baize.png";
import spriteJingwei from "./assets/sprite-jingwei.png";
import spriteKunpeng from "./assets/sprite-kunpeng.png";
import spriteZhulong from "./assets/sprite-zhulong.png";

const SPRITE_SRC: Record<PetKind, string> = {
  baize: spriteBaize,
  jingwei: spriteJingwei,
  kunpeng: spriteKunpeng,
  zhulong: spriteZhulong,
};

/* B29 逐帧动画：assets/frames/ 的横排精灵条（scripts/pet-frames-build.ts
   从 AI 生成的洋红底条图切帧对齐产出，manifest.ts 宣告每条实际帧数）。
   五个表现力最强的行为（散步/扑击/蹦跳/伸懒腰/甩尾巴）+ 戳一戳甩尾巴 +
   回合庆祝改播逐帧动画；其余行为沿用 B28 的 transform 动画（同一张静态图）。 */
import framesBaize from "./assets/frames/baize-walk.png";
import framesBaizePounce from "./assets/frames/baize-pounce.png";
import framesBaizeHop from "./assets/frames/baize-hop.png";
import framesBaizeStretch from "./assets/frames/baize-stretch.png";
import framesBaizeTail from "./assets/frames/baize-tail.png";
import framesJingwei from "./assets/frames/jingwei-walk.png";
import framesJingweiPounce from "./assets/frames/jingwei-pounce.png";
import framesJingweiHop from "./assets/frames/jingwei-hop.png";
import framesJingweiStretch from "./assets/frames/jingwei-stretch.png";
import framesJingweiTail from "./assets/frames/jingwei-tail.png";
import framesKunpeng from "./assets/frames/kunpeng-walk.png";
import framesKunpengPounce from "./assets/frames/kunpeng-pounce.png";
import framesKunpengHop from "./assets/frames/kunpeng-hop.png";
import framesKunpengStretch from "./assets/frames/kunpeng-stretch.png";
import framesKunpengTail from "./assets/frames/kunpeng-tail.png";
import framesZhulong from "./assets/frames/zhulong-walk.png";
import framesZhulongPounce from "./assets/frames/zhulong-pounce.png";
import framesZhulongHop from "./assets/frames/zhulong-hop.png";
import framesZhulongStretch from "./assets/frames/zhulong-stretch.png";
import framesZhulongTail from "./assets/frames/zhulong-tail.png";
import { PET_FRAME_STRIPS } from "./assets/frames/manifest";

/** 有逐帧条的动作（strip 命名与 manifest 键一致）。 */
type FrameAction = "walk" | "pounce" | "hop" | "stretch" | "tail";

const FRAME_SRC: Record<PetKind, Record<FrameAction, string>> = {
  baize: {
    walk: framesBaize,
    pounce: framesBaizePounce,
    hop: framesBaizeHop,
    stretch: framesBaizeStretch,
    tail: framesBaizeTail,
  },
  jingwei: {
    walk: framesJingwei,
    pounce: framesJingweiPounce,
    hop: framesJingweiHop,
    stretch: framesJingweiStretch,
    tail: framesJingweiTail,
  },
  kunpeng: {
    walk: framesKunpeng,
    pounce: framesKunpengPounce,
    hop: framesKunpengHop,
    stretch: framesKunpengStretch,
    tail: framesKunpengTail,
  },
  zhulong: {
    walk: framesZhulong,
    pounce: framesZhulongPounce,
    hop: framesZhulongHop,
    stretch: framesZhulongStretch,
    tail: framesZhulongTail,
  },
};

/** 行为 → 逐帧动作（行为名 ≠ 条名：chase 播的是 pounce 扑击条）。 */
const FRAME_ACTION_BY_BEHAVIOR: Partial<Record<PetBehavior, FrameAction>> = {
  walk: "walk",
  chase: "pounce",
  hop: "hop",
  stretch: "stretch",
  tail: "tail",
};

/** 每个逐帧动作的播放帧率（fps）——循环节奏对齐原 CSS 动画的节拍
 * （扑击 7 帧/5fps ≈ 1.4s 一轮，对齐原 pet-pounce 3×1.4s 的呼吸感）。 */
const FRAME_FPS: Record<FrameAction, number> = {
  walk: 9,
  pounce: 5,
  hop: 10,
  stretch: 6,
  tail: 12,
};

/** 逐帧格显示宽（= 精灵盒宽，帧图按 96px/格横移取景）。 */
const FRAME_CELL_PX = 96;

/** 正在播逐帧动画的盒子（.pet-sprite 上挂 frames-on 抑制盒级 transform 动画）。 */
function PetFrames({ kind, action }: { kind: PetKind; action: FrameAction }) {
  const src = FRAME_SRC[kind][action]!;
  const count = PET_FRAME_STRIPS[`${kind}-${action}`] ?? 1;
  const [frame, setFrame] = useState(0);
  useEffect(() => {
    setFrame(0);
    const timer = setInterval(
      () => setFrame((v) => (v + 1) % count),
      Math.round(1000 / FRAME_FPS[action]!),
    );
    return () => clearInterval(timer);
  }, [kind, action, count]);
  return (
    <div
      className="pet-frames"
      style={{
        backgroundImage: `url(${src})`,
        backgroundSize: `${count * 100}% 100%`,
        backgroundPositionX: `${-frame * FRAME_CELL_PX}px`,
      }}
    />
  );
}

export function PetApp() {
  /**
   * B27 fail-closed：渲染层**不带任何默认宠物**。主进程推来的 petState / 首帧
   * petStateSync 重放之前只渲染空 stage。旧实现写死
   * { form:"peng", mood:"drag", kind:"baize" }，而建窗瞬间的推送常常丢，
   * 整段拖拽就一直顶着这只白泽鹏（实机：选了鲲鹏却拖出白泽）。
   */
  const [state, setState] = useState<PetUiState>(makePetState("wander", "baize"));
  const [hydrated, setHydrated] = useState(false);
  const [bubble, setBubble] = useState<string | null>(null);
  const bubbleTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const napTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const wanderSince = useRef<number>(Date.now());
  /** 事件回调里读当前状态的 ref（不在 setState updater 里做副作用）。 */
  const moodRef = useRef<PetUiState>(state);

  // B9 闲逛行为循环的渲染层出口。
  const [behavior, setBehavior] = useState<PetBehavior>("idle");
  const [behaviorMs, setBehaviorMs] = useState<number>(PET_WANDER.minMs);
  const [walkX, setWalkX] = useState(0);
  const walkXRef = useRef(0);
  const [facing, setFacing] = useState<1 | -1>(1);
  const [butterflyDir, setButterflyDir] = useState<1 | -1>(1);
  const [poking, setPoking] = useState(false);
  const pokeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // B9.6 表情状态机（平静/惊讶/开心/睡）：全部来自真实交互，超时自动回落。
  const [happy, setHappy] = useState(false);
  const happyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [startled, setStartled] = useState(false);
  const startledTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** 戳一戳时间戳队列：6s 窗口内计数，喂连戳彩蛋。 */
  const pokeTimes = useRef<number[]>([]);
  /** B9.5 落地回弹：mood 离开 drag 的瞬间播一次 squash&stretch。 */
  const [landing, setLanding] = useState(false);
  const prevMood = useRef<PetUiState["mood"]>(state.mood);
  // B12 夜间作息：深夜（22–08，同 TTS 静音窗口）闲逛进低功耗。30s tick 跟踪。
  const [night, setNight] = useState(() => isPetQuietHour(new Date().getHours()));
  useEffect(() => {
    const tick = () => setNight(isPetQuietHour(new Date().getHours()));
    const timer = setInterval(tick, 30_000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    moodRef.current = state;
  }, [state]);

  // B29 预热全部精灵条：行为首次触发时帧图已在缓存里（不闪空格）。
  useEffect(() => {
    for (const k of Object.keys(FRAME_SRC) as PetKind[]) {
      for (const a of Object.keys(FRAME_SRC[k]!) as FrameAction[]) {
        const img = new Image();
        img.src = FRAME_SRC[k]![a]!;
      }
    }
  }, []);

  /** B9.6 开心月牙眼：追蝴蝶收场 / 戳一戳，1.6s 后回落平静。 */
  const startHappy = useCallback((ms = 1600) => {
    setHappy(true);
    setStartled(false);
    if (happyTimer.current) clearTimeout(happyTimer.current);
    happyTimer.current = setTimeout(() => setHappy(false), ms);
  }, []);

  /** B9.6 惊讶脸：打盹被戳醒，1.2s 后回落。 */
  const startStartled = useCallback((ms = 1200) => {
    setStartled(true);
    setHappy(false);
    if (startledTimer.current) clearTimeout(startledTimer.current);
    startledTimer.current = setTimeout(() => setStartled(false), ms);
  }, []);

  useEffect(() => {
    const fn = (next: PetUiState) => {
      setState(next);
      setHydrated(true);
      if (next.mood === "wander") wanderSince.current = Date.now();
    };
    stateListeners.add(fn);
    return () => {
      stateListeners.delete(fn);
    };
  }, []);

  // 冷启动拉一次权威主题（HTML 缓存可能为空/过期），之后由 themeChanged 广播同步。
  useEffect(() => {
    void electrobun
      .rpc!.request.getTheme(undefined)
      .then((theme) => {
        applyThemeAttrs({
          mode: safeThemeMode(theme.mode),
          pack: safeThemePack(theme.pack),
          surface: safeThemeSurface(theme.surface),
          style: safeThemeStyle(theme.style),
        });
      })
      .catch(() => {
        // 主进程暂不可用时保留 HTML 内联脚本已应用的主题。
      });
  }, []);

  /**
   * B27 首帧状态重放：建窗瞬间的 petState 推送可能比 webview 挂载还早，
   * 丢了就永远没人补。这里主动拉一次权威状态；RPC 暂时不可用每 200ms
   * 重试，拿到之前绝不画宠物（门禁见下方 return）。
   */
  useEffect(() => {
    let alive = true;
    let done = false;
    const pull = () => {
      void electrobun
        .rpc!.request.petStateSync()
        .then((next) => {
          if (!alive || done) return;
          done = true;
          setState(next);
          setHydrated(true);
        })
        .catch(() => {});
    };
    pull();
    const retry = setInterval(() => {
      if (done) {
        clearInterval(retry);
        return;
      }
      pull();
    }, 200);
    return () => {
      alive = false;
      clearInterval(retry);
    };
  }, []);

  /**
   * B9 行为循环：mood === "wander" 时按权重轮换行为，每个行为播完换下一个。
   * 调度纯逻辑在 shared/pet.ts（不重复、时长随机、散步折返）；打盹/拖拽
   * 时循环暂停（behavior 归位 idle），醒来从头轮换。
   */
  useEffect(() => {
    if (state.mood !== "wander") {
      setBehavior("idle");
      return;
    }
    if (behavior === "walk") {
      const target = pickWalkTarget(walkXRef.current);
      setFacing(target > walkXRef.current ? 1 : -1);
      walkXRef.current = target;
      setWalkX(target);
    } else if (behavior === "chase") {
      setButterflyDir(Math.random() < 0.5 ? 1 : -1);
    } else if (behavior === "turn") {
      // B9.8 原地转身：scaleX 翻转走 .pet-walk 的 transition（慢转过去，很自然）。
      setFacing((f) => (f === 1 ? -1 : 1));
    }
    const ms = Math.round(wanderDurationMs(behavior) * (night ? PET_NIGHT.paceScale : 1));
    setBehaviorMs(ms);
    const timer = setTimeout(() => {
      if (moodRef.current.mood !== "wander") return;
      // 追蝴蝶收场 → 开心一下（扑到了，或者扑空也挺开心）。
      if (behavior === "chase") startHappy();
      // B9.9 行为链：闻着闻着打喷嚏（有概率）——动作有因果，不是死循环播放。
      if (behavior === "sniff" && Math.random() < PET_WANDER.sneezeAfterSniff) {
        setBehavior("sneeze");
        return;
      }
      // B12 夜间作息：深夜跑动类降权、静态类升权（夜里不撒欢）。
      setBehavior((b) =>
        pickWanderBehavior(
          b,
          Math.random(),
          night ? nightWeights(PET_WANDER.weights) : PET_WANDER.weights,
        ),
      );
    }, ms);
    return () => clearTimeout(timer);
  }, [state.mood, behavior, startHappy, night]);

  useEffect(() => {
    const wasDrag = prevMood.current === "drag";
    const wasNap = prevMood.current === "nap";
    prevMood.current = state.mood;
    // B25 拖拽清散步残留：被抓起前若正在散步/朝左，.pet-walk 的
    // translateX/scaleX 会原样挂着——3D 模型被推出取景框（实机只露头）。
    // 进拖拽立即归位；transition 由下方 walk 层在 dragMood 时关掉。
    if (state.mood === "drag") {
      setWalkX(0);
      setFacing(1);
    }
    // B9.9 行为链：打盹被戳醒 → 先打个哈欠缓过来，再进闲逛循环。
    if (wasNap && state.mood === "wander") setBehavior("yawn");
    if (!wasDrag || state.mood === "drag") return;
    // 拖拽结束（落地/回家）→ 落地回弹一次；再按下会重置。
    setLanding(true);
    const timer = setTimeout(() => setLanding(false), 750);
    return () => clearTimeout(timer);
  }, [state.mood]);

  /** 闲逛 45s → 打盹（纯渲染层作息，不编造任何业务状态；有动作就醒）。
   * B12 夜间作息：深夜 18s 就困了（同 TTS 静音窗口）。 */
  useEffect(() => {
    if (napTimer.current) clearTimeout(napTimer.current);
    if (state.mood !== "wander") return;
    napTimer.current = setTimeout(
      () => {
        setState((s) => (s.mood === "wander" ? { ...s, mood: "nap" } : s));
      },
      night ? PET_NIGHT.napAfterMs : NAP_AFTER_MS,
    );
    return () => {
      if (napTimer.current) clearTimeout(napTimer.current);
    };
  }, [state.mood, night]);

  const showBubble = useCallback((text: string) => {
    setBubble(text);
    // 气泡画在精灵上方的预留带里，而预留带默认不在命中区（无气泡时不劫持
    // 桌面右键）。气泡显示必须让主进程临时扩回 T 形 region——region 同时
    // 管视觉裁剪与命中，不扩带气泡会被裁掉。
    void electrobun.rpc!.request.petPokeBubble().catch(() => {});
    if (bubbleTimer.current) clearTimeout(bubbleTimer.current);
    bubbleTimer.current = setTimeout(() => setBubble(null), 2800);
  }, []);

  /** B9 戳一戳的身体反应：傲娇甩尾巴（Goose 教训：性格是记忆点）。 */
  const pokeKick = useCallback(() => {
    setPoking(true);
    if (pokeTimer.current) clearTimeout(pokeTimer.current);
    pokeTimer.current = setTimeout(() => setPoking(false), POKE_KICK_MS);
  }, []);

  /** B8：开口 = 气泡 + 可选音频。音频播不响不影响气泡；不打断拖拽。 */
  useEffect(() => {
    const audioEl = new Audio();
    const fn = (speech: { text: string; audioB64: string | null }) => {
      showBubble(speech.text);
      if (moodRef.current.mood === "drag") return;
      if (speech.audioB64) {
        try {
          audioEl.src = `data:audio/mpeg;base64,${speech.audioB64}`;
          void audioEl.play().catch(() => {});
        } catch {
          // 播放失败 = 哑巴降级，气泡照出。
        }
      }
    };
    speechListeners.add(fn);
    return () => {
      speechListeners.delete(fn);
      audioEl.pause();
    };
  }, [showBubble]);

  /**
   * B21 长按起拖（「左键长按拖拽，松手放下」）：按下后按住 PET_LONG_PRESS_MS
   * 才起拖（主进程拖拽循环接管，窗口跟随光标）；中途滑出 ≥ 8px 取消起拖
   * （那是路过的手，不是要拎起它）；松手 → petDragEnd 落地；没拖成的原地
   * 快速点按仍是戳一戳。之前「移动 4px 即拖」的问题是轻轻划过就把宠物拽走了。
   */
  const press = useRef<{ x: number; y: number } | null>(null);
  const dragging = useRef(false);
  /** 按下到松手之间是否发生过明显滑动（取消长按与戳一戳判定）。 */
  const slipped = useRef(false);
  const pressTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const cancelPressTimer = useCallback(() => {
    if (pressTimer.current) {
      clearTimeout(pressTimer.current);
      pressTimer.current = null;
    }
  }, []);

  const onMouseDown = useCallback(
    (e: React.MouseEvent) => {
      press.current = { x: e.clientX, y: e.clientY };
      dragging.current = false;
      slipped.current = false;
      cancelPressTimer();
      // 长按计时：到点即起拖（offset 为按下点，主进程钉住抓取点）。
      pressTimer.current = setTimeout(() => {
        pressTimer.current = null;
        const p = press.current;
        if (!p) return;
        dragging.current = true;
        void electrobun.rpc!.request.petDragStart({ offsetX: p.x, offsetY: p.y }).catch(() => {});
      }, PET_LONG_PRESS_MS);
      // 任何触碰都打断打盹。
      setState((s) => (s.mood === "nap" ? { ...s, mood: "wander" } : s));
      wanderSince.current = Date.now();
    },
    [cancelPressTimer],
  );

  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      const p = press.current;
      if (!p || dragging.current || slipped.current) return;
      if (Math.hypot(e.clientX - p.x, e.clientY - p.y) < 8) return;
      // 明显滑动 = 路过：取消长按（也不算戳一戳）。
      slipped.current = true;
      cancelPressTimer();
    };
    const onUp = () => {
      cancelPressTimer();
      const wasDrag = dragging.current;
      const clicked = press.current != null && !slipped.current;
      press.current = null;
      dragging.current = false;
      slipped.current = false;
      if (wasDrag) {
        // 松手 = 放下：主进程决定落地闲逛还是拖回岛上销毁。
        void electrobun.rpc!.request.petDragEnd().catch(() => {});
        return;
      }
      if (!clicked) return;
      // 原地点一下 = 戳一戳：甩尾巴 + 表情（睡中被戳醒→惊讶；醒着→开心）+
      // 文案（6s 内连戳满 3 次换傲娇升级文案；拖拽态不戳，鹏在飞呢）。
      const mood = moodRef.current.mood;
      if (mood === "wander" || mood === "nap") {
        pokeKick();
        if (mood === "nap") startStartled();
        else startHappy();
        const now = Date.now();
        pokeTimes.current = [...pokeTimes.current.filter((t) => now - t < 6000), now];
        const pool = pokeTimes.current.length >= 3 ? POKE_STREAK_LINES : POKE_LINES;
        showBubble(pool[Math.floor(Math.random() * pool.length)]!);
      }
    };
    // 光标滑出宠物窗（还没起拖）→ 计时作废，防止「按住了手却走了」的孤儿拖拽。
    const onLeave = () => {
      if (dragging.current) return;
      cancelPressTimer();
      press.current = null;
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    window.addEventListener("mouseleave", onLeave);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      window.removeEventListener("mouseleave", onLeave);
    };
  }, [showBubble, pokeKick, startHappy, startStartled, cancelPressTimer]);

  // 拖拽态兜底：主进程有 20s 安全超时，渲染层同步一个乐观恢复，防窗口级事件丢失。
  useEffect(() => {
    if (state.mood !== "drag") return;
    const timer = setTimeout(() => {
      // B20：保留 kind——落地的是「当前选中的那只」，不是固定白泽。
      setState((s) => (s.mood === "drag" ? { ...s, mood: "wander" } : s));
    }, PET_DRAG_TIMEOUT_MS + 1000);
    return () => clearTimeout(timer);
  }, [state.mood]);

  useEffect(() => {
    return () => {
      if (pokeTimer.current) clearTimeout(pokeTimer.current);
      if (happyTimer.current) clearTimeout(happyTimer.current);
      if (startledTimer.current) clearTimeout(startledTimer.current);
      if (pressTimer.current) clearTimeout(pressTimer.current);
    };
  }, []);

  // B20：跟身宠种类随 ISLAND_PET_KIND（主进程每次推状态都带，实时跟随设置）。
  const kind: PetKind = state.kind ?? "baize";
  // B27「被拎起」：只改姿态，不换身体、不化鹏——同一只浮空（flying）。
  const flying = state.mood === "drag";
  const sleeping = state.mood === "nap";
  const dragMood = state.mood === "drag";
  // B9.8 回合完成庆祝：白泽在桌面蹦一下（主进程 petCheer 推来，PET_CHEER_MS 后回落）。
  const cheering = state.mood === "cheer";
  // B29 逐帧动画接管谁：拖拽不播（浮空姿态），打盹不播（呼吸静态图）；
  // 戳一戳 → 甩尾巴条，回合庆祝 → 蹦跳条，其余按行为查表。查不到（idle/
  // look/roll/yawn/sniff/dig/turn/sneeze）回退静态图 + B28 transform 动画。
  const frameAction: FrameAction | null =
    flying || sleeping
      ? null
      : poking
        ? "tail"
        : cheering
          ? "hop"
          : (FRAME_ACTION_BY_BEHAVIOR[behavior] ?? null);
  // B9 行为 → 精灵类名（打盹/飞行时不叠加闲逛动作；被逐帧接管的行为不再
  // 挂 transform 动作类，避免两层动画叠加——盒子级动画由 frames-on 压掉）。
  const behaviorClass =
    !flying && !sleeping && !(frameAction && !poking && !cheering) ? BEHAVIOR_CLASS[behavior] : "";

  /**
   * B27 就绪上报：预热窗的价值就在「webview + 精灵已就绪」。平涂 SVG 无异步
   * 资产，hydrated（拿到权威状态）即视为就绪；切种类重报一次让主进程对账。
   */
  const onReadyReport = useCallback(() => {
    void electrobun.rpc!.request.petReady({ kind }).catch(() => {});
  }, [kind]);
  useEffect(() => {
    if (!hydrated) return;
    onReadyReport();
  }, [hydrated, onReadyReport]);

  // B27 门禁：拿不到主进程的权威状态，一个像素都不画（宁可空窗，也不画错的那只）。
  // 位置在所有 hooks 之后，保证每次渲染的 hook 数量恒定。
  if (!hydrated) return <div className="pet-stage" aria-hidden />;

  return (
    <div className="pet-stage">
      {/* 气泡：固定窗口模型的预留区里显隐，不改窗口尺寸（Loomy 教训）。 */}
      {bubble && <div className="pet-bubble">{bubble}</div>}
      {/* 追蝴蝶：蝴蝶不可点（pointer-events none），随便飞满窗不碰命中区。 */}
      {!flying && !sleeping && behavior === "chase" && (
        <svg
          className="pet-butterfly"
          viewBox="0 0 14 10"
          style={
            {
              animationDuration: `${PET_WANDER.chaseMs}ms`,
              "--bf-dir": butterflyDir,
            } as React.CSSProperties
          }
        >
          <ellipse className="bf-wing wl" cx={4.2} cy={4.4} rx={3} ry={2} />
          <ellipse className="bf-wing wr" cx={9.8} cy={4.4} rx={3} ry={2} />
          <ellipse cx={7} cy={5.4} rx={1} ry={2.4} fill="var(--warn)" />
        </svg>
      )}
      {/* 散步载体：位移/翻转在这层，transform-origin 锚在落点底部中心。
          窗口尺寸恒定（固定窗口模型），散步只是渲染层平移。 */}
      <div
        className="pet-walk"
        style={{
          transform: `translateX(${walkX}px) scaleX(${facing})`,
          // B25 拖拽归位不走过渡（瞬间回中，否则拖着尾巴滑回来）。
          transition: dragMood
            ? "none"
            : `transform ${behaviorMs}ms cubic-bezier(0.42, 0.05, 0.58, 0.95)`,
        }}
      >
        <div
          className={`pet-sprite${flying ? " flying" : ""}${sleeping ? " sleeping" : ""}${dragMood ? " dragging" : ""}${landing ? " landed" : ""}${cheering ? " cheering" : ""}${behaviorClass}${poking ? " poked" : ""}${happy ? " happy" : ""}${startled ? " startled" : ""}${frameAction ? " frames-on" : ""}${frameAction ? ` frame-${frameAction}` : ""}`}
          onMouseDown={onMouseDown}
        >
          {/* 贴地影：DOM 层（呼吸/步伐同步缩放、飞行淡出的规则原样生效）。 */}
          <div className="pet-shadow" />
          {/* B28/B29：行为被逐帧条接管时播 PetFrames（横排精灵条取景），
              其余时刻显示 B28 概念图静态精灵 + transform 动画。 */}
          {frameAction ? (
            <PetFrames kind={kind} action={frameAction} />
          ) : (
            <img className="pet-sprite-img" src={SPRITE_SRC[kind]} alt="" draggable={false} />
          )}
          {/* 飞行尾迹（白泽以外的种类，沿用 pet-trail 动画）。 */}
          {flying && kind !== "baize" && (
            <div className="peng-trail" aria-hidden>
              <i className="peng-trail-p p1" />
              <i className="peng-trail-p p2" />
              <i className="peng-trail-p p3" />
            </div>
          )}
          {/* 打盹 zZ：烘焙脸画不了闭眼，气泡字母照旧（睡意的主要信号）。 */}
          {sleeping && (
            <div className="pet-zz" aria-hidden>
              <span className="zz1">z</span>
              <span className="zz2">Z</span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
