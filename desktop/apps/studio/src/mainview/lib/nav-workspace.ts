import { useMemo } from "react";
import {
  SquareTerminalIcon,
  WandSparklesIcon,
  LibraryIcon,
  ShapesIcon,
  ClapperboardIcon,
  AudioWaveformIcon,
  PhoneIcon,
  LanguagesIcon,
  EarthIcon,
  ScanSearchIcon,
  BrainIcon,
  MailIcon,
  BoxIcon,
  BoxesIcon,
  DnaIcon,
  ClipboardCheckIcon,
  MonitorSmartphoneIcon,
  GaugeIcon,
  WorkflowIcon,
  ChartColumnIcon,
  ScaleIcon,
  MonitorIcon,
  FileCode2Icon,
  type LucideIcon,
} from "lucide-react";

import { useAppStore, type AppId } from "@stores/app";

/**
 * 工作区信息架构：把原先 15 个平铺图标收敛为 4 个工作区。
 *
 * 设计原则：
 * 1. 主舞台（Agent）独占一个工作区——它是高频入口，不该和工具挤在一起。
 * 2. 「创作」按 VIP 解锁，承载所有生成类能力（图/视频/语音/翻译/OCR…）。
 * 3. 「知识」常驻：知识库 / 记忆 / 进化是 Agent 的长期记忆层；技能管理归到智能体侧栏。
 * 4. 「系统」收拢低频管理入口（指令 / 基准 / 用量 / 判断层 / 控制台）；设置是全页入口，
 *    由 rail 单独承载，不进任何工作区的 apps——否则同一入口会出现两次。
 */

export type WorkspaceId = "agent" | "create" | "knowledge" | "rsi" | "system";

export type WorkspaceApp = {
  id: AppId;
  labelKey: string;
  icon: LucideIcon;
};

export type Workspace = {
  id: WorkspaceId;
  labelKey: string;
  /** 侧栏简短标签（避免英文长词在 64px rail 中截断）。 */
  railLabelKey?: string;
  icon: LucideIcon;
  apps: WorkspaceApp[];
};

export const WORKSPACES: Workspace[] = [
  {
    id: "agent",
    labelKey: "ws.agent",
    icon: SquareTerminalIcon,
    apps: [{ id: "agent", labelKey: "apps.agent", icon: SquareTerminalIcon }],
  },
  {
    id: "create",
    labelKey: "ws.create",
    icon: WandSparklesIcon,
    apps: [
      { id: "image", labelKey: "apps.image", icon: ShapesIcon },
      { id: "video", labelKey: "apps.video", icon: ClapperboardIcon },
      { id: "voice", labelKey: "apps.voice", icon: AudioWaveformIcon },
      { id: "voicecall", labelKey: "apps.voicecall", icon: PhoneIcon },
      { id: "simul", labelKey: "apps.simul", icon: LanguagesIcon },
      { id: "translate", labelKey: "apps.translate", icon: EarthIcon },
      { id: "prompt", labelKey: "apps.prompt", icon: WandSparklesIcon },
      { id: "ocr", labelKey: "apps.ocr", icon: ScanSearchIcon },
      { id: "cad", labelKey: "apps.cad", icon: BoxIcon },
    ],
  },
  {
    id: "knowledge",
    labelKey: "ws.knowledge",
    icon: LibraryIcon,
    apps: [
      { id: "kb", labelKey: "apps.kb", icon: LibraryIcon },
      { id: "memory", labelKey: "apps.memory", icon: BrainIcon },
      { id: "mail", labelKey: "apps.mail", icon: MailIcon },
      // 技能管理已搬进智能体侧栏，知识工作区不再重复暴露入口。
      { id: "evolution", labelKey: "apps.evolution", icon: DnaIcon },
      { id: "hitl", labelKey: "apps.hitl", icon: ClipboardCheckIcon },
      { id: "markdown", labelKey: "apps.markdown", icon: FileCode2Icon },
    ],
  },
  {
    id: "rsi",
    labelKey: "ws.rsi",
    railLabelKey: "ws.rsi.rail",
    icon: DnaIcon,
    apps: [{ id: "rsi", labelKey: "apps.rsi", icon: DnaIcon }],
  },
  {
    id: "system",
    labelKey: "ws.system",
    // 「系统」是低频管理工具的集合，用盒子表达容器；齿轮专属于「设置」，避免两处撞图标。
    icon: BoxesIcon,
    // 设置不在这里：它是全页入口，已提升为 rail 里紧跟在「系统」下方的一级入口
    // （见 workspace-rail.tsx）。放进 apps 会让「系统」面板与 rail 出现两个设置入口。
    apps: [
      { id: "command", labelKey: "apps.command", icon: MonitorSmartphoneIcon },
      { id: "workflow", labelKey: "apps.workflow", icon: WorkflowIcon },
      { id: "benchmark", labelKey: "apps.benchmark", icon: GaugeIcon },
      { id: "usage", labelKey: "apps.usage", icon: ChartColumnIcon },
      { id: "judgment", labelKey: "apps.judgment", icon: ScaleIcon },
      { id: "console", labelKey: "apps.console", icon: MonitorIcon },
    ],
  },
];

const APP_TO_WORKSPACE: Record<AppId, WorkspaceId> = {
  agent: "agent",
  voicecall: "create",
  voice: "create",
  image: "create",
  video: "create",
  ocr: "create",
  translate: "create",
  prompt: "create",
  simul: "create",
  cad: "create",
  kb: "knowledge",
  memory: "knowledge",
  mail: "knowledge",
  skills: "knowledge",
  evolution: "knowledge",
  hitl: "knowledge",
  markdown: "knowledge",
  benchmark: "system",
  rsi: "rsi",
  command: "system",
  workflow: "system",
  usage: "system",
  judgment: "system",
  console: "system",
};

/**
 * 从激活应用推导所在工作区。
 *
 * 设置不参与推导：它是 rail 的一级全页入口，不属于任何工作区（否则设置页会挂出
 * 「系统」的二级应用列表，和设置自己的分类导航并排成两个侧栏）。
 */
export function useActiveWorkspace(): WorkspaceId {
  const activeApp = useAppStore((s) => s.activeApp);
  return useMemo(() => APP_TO_WORKSPACE[activeApp] ?? "agent", [activeApp]);
}

/** 单应用工作区（如 agent）不需要二级导航。 */
export function isSingleAppWorkspace(ws: Workspace): boolean {
  return ws.apps.length <= 1;
}
