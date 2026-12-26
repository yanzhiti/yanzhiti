import { useEffect, useMemo, useRef, useState, useCallback } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangleIcon,
  AudioLinesIcon,
  BotIcon,
  CheckIcon,
  ChevronDownIcon,
  CopyIcon,
  LanguagesIcon,
  LibraryIcon,
  Loader2Icon,
  MicIcon,
  PhoneIcon,
  PhoneOffIcon,
  PlusIcon,
  SparklesIcon,
  Trash2Icon,
  UploadIcon,
  UserIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { AppAsideResizer } from "@components/sidebar-resizer";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import { Badge } from "@ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import { useSmartFollow } from "@hooks/use-smart-follow";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import { useSimulStore, type Participant } from "@stores/simul-interpret";

import { useRouter } from "@stores/router";
import { useAppStore } from "@stores/app";
import { encodePcm16Base64 } from "../lib/wav";
import { TRANSLATION_LANGUAGES, TRANSLATION_SOURCE_AUTO } from "../../shared/translate";
// ASR 就地安装引导：与语音通话页同款卡（引擎 + 模型两步，一键装好）。
import { AsrSetupGuide } from "./voice-call-screen";

/** ASR 模型选择器：列出已安装的 whisper 模型，让用户随时切换。 */
function AsrModelSelect({ disabled }: { disabled?: boolean }) {
  const queryClient = useQueryClient();
  const { data: modelsData } = useQuery({
    queryKey: ["asr-models"],
    queryFn: () => rpcClient.listAsrModels(),
  });
  const { data: asrStatus } = useQuery({
    queryKey: ["asr-status"],
    queryFn: () => rpcClient.getAsrStatus(),
    refetchInterval: 5000,
  });
  const installedModels = useMemo(
    () => (modelsData?.models ?? []).filter((m) => m.installedPath),
    [modelsData],
  );
  const currentModel = asrStatus?.activeModel ?? "";
  const [changing, setChanging] = useState(false);
  const handleChange = async (fileName: string) => {
    if (fileName === currentModel) return;
    setChanging(true);
    try {
      await rpcClient.updateSettings({ settings: { ASR_MODEL: fileName } });
      await queryClient.invalidateQueries({ queryKey: ["asr-status"] });
    } finally {
      setChanging(false);
    }
  };
  if (installedModels.length === 0) return null;
  return (
    <div className="flex flex-col gap-1.5">
      <Label className="text-xs">ASR 模型</Label>
      <Select
        value={currentModel || installedModels[0]!.fileName}
        onValueChange={handleChange}
        disabled={disabled || changing}
      >
        <SelectTrigger size="sm" className="h-8 text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {installedModels.map((m) => (
            <SelectItem key={m.id} value={m.fileName} className="text-xs">
              {m.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <span className="text-[10px] text-muted-foreground">切换后下一句话生效，无需重启</span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 音频播放（复用 voice-call 的 Web Audio 方案）
// ---------------------------------------------------------------------------

function useAudioPlayer() {
  const audioCtxRef = useRef<AudioContext | null>(null);
  const activeSourceRef = useRef<AudioBufferSourceNode | null>(null);
  const playingRef = useRef(false);

  const getCtx = (): AudioContext => {
    if (!audioCtxRef.current) audioCtxRef.current = new AudioContext();
    return audioCtxRef.current;
  };

  const stopCurrent = useCallback(() => {
    const src = activeSourceRef.current;
    if (src) {
      activeSourceRef.current = null;
      try {
        src.stop();
      } catch {
        /* ignore */
      }
      try {
        src.disconnect();
      } catch {
        /* ignore */
      }
    }
    playingRef.current = false;
  }, []);

  const playNext = useCallback(async () => {
    if (playingRef.current) return;
    const store = useSimulStore.getState();
    const queue = store.audioQueue;
    if (queue.length === 0) {
      playingRef.current = false;
      return;
    }
    const entry = queue[0]!;
    playingRef.current = true;
    useSimulStore.setState({ audioQueue: queue.slice(1) });
    try {
      const ctx = getCtx();
      if (ctx.state === "suspended") await ctx.resume();
      const binary = atob(entry.base64);
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
      const audioBuffer = await ctx.decodeAudioData(bytes.buffer.slice(0) as ArrayBuffer);
      const source = ctx.createBufferSource();
      source.buffer = audioBuffer;
      source.connect(ctx.destination);
      activeSourceRef.current = source;
      source.onended = () => {
        if (activeSourceRef.current === source) activeSourceRef.current = null;
        playingRef.current = false;
        // 经 ref 调用自身，避免 useCallback 初始化期自引用（lint immutability 规则）。
        void playNextRef.current();
      };
      source.start();
    } catch {
      playingRef.current = false;
      void playNextRef.current();
    }
  }, []);

  // 持有最新 playNext，供回调内延迟自调用，规避初始化期引用。
  const playNextRef = useRef(playNext);
  useEffect(() => {
    playNextRef.current = playNext;
  }, [playNext]);

  useEffect(() => {
    const unsub = useSimulStore.subscribe((state) => {
      if (state.audioQueue.length > 0 && !playingRef.current) {
        void playNext();
      } else if (state.audioQueue.length === 0 && playingRef.current) {
        stopCurrent();
      }
    });
    return () => {
      unsub();
      stopCurrent();
    };
  }, [playNext, stopCurrent]);

  const primeAudio = useCallback(() => {
    try {
      const ctx = getCtx();
      if (ctx.state === "suspended") void ctx.resume();
    } catch {
      /* ignore */
    }
  }, []);

  return { primeAudio, stopCurrent };
}

// ---------------------------------------------------------------------------
// 麦克风采集 + VAD（简化版，单参与者即本机用户）
// ---------------------------------------------------------------------------

const INPUT_RATE = 48000;
const CHUNK_SIZE = 4096;
const PUSH_INTERVAL_MS = 280;
const UTTERANCE_MIN_SAMPLES = INPUT_RATE * 0.08;
const SILENCE_END_CHUNKS = 3;
const SPEECH_START_CHUNKS = 2;

/** VAD 灵敏度 1-10 → 阈值参数（分段线性插值三个控制点）。 */
function vadThresholds(s: number): { min: number; max: number; multiplier: number } {
  if (s <= 5) {
    const t = (s - 1) / 4;
    return {
      min: 0.03 + (0.014 - 0.03) * t,
      max: 0.1 + (0.06 - 0.1) * t,
      multiplier: 5 + (3 - 5) * t,
    };
  }
  const t = (s - 5) / 5;
  return {
    min: 0.014 + (0.004 - 0.014) * t,
    max: 0.06 + (0.02 - 0.06) * t,
    multiplier: 3 + (1 - 3) * t,
  };
}

function useMicCapture(
  conversationId: number | null,
  participantId: string,
  vadSensitivity: number,
) {
  const streamRef = useRef<MediaStream | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const nodeRef = useRef<ScriptProcessorNode | null>(null);
  const samplesRef = useRef<Float32Array>(new Float32Array(0));
  const utteranceStartRef = useRef(0);
  const lastPushRef = useRef(0);
  const pushTimerRef = useRef<number | null>(null);
  const activeRef = useRef(false);
  // 用 ref 持有当前 participantId，避免切换说话人后 node.onaudioprocess 仍闭包旧值。
  const participantIdRef = useRef(participantId);
  // 用 ref 持有当前 conversationId，避免 beginCapture 闭包捕获 start() 设置前的 null 值。
  const conversationIdRef = useRef(conversationId);
  const vadRef = useRef({
    speaking: false,
    speechStreak: 0,
    silenceStreak: 0,
    noiseFloor: 0.015,
    started: false,
  });
  const vadSensitivityRef = useRef(vadSensitivity);
  useEffect(() => {
    vadSensitivityRef.current = vadSensitivity;
  }, [vadSensitivity]);
  const chunkCountRef = useRef(0);

  const sendPush = useCallback(() => {
    const cid = conversationIdRef.current;
    if (!cid) return;
    const pid = participantIdRef.current;
    const samples = samplesRef.current;
    const from = lastPushRef.current;
    if (samples.length - from < UTTERANCE_MIN_SAMPLES) return;
    const pcmBase64 = encodePcm16Base64(samples.subarray(from), INPUT_RATE);
    lastPushRef.current = samples.length;
    void rpcClient
      .simulPushAudio({
        conversationId: cid,
        participantId: pid,
        wavBase64: pcmBase64,
        format: "pcm",
      })
      .catch(() => {});
  }, []);

  const endUtterance = useCallback(() => {
    const cid = conversationIdRef.current;
    if (!cid) return;
    const pid = participantIdRef.current;
    const samples = samplesRef.current;
    const start = utteranceStartRef.current;
    utteranceStartRef.current = samples.length;
    const from = Math.max(start, lastPushRef.current);
    if (samples.length - from < UTTERANCE_MIN_SAMPLES) return;
    const finalPush = encodePcm16Base64(samples.subarray(from), INPUT_RATE);
    lastPushRef.current = samples.length;
    void (async () => {
      try {
        await rpcClient.simulPushAudio({
          conversationId: cid,
          participantId: pid,
          wavBase64: finalPush,
          format: "pcm",
        });
      } catch {
        /* ignore */
      }
      try {
        await rpcClient.simulEndUtterance({ conversationId: cid, participantId: pid });
      } catch {
        /* ignore */
      }
    })();
  }, []);

  const onAudio = useCallback(
    (e: AudioProcessingEvent) => {
      if (!activeRef.current) return;
      const data = e.inputBuffer.getChannelData(0);
      const prev = samplesRef.current;
      const merged = new Float32Array(prev.length + data.length);
      merged.set(prev, 0);
      merged.set(data, prev.length);
      samplesRef.current = merged;

      let sum = 0;
      for (let i = 0; i < data.length; i++) sum += (data[i] ?? 0) ** 2;
      const rms = Math.sqrt(sum / data.length);
      const vad = vadRef.current;
      const vt = vadThresholds(vadSensitivityRef.current);
      const threshold = Math.min(vt.max, Math.max(vt.min, vad.noiseFloor * vt.multiplier));
      chunkCountRef.current += 1;
      if (chunkCountRef.current % 5 === 0) {
        useSimulStore.getState().setVadDebug({
          rms,
          threshold,
          noiseFloor: vad.noiseFloor,
          speaking: vad.speaking,
          started: vad.started,
          chunks: chunkCountRef.current,
        });
      }

      if (!vad.started) {
        vad.noiseFloor = vad.noiseFloor * 0.92 + rms * 0.08;
        if (merged.length >= INPUT_RATE * 0.6) vad.started = true;
        return;
      }

      if (rms >= threshold) {
        vad.silenceStreak = 0;
        vad.speechStreak += 1;
        if (!vad.speaking && vad.speechStreak >= SPEECH_START_CHUNKS) {
          vad.speaking = true;
          samplesRef.current = new Float32Array(0);
          utteranceStartRef.current = 0;
          lastPushRef.current = 0;
          if (pushTimerRef.current === null) {
            pushTimerRef.current = window.setInterval(sendPush, PUSH_INTERVAL_MS);
          }
        }
      } else {
        vad.speechStreak = 0;
        if (vad.speaking) {
          vad.silenceStreak += 1;
          if (vad.silenceStreak >= SILENCE_END_CHUNKS) {
            vad.speaking = false;
            vad.silenceStreak = 0;
            if (pushTimerRef.current !== null) {
              clearInterval(pushTimerRef.current);
              pushTimerRef.current = null;
            }
            endUtterance();
          }
        } else if (merged.length > INPUT_RATE * 3) {
          samplesRef.current = new Float32Array(0);
          utteranceStartRef.current = 0;
          lastPushRef.current = 0;
        }
      }
    },
    [sendPush, endUtterance],
  );

  const beginCapture = useCallback(async () => {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      video: false,
    });
    streamRef.current = stream;
    const ctx = new AudioContext({ sampleRate: INPUT_RATE });
    const src = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(CHUNK_SIZE, 1, 1);
    samplesRef.current = new Float32Array(0);
    utteranceStartRef.current = 0;
    lastPushRef.current = 0;
    vadRef.current = {
      speaking: false,
      speechStreak: 0,
      silenceStreak: 0,
      noiseFloor: 0.015,
      started: false,
    };
    node.onaudioprocess = onAudio;
    const silent = ctx.createGain();
    silent.gain.value = 0;
    src.connect(node);
    node.connect(silent);
    silent.connect(ctx.destination);
    nodeRef.current = node;
    ctxRef.current = ctx;
    activeRef.current = true;
  }, [onAudio]);

  const stopCapture = useCallback(() => {
    activeRef.current = false;
    if (pushTimerRef.current !== null) {
      clearInterval(pushTimerRef.current);
      pushTimerRef.current = null;
    }
    try {
      nodeRef.current?.disconnect();
      ctxRef.current?.close();
    } catch {
      /* ignore */
    }
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    nodeRef.current = null;
    ctxRef.current = null;
  }, []);

  useEffect(() => {
    participantIdRef.current = participantId;
  }, [participantId]);
  useEffect(() => {
    conversationIdRef.current = conversationId;
  }, [conversationId]);

  useEffect(() => {
    return () => {
      stopCapture();
    };
  }, [stopCapture]);

  return { beginCapture, stopCapture };
}

// ---------------------------------------------------------------------------
// 组件
// ---------------------------------------------------------------------------

function PreflightRow({
  ok,
  label,
  detail,
  onClick,
}: {
  ok: boolean;
  label: string;
  detail: string;
  onClick?: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={!onClick}
      className={cn(
        "flex w-full items-start gap-2 rounded-md text-left transition-colors",
        onClick && ok ? "cursor-default" : "",
        onClick && !ok ? "hover:bg-muted" : "",
      )}
    >
      <span
        className={cn(
          "mt-1.5 size-1.5 shrink-0 rounded-full",
          ok ? "bg-success-emphasis" : "bg-amber-500",
        )}
      />
      <div className="min-w-0">
        <span className="font-medium">{label}</span>
        <span className="ml-1.5 break-words text-muted-foreground">{detail}</span>
        {!ok && onClick && (
          <span className="mt-0.5 block text-[11px] font-medium text-primary">去配置 →</span>
        )}
      </div>
    </button>
  );
}

/**
 * 知识库就地挂载卡：同传页内多选挂载，写设置 `AGENT_KB_IDS`
 * （与 Agent 输入框的知识库挂载胶囊同一存储，同传回合据此检索）。
 * 没有库时给「去知识库页新建」入口——建库是重操作，不在同传页就地做。
 */
function KbMountCard() {
  const t = useT();
  const queryClient = useQueryClient();
  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const { data: kbData, isLoading } = useQuery({
    queryKey: ["kb-list"],
    queryFn: () => rpcClient.kbList(undefined),
  });
  const kbs = kbData?.kbs ?? [];

  const mounted = useMemo(() => {
    try {
      const parsed = JSON.parse(settingsData?.settings?.AGENT_KB_IDS ?? "[]");
      if (!Array.isArray(parsed)) return [] as number[];
      return parsed.filter((n): n is number => typeof n === "number");
    } catch {
      return [] as number[];
    }
  }, [settingsData]);

  const mutation = useMutation({
    mutationFn: (ids: number[]) =>
      rpcClient.updateSettings({ settings: { AGENT_KB_IDS: JSON.stringify(ids) } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      // 挂载状态进就绪检测：改完立刻重查，让 kb 行变绿。
      queryClient.invalidateQueries({ queryKey: ["simul-preflight"] });
    },
  });

  const toggle = (id: number) => {
    const next = mounted.includes(id) ? mounted.filter((x) => x !== id) : [...mounted, id];
    mutation.mutate(next);
  };

  const goKbPage = () => {
    useAppStore.getState().setActiveApp("kb");
    useRouter.getState().setRoute({ path: "index" });
  };

  return (
    <div className="flex flex-col gap-1.5 rounded-lg border bg-card p-3 text-xs">
      <p className="font-medium">{t("simul.kbMountTitle")}</p>
      {isLoading ? (
        <p className="text-muted-foreground">{t("simul.kbLoading")}</p>
      ) : kbs.length === 0 ? (
        <>
          <p className="text-muted-foreground">{t("simul.kbEmpty")}</p>
          <Button
            size="sm"
            variant="outline"
            className="h-7 w-fit gap-1 text-xs"
            onClick={goKbPage}
          >
            <LibraryIcon className="size-3.5" />
            {t("simul.kbGoCreate")}
          </Button>
        </>
      ) : (
        <div className="flex flex-col gap-1">
          {kbs.map((kb) => {
            const checked = mounted.includes(kb.id);
            return (
              <button
                key={kb.id}
                type="button"
                disabled={mutation.isPending}
                onClick={() => toggle(kb.id)}
                className={cn(
                  "flex items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors",
                  checked ? "bg-primary/10" : "hover:bg-muted",
                )}
              >
                <LibraryIcon className="size-3.5 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate">{kb.name}</span>
                {checked && <CheckIcon className="size-3.5 shrink-0 text-primary" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** 参与者配置行。 */
function ParticipantRow({
  participant,
  onChange,
  onRemove,
}: {
  participant: Participant;
  onChange: (p: Participant) => void;
  onRemove?: () => void;
}) {
  const t = useT();
  return (
    <div className="flex items-center gap-2 rounded-lg border bg-card p-2">
      <UserIcon className="size-3.5 shrink-0 text-muted-foreground" />
      <Input
        value={participant.name}
        onChange={(e) => onChange({ ...participant, name: e.target.value })}
        className="h-7 w-20 text-xs"
        placeholder={t("simul.participantName")}
      />
      <Select
        value={participant.speakLang}
        onValueChange={(v) => onChange({ ...participant, speakLang: v })}
      >
        <SelectTrigger size="sm" className="h-7 w-24 text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {TRANSLATION_LANGUAGES.map((l) => (
            <SelectItem key={l.code} value={l.code} className="text-xs">
              {l.nativeLabel}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <span className="text-[10px] text-muted-foreground">→</span>
      <Select
        value={participant.receiveLang}
        onValueChange={(v) => onChange({ ...participant, receiveLang: v })}
      >
        <SelectTrigger size="sm" className="h-7 w-24 text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {TRANSLATION_LANGUAGES.map((l) => (
            <SelectItem key={l.code} value={l.code} className="text-xs">
              {l.nativeLabel}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {onRemove && (
        <Button size="sm" variant="ghost" className="size-7 shrink-0 p-0" onClick={onRemove}>
          <Trash2Icon className="size-3.5 text-muted-foreground" />
        </Button>
      )}
    </div>
  );
}

/** 对话条目渲染。 */
function EntryBubble({
  entry,
  participantName,
}: {
  entry: { participantId: string; kind: string; text: string; lang?: string; ts: number };
  participantName: string;
}) {
  const isUser = entry.kind === "utterance";
  const isTranslated = entry.kind === "translated";
  const isAi = entry.kind === "ai" || entry.kind === "aiTranslated";

  if (isAi) {
    return (
      <div className="flex gap-3">
        <div className="flex size-7 shrink-0 items-center justify-center rounded-full bg-muted">
          <BotIcon className="size-4 text-muted-foreground" />
        </div>
        <div className="max-w-[85%] min-w-0 flex-1">
          <div className="rounded-2xl rounded-tl-md border bg-card px-4 py-2.5">
            <p className="text-sm leading-relaxed">{entry.text}</p>
            {entry.kind === "aiTranslated" && (
              <Badge variant="secondary" className="mt-1 text-[10px]">
                {entry.lang ?? ""}
              </Badge>
            )}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex justify-end">
      <div className="max-w-[75%]">
        <div
          className={cn(
            "rounded-2xl rounded-br-md px-4 py-2.5 text-sm whitespace-pre-wrap",
            isUser ? "bg-primary text-primary-foreground" : "bg-muted",
          )}
        >
          {entry.text}
        </div>
        <div className="mt-0.5 flex items-center justify-end gap-1.5">
          <span className="text-[10px] text-muted-foreground">{participantName}</span>
          {entry.lang && (
            <Badge variant="outline" className="text-[9px]">
              {entry.lang}
            </Badge>
          )}
          {isTranslated && (
            <Badge variant="secondary" className="text-[9px]">
              译
            </Badge>
          )}
        </div>
      </div>
    </div>
  );
}

/** 可复制的错误提示：红色圆角框 + 警告图标 + 文本可选中 + 复制按钮。 */
function CopyableError({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-start gap-1.5 rounded-lg bg-destructive/10 px-3 py-2 text-xs text-destructive">
      <AlertTriangleIcon className="mt-0.5 size-3.5 shrink-0" />
      <span className="min-w-0 flex-1 break-words select-all">{text}</span>
      <button
        type="button"
        className="shrink-0 rounded p-0.5 transition-colors hover:bg-destructive/15"
        title={copied ? "已复制" : "复制错误信息"}
        onClick={() => {
          navigator.clipboard
            ?.writeText(text)
            .then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            })
            .catch(() => {});
        }}
      >
        {copied ? <CheckIcon className="size-3.5" /> : <CopyIcon className="size-3.5" />}
      </button>
    </div>
  );
}

export function SimulInterpretScreen() {
  const t = useT();
  const { primeAudio, stopCurrent: stopAudio } = useAudioPlayer();

  // 说话人模式：auto = 自由发言（单麦克风自动检测语种，适合多人围着机器说不同语言）；
  // manual = 指定说话人（每人固定语种，手动切换当前说话人，适合轮流发言）
  const [speakerMode, setSpeakerMode] = useState<"auto" | "manual">("auto");
  const [noMicMode, setNoMicMode] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  // 自由发言模式设置
  const [asrLang, setAsrLang] = useState<string>(TRANSLATION_SOURCE_AUTO);
  const [aiReplyLang, setAiReplyLang] = useState<string>("zh-CN");
  // 指定说话人模式参与者配置
  const [participants, setParticipants] = useState<Participant[]>([
    { id: "p1", name: "说话人 A", speakLang: "zh-CN", receiveLang: "zh-CN" },
    { id: "p2", name: "说话人 B", speakLang: "en", receiveLang: "zh-CN" },
  ]);
  const [activeParticipant, setActiveParticipant] = useState<string>("p1");
  // 参与者 id 递增计数器：避免删除后再添加用 length+1 产生 id 碰撞（如删 p2 后又加出 p3 覆盖现有）。
  const participantSeqRef = useRef(2);

  // Store
  const phase = useSimulStore((s) => s.phase);
  const conversationId = useSimulStore((s) => s.conversationId);
  const partials = useSimulStore((s) => s.partials);
  const translationPartials = useSimulStore((s) => s.translationPartials);
  const entries = useSimulStore((s) => s.entries);
  const citations = useSimulStore((s) => s.citations);
  const aiPartial = useSimulStore((s) => s.aiPartial);
  const error = useSimulStore((s) => s.error);
  const modelReloading = useSimulStore((s) => s.modelReloading);
  const modelReloadMessage = useSimulStore((s) => s.modelReloadMessage);
  const vadSensitivity = useSimulStore((s) => s.vadSensitivity);
  const setVadSensitivity = useSimulStore((s) => s.setVadSensitivity);
  const vadDebug = useSimulStore((s) => s.vadDebug);
  const pipelineDebug = useSimulStore((s) => s.pipelineDebug);
  const silenceHint = useSimulStore((s) => s.silenceHint);

  // 麦克风
  // 麦克风代表的参与者：自由发言模式固定为 __me
  const micParticipantId = speakerMode === "auto" ? "__me" : activeParticipant;
  const { beginCapture, stopCapture } = useMicCapture(
    conversationId,
    micParticipantId,
    vadSensitivity,
  );

  // 就绪检测
  const preflightQuery = useQuery({
    queryKey: ["simul-preflight"],
    queryFn: () => rpcClient.simulPreflight(undefined),
  });
  const preflight = preflightQuery.data;

  const goDefaults = () => {
    useRouter.getState().setRoute({ path: "settings", tab: "defaults" });
  };

  const inCall = conversationId != null && phase !== "idle" && phase !== "error";
  // 报错时右侧输出区不切回初始空状态页，保留报错前的对话内容（entries / aiPartial），
  // 仅 idle / 未开始才显示初始引导页。
  const showOutput = conversationId != null && phase !== "idle";

  const { scrollRef, isAtBottom, unreadCount, scrollToBottom, onNewContent } = useSmartFollow();
  // ⚠️ 依赖数组是"触发器"而非"引用值"（依赖即触发器模式）：useSmartFollow 的
  // onNewContent 引用稳定（内部全走 ref），entries 增量与 aiPartial 流式追加
  // 全靠下列依赖驱动本 effect —— 精简成 [onNewContent] 会让字幕自动跟随在
  // 挂载后彻底失效（lint 的 extra-dependencies 警告在此处是误报，保留不改）。
  useEffect(() => {
    onNewContent();
  }, [entries, aiPartial, onNewContent]);

  // 添加/删除参与者
  const addParticipant = () => {
    const n = participantSeqRef.current + 1;
    participantSeqRef.current = n;
    setParticipants((prev) => [
      ...prev,
      {
        id: `p${n}`,
        name: `说话人 ${String.fromCharCode(64 + n)}`,
        speakLang: "en",
        receiveLang: "en",
      },
    ]);
  };
  const updateParticipant = (id: string, p: Participant) => {
    setParticipants((prev) => prev.map((x) => (x.id === id ? p : x)));
  };
  const removeParticipant = (id: string) => {
    if (participants.length <= 1) return;
    const next = participants.filter((x) => x.id !== id);
    setParticipants((prev) => prev.filter((x) => x.id !== id));
    if (activeParticipant === id) setActiveParticipant(next[0]?.id ?? "");
  };

  // 开始 / 停止
  const start = async () => {
    const store = useSimulStore.getState();
    store.setPhase("starting");
    store.setError(null);

    // 启动前检查麦克风和音频输出设备
    let hasMic = true;
    try {
      if (!navigator.mediaDevices?.enumerateDevices) {
        hasMic = false;
      } else {
        const devices = await navigator.mediaDevices.enumerateDevices();
        hasMic = devices.some((d) => d.kind === "audioinput");
        const hasSpeaker = devices.some((d) => d.kind === "audiooutput");
        if (!hasSpeaker) {
          store.setError("未检测到音频输出设备——请连接音箱或耳机后重试");
          store.setPhase("error");
          return;
        }
      }
    } catch (e) {
      store.setError("媒体设备检测失败：" + (e instanceof Error ? e.message : String(e)));
      store.setPhase("error");
      return;
    }
    setNoMicMode(!hasMic);

    primeAudio();
    const startParticipants: Participant[] =
      speakerMode === "auto"
        ? [{ id: "__me", name: "发言人", speakLang: asrLang, receiveLang: aiReplyLang }]
        : participants;
    try {
      const res = await rpcClient.simulStart({ participants: startParticipants });
      if (!res.ok || !res.conversation) {
        store.setError(res.error ?? "无法开始同传");
        store.setPhase("error");
        return;
      }
      store.setConversationId(res.conversation.id);
      store.setParticipants(startParticipants);
      // 重置对话流
      useSimulStore.setState({
        entries: [],
        citations: [],
        partials: {},
        aiPartial: "",
      });
      // 启动音频直传 Worker（加载模型约 40-60s）
      store.setError("正在启动同传引擎，请稍候...");
      try {
        const audioRes = await rpcClient.simulAudioStart();
        if (!audioRes.ok) {
          store.setError(audioRes.error ?? "同传引擎启动失败，将使用备用模式");
        } else {
          store.setError(null);
        }
      } catch {
        store.setError("同传引擎启动失败，将使用备用模式");
      }
      // TTS 可用性提示：提前告知用户语音播报状态（仅在无错误时设置，避免覆盖引擎启动失败错误）
      const pf = preflightQuery.data;
      if (pf && pf.tts.mode === "edge" && !store.error) {
        store.setError("提示：使用 Edge 在线 TTS，如网络不通将无语音输出，文字翻译仍可用");
      }
      if (hasMic) {
        await beginCapture();
      } else {
        store.setError(t("simul.noMicHint"));
      }
      store.setPhase("listening");
    } catch (e) {
      store.setError(e instanceof Error ? e.message : String(e));
      store.setPhase("error");
      // beginCapture 失败（麦克风权限被拒/设备占用等）时后端 session 已创建，
      // 必须回滚否则后端 session 泄漏且再次开始会拿到旧 conversation 与前端脱节。
      const cid = useSimulStore.getState().conversationId;
      if (cid != null) {
        try {
          await rpcClient.simulStop({ conversationId: cid });
        } catch {
          /* ignore */
        }
        store.reset();
      }
    }
  };

  const stop = async () => {
    stopCapture();
    stopAudio();
    useSimulStore.getState().clearAudio();
    if (conversationId != null) {
      try {
        await rpcClient.simulStop({ conversationId });
      } catch {
        /* ignore */
      }
    }
    useSimulStore.getState().reset();
    setNoMicMode(false);
  };

  // 文件上传模式：读取 WAV 文件 → base64 → simulPushAudio + simulEndUtterance
  const handleFileUpload = async (file: File) => {
    const cid = useSimulStore.getState().conversationId;
    if (!cid) return;
    const pid = micParticipantId;
    try {
      const buf = await file.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let bin = "";
      const CHUNK = 0x8000;
      for (let i = 0; i < bytes.length; i += CHUNK) {
        bin += String.fromCharCode(...bytes.subarray(i, i + CHUNK));
      }
      const wavBase64 = btoa(bin);
      await rpcClient.simulPushAudio({
        conversationId: cid,
        participantId: pid,
        wavBase64,
        format: "wav",
      });
      await rpcClient.simulEndUtterance({ conversationId: cid, participantId: pid });
    } catch (e) {
      useSimulStore
        .getState()
        .setError("音频文件发送失败：" + (e instanceof Error ? e.message : String(e)));
    }
  };

  // 切走时自动停止
  useEffect(() => {
    return () => {
      const { conversationId } = useSimulStore.getState();
      if (conversationId != null) {
        stopCapture();
        void rpcClient.simulStop({ conversationId }).catch(() => {});
        useSimulStore.getState().reset();
      }
    };
  }, [stopCapture]);

  // 就绪检测缺项时「去配置」：模型 → 设置页「模型云服务」（与语音通话页同一落点）；
  // ASR → 就地展开下方安装引导卡；知识库 → 就地展开挂载卡。滚动定位 + 高亮 1.8s。
  const [guideHighlight, setGuideHighlight] = useState<"asr" | "kb" | null>(null);
  const asrGuideRef = useRef<HTMLDivElement>(null);
  const kbMountRef = useRef<HTMLDivElement>(null);
  const handleConfigure = (target: "model" | "asr" | "kb") => {
    if (target === "model") {
      useRouter.getState().setRoute({ path: "settings", tab: "network" });
      return;
    }
    const ref = target === "asr" ? asrGuideRef : kbMountRef;
    ref.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    setGuideHighlight(target);
    window.setTimeout(() => setGuideHighlight((cur) => (cur === target ? null : cur)), 1800);
  };

  const activePartial = partials[micParticipantId] ?? "";
  const activeTranslationPartial = translationPartials[micParticipantId] ?? "";
  const usingSimulMt = !!preflight?.simulMt?.available;

  // 用于 UI 显示的参与者列表（auto 模式合成单参与者，manual 模式用配置）
  const displayParticipants: Participant[] =
    speakerMode === "auto"
      ? [{ id: "__me", name: t("simul.mode.auto"), speakLang: asrLang, receiveLang: aiReplyLang }]
      : participants;

  return (
    <div className="flex h-full min-h-0">
      {/* 左侧：配置面板 */}
      <aside className="relative w-[var(--app-aside-w-user,340px)] shrink-0 overflow-y-auto border-r p-4">
        <AppAsideResizer />
        <div className="flex flex-col gap-5">
          {/* 标题 */}
          <div className="flex items-center gap-2">
            <LanguagesIcon className="size-5 text-primary" />
            <span className="text-lg font-medium">{t("simul.title")}</span>
          </div>
          <p className="text-[11px] leading-relaxed text-muted-foreground">{t("simul.hint")}</p>

          {/* 就绪检测 */}
          {preflight && (
            <div className="flex flex-col gap-2 rounded-lg border bg-card p-3 text-xs">
              <PreflightRow
                ok={preflight.model.available}
                label={t("simul.pfModel")}
                detail={preflight.model.detail}
                onClick={() => handleConfigure("model")}
              />
              {preflight.simulMt && (
                <PreflightRow
                  ok={preflight.simulMt.available}
                  label={t("simul.pfSimulMt")}
                  detail={preflight.simulMt.detail}
                />
              )}
              {preflight.simulAudio && (
                <PreflightRow
                  ok={preflight.simulAudio.available && preflight.simulAudio.running}
                  label={t("simul.audioConfig")}
                  detail={preflight.simulAudio.detail}
                  onClick={goDefaults}
                />
              )}
              <PreflightRow
                ok={preflight.asr.available}
                label={t("simul.pfAsr")}
                detail={preflight.asr.detail}
                onClick={() => handleConfigure("asr")}
              />
              <PreflightRow ok={true} label={t("simul.pfTts")} detail={preflight.tts.detail} />
              <PreflightRow
                ok={preflight.kb.mounted}
                label={t("simul.pfKb")}
                detail={
                  preflight.kb.mounted
                    ? `${t("simul.kbMounted")}：${preflight.kb.names.join("、")}`
                    : t("simul.kbNotMounted")
                }
                onClick={() => handleConfigure("kb")}
              />
            </div>
          )}

          {/* ASR 未就绪：就地展开引擎 + 模型安装引导（与语音通话页同款，一键装好）。
              ref 供就绪检测「去配置」滚动定位；高亮 1.8s 提示落点。 */}
          {preflight && !preflight.asr.available && (
            <div
              ref={asrGuideRef}
              className={cn(
                "rounded-xl transition-shadow",
                guideHighlight === "asr" &&
                  "ring-2 ring-primary ring-offset-2 ring-offset-background",
              )}
            >
              <AsrSetupGuide />
            </div>
          )}

          {/* 知识库未挂载：就地多选挂载（写 AGENT_KB_IDS，与 Agent 输入框同源）。 */}
          {preflight && !preflight.kb.mounted && (
            <div
              ref={kbMountRef}
              className={cn(
                "rounded-xl transition-shadow",
                guideHighlight === "kb" &&
                  "ring-2 ring-primary ring-offset-2 ring-offset-background",
              )}
            >
              <KbMountCard />
            </div>
          )}

          {/* 音频同传状态（配置在默认模型页） */}
          <PreflightRow
            ok={!!preflight?.simulAudio?.available}
            label={t("simul.audioConfig")}
            detail={
              preflight?.simulAudio?.running
                ? t("simul.audioRunning")
                : preflight?.simulAudio?.available
                  ? t("simul.audioDirect")
                  : t("simul.audioNotAvailable")
            }
            onClick={goDefaults}
          />

          {/* ASR 模型选择：已就绪时让用户切换已安装的模型 */}
          {preflight?.asr.available && <AsrModelSelect disabled={inCall} />}

          {/* 说话人模式切换 */}
          <div className="flex flex-col gap-2">
            <Label className="text-xs">{t("simul.mode")}</Label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                disabled={inCall}
                onClick={() => setSpeakerMode("auto")}
                className={cn(
                  "rounded-lg border p-2 text-left transition-colors",
                  speakerMode === "auto" ? "border-primary bg-primary/5" : "hover:bg-muted",
                )}
              >
                <span className="block text-xs font-medium">{t("simul.mode.auto")}</span>
                <span className="mt-0.5 block text-[10px] leading-relaxed text-muted-foreground">
                  {t("simul.mode.autoHint")}
                </span>
              </button>
              <button
                type="button"
                disabled={inCall}
                onClick={() => setSpeakerMode("manual")}
                className={cn(
                  "rounded-lg border p-2 text-left transition-colors",
                  speakerMode === "manual" ? "border-primary bg-primary/5" : "hover:bg-muted",
                )}
              >
                <span className="block text-xs font-medium">{t("simul.mode.manual")}</span>
                <span className="mt-0.5 block text-[10px] leading-relaxed text-muted-foreground">
                  {t("simul.mode.manualHint")}
                </span>
              </button>
            </div>
          </div>

          {/* 自由发言模式：识别语言 + AI 回答语言 */}
          {speakerMode === "auto" && (
            <div className="flex flex-col gap-3">
              <div>
                <Label className="mb-1 block text-xs">{t("simul.asrLang")}</Label>
                <Select value={asrLang} onValueChange={setAsrLang} disabled={inCall}>
                  <SelectTrigger size="sm" className="h-8 text-xs">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={TRANSLATION_SOURCE_AUTO} className="text-xs">
                      {t("simul.asrLangAuto")}
                    </SelectItem>
                    {TRANSLATION_LANGUAGES.map((l) => (
                      <SelectItem key={l.code} value={l.code} className="text-xs">
                        {l.nativeLabel}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="mt-1 text-[10px] text-muted-foreground">{t("simul.asrLangHint")}</p>
              </div>
              <div>
                <Label className="mb-1 block text-xs">{t("simul.aiReplyLang")}</Label>
                <Select value={aiReplyLang} onValueChange={setAiReplyLang} disabled={inCall}>
                  <SelectTrigger size="sm" className="h-8 text-xs">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {TRANSLATION_LANGUAGES.map((l) => (
                      <SelectItem key={l.code} value={l.code} className="text-xs">
                        {l.nativeLabel}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="mt-1 text-[10px] text-muted-foreground">
                  {t("simul.aiReplyLangHint")}
                </p>
              </div>
            </div>
          )}

          {/* 指定说话人模式：参与者配置 + 当前说话人切换 */}
          {speakerMode === "manual" && (
            <>
              <div className="flex flex-col gap-2">
                <Label className="text-xs">{t("simul.participants")}</Label>
                {participants.map((p) => (
                  <ParticipantRow
                    key={p.id}
                    participant={p}
                    onChange={(np) => updateParticipant(p.id, np)}
                    onRemove={participants.length > 1 ? () => removeParticipant(p.id) : undefined}
                  />
                ))}
                <Button size="sm" variant="outline" onClick={addParticipant} disabled={inCall}>
                  <PlusIcon data-icon="inline-start" className="size-3.5" />
                  {t("simul.addParticipant")}
                </Button>
              </div>

              <div>
                <Label className="mb-1 block text-xs">{t("simul.activeSpeaker")}</Label>
                <Select
                  value={activeParticipant}
                  onValueChange={setActiveParticipant}
                  disabled={inCall}
                >
                  <SelectTrigger size="sm" className="h-8 text-xs">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {participants.map((p) => (
                      <SelectItem key={p.id} value={p.id} className="text-xs">
                        {p.name} ({p.speakLang})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="mt-1 text-[10px] text-muted-foreground">
                  {t("simul.activeSpeakerHint")}
                </p>
              </div>
            </>
          )}

          {/* 麦克风灵敏度（VAD 阈值） */}
          <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between">
              <Label className="text-xs">{t("simul.vadSensitivity")}</Label>
              <span className="text-[10px] text-muted-foreground tabular-nums">
                {vadSensitivity}/10
              </span>
            </div>
            <input
              type="range"
              min={1}
              max={10}
              step={1}
              value={vadSensitivity}
              onChange={(e) => setVadSensitivity(Number(e.target.value))}
              className="h-1.5 w-full cursor-pointer appearance-none rounded-full bg-muted accent-primary"
            />
            <p className="text-[10px] text-muted-foreground">{t("simul.vadSensitivityHint")}</p>
          </div>

          {/* 错误提示 */}
          {error && <CopyableError text={error} />}

          {/* 开始 / 停止 */}
          {!inCall ? (
            <Button
              size="lg"
              className="w-full"
              disabled={
                phase === "starting" || !preflight?.model.available || !preflight?.asr.available
              }
              onClick={() => void start()}
            >
              {phase === "starting" ? (
                <Loader2Icon data-icon="inline-start" className="animate-spin" />
              ) : (
                <PhoneIcon data-icon="inline-start" />
              )}
              {t("simul.start")}
            </Button>
          ) : (
            <Button size="lg" variant="destructive" className="w-full" onClick={() => void stop()}>
              <PhoneOffIcon data-icon="inline-start" />
              {t("simul.stop")}
            </Button>
          )}
        </div>
      </aside>

      {/* 右侧：通话区 */}
      <main className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* 顶栏 */}
        {inCall && (
          <header className="flex shrink-0 items-center gap-2.5 border-b px-4 py-2.5">
            <span className="flex items-center gap-1.5 text-sm">
              {phase === "speaking" ? (
                <AudioLinesIcon className="size-4 text-primary" />
              ) : phase === "listening" ? (
                <MicIcon className="size-4 text-primary" />
              ) : (
                <Loader2Icon className="size-4 animate-spin text-primary" />
              )}
              <span className="font-medium">{t(`simul.phase.${phase}`)}</span>
            </span>
            <Badge variant="secondary" className="text-[10px]">
              {displayParticipants.length} {t("simul.participants")}
            </Badge>
            {vadDebug && (
              <span className="ml-auto flex items-center gap-2 font-mono text-[10px] text-muted-foreground">
                <span className={vadDebug.started ? "text-success-emphasis" : "text-amber-500"}>
                  {vadDebug.started ? "VAD ready" : "VAD warmup"}
                </span>
                <span>rms={vadDebug.rms.toFixed(4)}</span>
                <span>thr={vadDebug.threshold.toFixed(4)}</span>
                <span>floor={vadDebug.noiseFloor.toFixed(4)}</span>
                <span
                  className={vadDebug.rms >= vadDebug.threshold ? "font-bold text-primary" : ""}
                >
                  {vadDebug.speaking
                    ? "SPEAKING"
                    : vadDebug.rms >= vadDebug.threshold
                      ? "above"
                      : "below"}
                </span>
              </span>
            )}
          </header>
        )}

        {/* 静音跳过转写提示 */}
        {inCall && silenceHint && (
          <div className="flex shrink-0 items-center gap-2 border-b bg-amber-50 px-4 py-1.5 dark:bg-amber-950/30">
            <span className="text-xs text-amber-700 dark:text-amber-300">
              {t("simul.silenceSkipped", {
                rms: silenceHint.rms.toFixed(4),
                threshold: silenceHint.threshold.toFixed(4),
              })}
            </span>
          </div>
        )}

        {/* 管线调试日志 */}
        {inCall && pipelineDebug.length > 0 && (
          <div className="max-h-32 shrink-0 overflow-y-auto border-b bg-zinc-950/50 px-3 py-1.5 font-mono text-[10px] leading-tight">
            {pipelineDebug.slice(-15).map((d, i) => {
              const stageColor =
                d.stage === "asr"
                  ? "text-info-strong"
                  : d.stage === "ai"
                    ? "text-success-strong"
                    : d.stage === "tts"
                      ? "text-amber-400"
                      : d.stage === "translate"
                        ? "text-purple-400"
                        : "text-zinc-400";
              const time = new Date(d.ts).toLocaleTimeString("en-US", {
                hour12: false,
                hour: "2-digit",
                minute: "2-digit",
                second: "2-digit",
                fractionalSecondDigits: 3,
              });
              const dataStr = d.data ? " " + JSON.stringify(d.data) : "";
              return (
                <div key={i} className="flex gap-1.5">
                  <span className="text-zinc-600">{time}</span>
                  <span className={stageColor}>[{d.stage}]</span>
                  <span className="text-zinc-300">
                    {d.event}
                    {dataStr}
                  </span>
                </div>
              );
            })}
          </div>
        )}

        {/* 模型重载提示 */}
        {inCall && modelReloading && (
          <div className="flex shrink-0 items-center gap-2 border-b bg-amber-50 px-4 py-1.5 dark:bg-amber-950/30">
            <Loader2Icon className="size-3.5 animate-spin text-amber-600 dark:text-amber-400" />
            <span className="text-xs text-amber-700 dark:text-amber-300">
              {modelReloadMessage || t("simul.modelReloading")}
            </span>
          </div>
        )}

        {/* 文件上传模式（无麦克风时） */}
        {inCall && noMicMode && (
          <div className="flex shrink-0 items-center gap-2 border-b bg-blue-50 px-4 py-2 dark:bg-blue-950/30">
            <input
              ref={fileInputRef}
              type="file"
              accept=".wav,audio/wav"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void handleFileUpload(f);
                e.target.value = "";
              }}
            />
            <Button size="sm" variant="outline" onClick={() => fileInputRef.current?.click()}>
              <UploadIcon data-icon="inline-start" className="size-4" />
              {t("simul.uploadAudio")}
            </Button>
            <span className="text-xs text-blue-600 dark:text-blue-400">{t("simul.noMicHint")}</span>
          </div>
        )}

        {/* 对话流 */}
        <div className="min-h-0 flex-1 overflow-y-auto" ref={scrollRef}>
          {!showOutput ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
              <div className="flex size-20 items-center justify-center rounded-2xl bg-primary/15">
                <LanguagesIcon className="size-9 text-primary" />
              </div>
              <p className="text-lg font-medium">{t("simul.title")}</p>
              <p className="max-w-md text-sm text-muted-foreground">{t("simul.emptyHint")}</p>
              <div className="mt-4 flex flex-wrap justify-center gap-2">
                <Badge variant="secondary" className="gap-1">
                  <MicIcon className="size-3" /> {t("simul.feature.asr")}
                </Badge>
                <Badge variant="secondary" className="gap-1">
                  <LanguagesIcon className="size-3" /> {t("simul.feature.translate")}
                </Badge>
                <Badge variant="secondary" className="gap-1">
                  <LibraryIcon className="size-3" /> {t("simul.feature.rag")}
                </Badge>
                <Badge variant="secondary" className="gap-1">
                  <BotIcon className="size-3" /> {t("simul.feature.ai")}
                </Badge>
                <Badge variant="secondary" className="gap-1">
                  <AudioLinesIcon className="size-3" /> {t("simul.feature.tts")}
                </Badge>
              </div>
            </div>
          ) : (
            <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-6 py-6">
              {entries.map((e) => {
                const p = displayParticipants.find((x) => x.id === e.participantId);
                const name = p?.name ?? e.participantId;
                return <EntryBubble key={e.id} entry={e} participantName={name} />;
              })}

              {/* AI 正在生成的流式回答 */}
              {aiPartial && (
                <div className="flex gap-3">
                  <div className="flex size-7 shrink-0 items-center justify-center rounded-full bg-muted">
                    <BotIcon className="size-4 text-muted-foreground" />
                  </div>
                  <div className="max-w-[85%] min-w-0 flex-1">
                    <div className="rounded-2xl rounded-tl-md border bg-card px-4 py-2.5">
                      <p className="text-sm leading-relaxed">{aiPartial}</p>
                      <span className="animate-pulse text-primary">▍</span>
                    </div>
                  </div>
                </div>
              )}

              {/* 思考中占位 */}
              {phase === "thinking" && !aiPartial && (
                <div className="flex items-center gap-2 py-2 text-sm text-muted-foreground">
                  <Loader2Icon className="size-3.5 animate-spin" />
                  <BotIcon className="size-3.5" />
                  <span>{t("simul.thinking")}</span>
                </div>
              )}

              {/* RAG 证据面板 */}
              {citations.length > 0 && (
                <div className="rounded-xl border bg-muted/30 p-3">
                  <div className="mb-2 flex items-center gap-1.5">
                    <LibraryIcon className="size-3.5 text-primary" />
                    <span className="text-xs font-medium">{t("simul.ragEvidence")}</span>
                    <Badge variant="secondary" className="text-[10px]">
                      {citations.length}
                    </Badge>
                  </div>
                  <div className="flex flex-col gap-1.5">
                    {citations.map((c) => (
                      <div
                        key={c.n}
                        className="flex items-start gap-1.5 text-[11px] leading-relaxed"
                      >
                        <span className="mt-0.5 shrink-0 rounded bg-primary/10 px-1 text-primary">
                          [{c.n}]
                        </span>
                        <span className="text-muted-foreground">
                          《{c.docName}》— {c.snippet}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {inCall && entries.length === 0 && !aiPartial && (
                <div className="flex flex-col items-center gap-2 py-16 text-sm text-muted-foreground">
                  <SparklesIcon className="size-5" />
                  <span>{t("simul.talkToStart")}</span>
                </div>
              )}
            </div>
          )}
        </div>

        {/* 实时字幕（双行：原文 + 译文） */}
        {inCall && (activePartial || activeTranslationPartial) && (
          <div className="shrink-0 border-t bg-muted/30 px-6 py-2.5">
            <div className="mx-auto flex max-w-3xl flex-col gap-1 text-sm">
              {activePartial && (
                <div className="flex items-start gap-2">
                  <span className="mt-0.5 shrink-0 rounded-full bg-primary/10 px-2 py-0.5 text-[11px] text-primary">
                    {displayParticipants.find((p) => p.id === micParticipantId)?.name ?? ""}
                  </span>
                  <span className="min-w-0 flex-1 text-muted-foreground">
                    {activePartial}
                    <span className="animate-pulse">▍</span>
                  </span>
                </div>
              )}
              {activeTranslationPartial && (
                <div className="flex items-start gap-2 pl-1">
                  <span
                    className={cn(
                      "mt-0.5 shrink-0 rounded-full px-2 py-0.5 text-[11px]",
                      usingSimulMt
                        ? "bg-success-emphasis/10 text-success-intense dark:text-success-strong"
                        : "bg-blue-500/10 text-blue-600 dark:text-blue-400",
                    )}
                  >
                    {usingSimulMt ? t("simul.mtBadge") : t("simul.translateBadge")}
                  </span>
                  <span className="min-w-0 flex-1">
                    {activeTranslationPartial}
                    <span className="animate-pulse">▍</span>
                  </span>
                </div>
              )}
            </div>
          </div>
        )}

        {/* 回到底部 */}
        {!isAtBottom && (
          <button
            onClick={scrollToBottom}
            className="absolute bottom-4 left-1/2 z-10 flex -translate-x-1/2 items-center gap-1.5 rounded-full bg-background/80 px-3 py-1.5 text-xs shadow-lg backdrop-blur transition-opacity hover:bg-background"
          >
            <ChevronDownIcon className="size-3.5" />
            {t("agent.scrollBottom")}
            {unreadCount > 0 && (
              <span className="ml-0.5 rounded-full bg-primary px-1.5 py-0.5 text-[10px] leading-none text-primary-foreground">
                {unreadCount}
              </span>
            )}
          </button>
        )}
      </main>
    </div>
  );
}
