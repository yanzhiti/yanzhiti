import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";

import type { IslandActivity, IslandWorldPet, IslandWorldState } from "../../shared/island";
import { ISLAND_WORLD, islandWanderLegMs, pickIslandWanderTarget } from "../../shared/island";
import { normalizePetKind, PET_LONG_PRESS_MS, type PetKind } from "../../shared/pet";
// B28 形象升级：岛上住民与桌面跟身宠共用同一批概念图抠图精灵（厚涂质感）。
import spriteBaize from "../pet/assets/sprite-baize.png";
import spriteJingwei from "../pet/assets/sprite-jingwei.png";
import spriteKunpeng from "../pet/assets/sprite-kunpeng.png";
import spriteZhulong from "../pet/assets/sprite-zhulong.png";

/**
 * 岛民世界（B5，docs/dynamic-island-pet-design.md §1.A）。
 *
 * 世界层是展开面板的背景舞台（420×120），系统状态 = 岛上自然物：
 * 帆船 = Agent 任务、云雨+水库 = 下载、火山 = 推理服务、树花 = 知识库、
 * 纸飞机 = 待授权、萤火虫 = 空闲卸载；白泽站在岛上，表情 = 状态机出口。
 *
 * 铁律（设计稿 §1.B / phase0 清单）：
 * - **无事件不渲染**：世界状态由 shared/island.ts 的 deriveIslandWorld 纯推导，
 *   元素为 null/false 时这里连 DOM 都不产出；
 * - 世界层 pointer-events: none，只有可点元素（.world-hot）单独开 —— 不挡页面行；
 * - 全部是渲染层动画，不改窗口尺寸节奏（Loomy 固定窗口模型教训）；
 * - 世界层整体在岛体轮廓内，不触碰 SetWindowRgn。
 */

/**
 * 世界层的动作：全部是既有深链/页内跳转，不新增 RPC。会话 id 由 IslandApp 闭包提供。 */
export type IslandWorldActions = {
  openAgent: () => void;
  openModels: () => void;
  openServer: () => void;
  openKb: () => void;
  /** 纸飞机：留在岛上，跳到授权页（由 IslandApp 用页内翻页实现）。 */
  openPermissionPage: () => void;
  /** 岛宠一体 B6 / B27：按住住民拖出岛 → 同一只被拎起的独立宠物窗（主进程读光标接管）。 */
  dragOutPet: () => void;
};

const OUTLINE = "#185FA5"; // 白身轮廓：深色岛面上白身必须带轮廓（设计稿 §1.5 色板）

// B28 住民精灵：与桌面宠同一批抠图 PNG。
const RESIDENT_SPRITE: Record<PetKind, string> = {
  baize: spriteBaize,
  jingwei: spriteJingwei,
  kunpeng: spriteKunpeng,
  zhulong: spriteZhulong,
};

// B18 形象色板（PetHeadMini 品牌位小头像仍在用）：青绿蓬鬃 + 金角 + 额心金菱
// + 青绿大眼 + 粉鼻。全部是装饰色板常量，不进主题令牌（岛上专属）。
const MANE_DEEP = "oklch(0.72 0.08 185)"; // 鬃毛深青
const MANE_LIGHT = "oklch(0.84 0.06 170)"; // 鬃毛浅薄荷
const EYE_TEAL = "oklch(0.62 0.09 195)"; // 虹膜青绿
const GOLD = "#FAC775"; // 金角 / 额饰 / 喙
const NOSE_PINK = "oklch(0.78 0.07 20)"; // 粉鼻
const JINGWEI_PINK = "#F4C0D1"; // 精卫头羽
const ZHULONG_RED = "oklch(0.55 0.12 25)"; // 烛龙红鳞
const ZHULONG_BELLY = "oklch(0.85 0.03 80)"; // 烛龙腹甲
const KUN_GREEN = "oklch(0.68 0.08 165)"; // 鹏羽深绿
const KUN_LIGHT = "oklch(0.82 0.06 165)"; // 鹏羽浅绿
const CRITTER_DARK = "oklch(0.28 0.02 250)"; // 小住民瞳色

/** 表情的眼睛/嘴（共用坐标轴：脸心 cx,cy，尺寸系数 s）。 */
function PetFace({ pet, cx, cy, s }: { pet: IslandWorldPet; cx: number; cy: number; s: number }) {
  const ex = 4 * s;
  const eyeY = cy;
  switch (pet) {
    case "focus":
      return (
        <g>
          <path
            d={`M${cx - ex - 1.6 * s} ${eyeY} L${cx - ex + 1.6 * s} ${eyeY}`}
            stroke={OUTLINE}
            strokeWidth={1.4 * s}
            strokeLinecap="round"
            fill="none"
          />
          <path
            d={`M${cx + ex - 1.6 * s} ${eyeY} L${cx + ex + 1.6 * s} ${eyeY}`}
            stroke={OUTLINE}
            strokeWidth={1.4 * s}
            strokeLinecap="round"
            fill="none"
          />
          <path
            d={`M${cx - 1.6 * s} ${eyeY + 3 * s} Q${cx} ${eyeY + 4.6 * s} ${cx + 1.6 * s} ${eyeY + 3 * s}`}
            stroke={OUTLINE}
            strokeWidth={1.1 * s}
            strokeLinecap="round"
            fill="none"
          />
        </g>
      );
    case "happy":
      return (
        <g>
          <path
            d={`M${cx - ex - 1.8 * s} ${eyeY + 0.8 * s} Q${cx - ex} ${eyeY - 1.8 * s} ${cx - ex + 1.8 * s} ${eyeY + 0.8 * s}`}
            stroke={OUTLINE}
            strokeWidth={1.4 * s}
            strokeLinecap="round"
            fill="none"
          />
          <path
            d={`M${cx + ex - 1.8 * s} ${eyeY + 0.8 * s} Q${cx + ex} ${eyeY - 1.8 * s} ${cx + ex + 1.8 * s} ${eyeY + 0.8 * s}`}
            stroke={OUTLINE}
            strokeWidth={1.4 * s}
            strokeLinecap="round"
            fill="none"
          />
          <path
            d={`M${cx - 2 * s} ${eyeY + 2.6 * s} Q${cx} ${eyeY + 5 * s} ${cx + 2 * s} ${eyeY + 2.6 * s} Z`}
            fill={OUTLINE}
          />
        </g>
      );
    case "surprised":
      return (
        <g>
          <circle
            cx={cx - ex}
            cy={eyeY}
            r={2 * s}
            fill="none"
            stroke={OUTLINE}
            strokeWidth={1.2 * s}
          />
          <circle
            cx={cx + ex}
            cy={eyeY}
            r={2 * s}
            fill="none"
            stroke={OUTLINE}
            strokeWidth={1.2 * s}
          />
          <ellipse cx={cx} cy={eyeY + 3.6 * s} rx={1.6 * s} ry={2 * s} fill={OUTLINE} />
        </g>
      );
    case "sleep":
      return (
        <g>
          <path
            d={`M${cx - ex - 1.8 * s} ${eyeY} Q${cx - ex} ${eyeY + 1.8 * s} ${cx - ex + 1.8 * s} ${eyeY}`}
            stroke={OUTLINE}
            strokeWidth={1.4 * s}
            strokeLinecap="round"
            fill="none"
          />
          <path
            d={`M${cx + ex - 1.8 * s} ${eyeY} Q${cx + ex} ${eyeY + 1.8 * s} ${cx + ex + 1.8 * s} ${eyeY}`}
            stroke={OUTLINE}
            strokeWidth={1.4 * s}
            strokeLinecap="round"
            fill="none"
          />
          <text x={cx + 8 * s} y={cy - 6 * s} fontSize={6 * s} fill="currentColor" opacity={0.55}>
            z
          </text>
          <text x={cx + 11 * s} y={cy - 11 * s} fontSize={8 * s} fill="currentColor" opacity={0.4}>
            Z
          </text>
        </g>
      );
    default:
      return (
        <g>
          {/* B18 平静脸对齐概念图：青绿大眼（带高光）+ 粉鼻；眨眼保留。 */}
          <g className="world-eyes">
            <circle cx={cx - ex} cy={eyeY} r={2 * s} fill={EYE_TEAL} />
            <circle cx={cx - ex + 0.7 * s} cy={eyeY - 0.7 * s} r={0.6 * s} fill="#FFFFFF" />
            <circle cx={cx + ex} cy={eyeY} r={2 * s} fill={EYE_TEAL} />
            <circle cx={cx + ex + 0.7 * s} cy={eyeY - 0.7 * s} r={0.6 * s} fill="#FFFFFF" />
          </g>
          <ellipse cx={cx} cy={eyeY + 1.7 * s} rx={0.9 * s} ry={0.6 * s} fill={NOSE_PINK} />
          <path
            d={`M${cx - 1.4 * s} ${eyeY + 3.2 * s} Q${cx} ${eyeY + 4.6 * s} ${cx + 1.4 * s} ${eyeY + 3.2 * s}`}
            stroke={OUTLINE}
            strokeWidth={1.1 * s}
            strokeLinecap="round"
            fill="none"
          />
        </g>
      );
  }
}

/** 金角 + 额斑（头顶部装饰，收起/展开共用同一形状）。B9.9 偶尔抖一下的微动。 */
function PetHorns({ cx, top, s }: { cx: number; top: number; s: number }) {
  return (
    <g className="pet-horns">
      <path
        d={`M${cx - 3.4 * s} ${top + 2.6 * s} C${cx - 5.4 * s} ${top - 2.4 * s} ${cx - 3.2 * s} ${top - 4.4 * s} ${cx - 1.2 * s} ${top - 2.8 * s} L${cx - 2 * s} ${top + 1.4 * s} Z`}
        fill="var(--warn)"
      />
      <path
        d={`M${cx + 3.4 * s} ${top + 2.6 * s} C${cx + 5.4 * s} ${top - 2.4 * s} ${cx + 3.2 * s} ${top - 4.4 * s} ${cx + 1.2 * s} ${top - 2.8 * s} L${cx + 2 * s} ${top + 1.4 * s} Z`}
        fill="var(--warn)"
      />
      <path
        d={`M${cx} ${top + 1.6 * s} L${cx + 1.4 * s} ${top + 3.4 * s} L${cx} ${top + 5.2 * s} L${cx - 1.4 * s} ${top + 3.4 * s} Z`}
        fill="var(--warn)"
      />
    </g>
  );
}

/** 收起态胶囊里的迷你住民（顶替品牌字位，18×18）；宠物离家时画迷你空窝。 */
export function PetHeadMini({ pet, kind: kindRaw }: { pet: IslandWorldPet | null; kind?: string }) {
  const kind = normalizePetKind(kindRaw);
  if (pet == null) {
    return (
      <svg className="pet-mini" width={18} height={18} viewBox="0 0 18 18" aria-hidden="true">
        {/* 空窝：一圈草色圆窝 + 留白，一眼看出「它出门了」。 */}
        <ellipse cx={9} cy={12} rx={7} ry={4.4} fill="var(--accent)" opacity={0.28} />
        <ellipse cx={9} cy={11.4} rx={5.2} ry={3} fill="var(--accent)" opacity={0.4} />
        <ellipse cx={9} cy={12} rx={3.4} ry={1.8} fill="#000000" opacity={0.35} />
        <circle cx={4.6} cy={9.4} r={0.9} fill="var(--dim)" opacity={0.8} />
        <circle cx={13.4} cy={9.4} r={0.9} fill="var(--dim)" opacity={0.8} />
      </svg>
    );
  }
  if (kind === "jingwei") {
    // 精卫：粉头 + 金喙 + 头顶呆毛。
    return (
      <svg className="pet-mini" width={18} height={18} viewBox="0 0 18 18" aria-hidden="true">
        <circle cx={9} cy={10.5} r={7.4} fill="var(--accent)" opacity={0.4} />
        <circle cx={9} cy={10.5} r={6} fill="var(--accent)" opacity={0.65} />
        <circle cx={9} cy={10.5} r={4.8} fill={JINGWEI_PINK} stroke={OUTLINE} strokeWidth={0.9} />
        <path
          d="M9 5.4 Q7.6 3.2 10 2.4 Q9.4 4.4 10.6 5.6 Z"
          fill={JINGWEI_PINK}
          stroke={OUTLINE}
          strokeWidth={0.5}
        />
        <path d="M4.8 10.5 L2.8 11.4 L4.8 12.3 Z" fill={GOLD} stroke={OUTLINE} strokeWidth={0.4} />
        <CritterEye pet={pet} cx={7.4} cy={10} color={CRITTER_DARK} />
      </svg>
    );
  }
  if (kind === "kunpeng") {
    // 鹏：绿羽 + 金喙 + 冠羽。
    return (
      <svg className="pet-mini" width={18} height={18} viewBox="0 0 18 18" aria-hidden="true">
        <circle cx={9} cy={10.5} r={7.4} fill="var(--accent)" opacity={0.4} />
        <circle cx={9} cy={10.5} r={6} fill="var(--accent)" opacity={0.65} />
        <circle cx={9} cy={10.5} r={4.8} fill={KUN_LIGHT} stroke={KUN_GREEN} strokeWidth={0.9} />
        <path
          d="M5.6 6.6 Q9 3.4 12.4 6.6"
          stroke={KUN_GREEN}
          strokeWidth={1.1}
          fill="none"
          strokeLinecap="round"
        />
        <path d="M4.8 10.5 L2.8 11.4 L4.8 12.3 Z" fill={GOLD} stroke={OUTLINE} strokeWidth={0.4} />
        <CritterEye pet={pet} cx={7.4} cy={10} color={CRITTER_DARK} />
      </svg>
    );
  }
  if (kind === "zhulong") {
    // 烛龙：红鳞 + 金角 + 腹甲色吻部。
    return (
      <svg className="pet-mini" width={18} height={18} viewBox="0 0 18 18" aria-hidden="true">
        <circle cx={9} cy={10.5} r={7.4} fill="var(--accent)" opacity={0.4} />
        <circle cx={9} cy={10.5} r={6} fill="var(--accent)" opacity={0.65} />
        <circle cx={9} cy={10.5} r={4.8} fill={ZHULONG_RED} stroke={OUTLINE} strokeWidth={0.9} />
        <ellipse cx={7.2} cy={12.2} rx={2.4} ry={1.6} fill={ZHULONG_BELLY} />
        <PetHorns cx={9} top={4.2} s={0.8} />
        <CritterEye pet={pet} cx={7.6} cy={9.6} color={oklchDark()} />
        <CritterEye pet={pet} cx={11.4} cy={9.6} color={oklchDark()} />
      </svg>
    );
  }
  return (
    <svg className="pet-mini" width={18} height={18} viewBox="0 0 18 18" aria-hidden="true">
      <circle cx={9} cy={10.5} r={7.4} fill="var(--accent)" opacity={0.4} />
      <circle cx={9} cy={10.5} r={6} fill="var(--accent)" opacity={0.65} />
      {/* B18 对齐概念图：脑后一圈青绿鬃 + 白脸 + 金角 + 额心宝石 + 青绿大眼。 */}
      <circle cx={9} cy={10.5} r={5.4} fill={MANE_DEEP} />
      <circle cx={5} cy={8.4} r={1.6} fill={MANE_LIGHT} />
      <circle cx={13} cy={8.4} r={1.6} fill={MANE_LIGHT} />
      <PetHorns cx={9} top={3.4} s={0.9} />
      <circle cx={9} cy={10.5} r={4.2} fill="#FFFFFF" stroke={OUTLINE} strokeWidth={0.9} />
      <path d="M9 7.8 L9.9 9.1 L9 10.4 L8.1 9.1 Z" fill={GOLD} stroke={OUTLINE} strokeWidth={0.3} />
      <PetFace pet={pet} cx={9} cy={11.2} s={0.55} />
    </svg>
  );
}

/** 烛龙瞳色（暗红黑，不能复用蓝 OUTLINE）。 */
function oklchDark(): string {
  return "oklch(0.22 0.03 25)";
}

/**
 * 皮影戏道具（B7 §1.B）：宠物在家的实时表演 —— 分镜脚本 = 工具调用事件流。
 *
 * activity 为 null 时连 DOM 都不产出（无事件不演）；全部是渲染层 transform/
 * opacity 动画，不触碰窗口尺寸节奏。道具画在白泽身边，位置与 B17 左厢舞台
 * 坐标同源：白泽（64,149）／树（104,159 基）／帆船（39,176）／水库（6-30,166）。
 */
function ShadowPlayProps({ activity }: { activity: IslandActivity | null }) {
  if (!activity) return null;
  switch (activity.category) {
    case "edit":
      // edit_file / write_file：蹲在小屋前拿笔涂改。
      return (
        <g className="world-prop">
          <path d="M28 158 L36 148 L44 158 Z" fill="var(--accent)" opacity={0.45} />
          <rect x={31} y={158} width={10} height={7} rx={1} fill="var(--accent)" opacity={0.3} />
          <rect x={35.5} y={161} width={3} height={4} rx={0.6} fill="var(--dim)" opacity={0.75} />
          <g className="play-pen">
            <line
              x1={48}
              y1={152}
              x2={54}
              y2={145}
              stroke="var(--warn)"
              strokeWidth={1.6}
              strokeLinecap="round"
            />
            <path
              d="M46 154 L50 154"
              stroke="#FFFFFF"
              strokeWidth={1.1}
              opacity={0.75}
              strokeLinecap="round"
            />
          </g>
        </g>
      );
    case "browse":
      // browser_*：躲在望远镜后张望（架在树冠顶上）。
      return (
        <g className="world-prop">
          <g className="play-telescope">
            <rect
              x={90}
              y={102}
              width={14}
              height={5}
              rx={2.4}
              fill="var(--dim)"
              transform="rotate(-16 97 104.5)"
            />
            <circle cx={103} cy={102} r={2} fill="var(--accent)" opacity={0.85} />
            <rect x={94} y={108} width={2.6} height={11} rx={1} fill="var(--dim)" opacity={0.8} />
          </g>
        </g>
      );
    case "search":
      // search / 知识检索：提着灯笼在树下翻找。
      return (
        <g className="world-prop">
          <g className="play-lantern" style={{ transformOrigin: "104px 112px" }}>
            <line x1={104} y1={112} x2={104} y2={118} stroke="var(--dim)" strokeWidth={0.9} />
            <rect
              x={101.5}
              y={118}
              width={5}
              height={6}
              rx={1.3}
              fill="var(--warn)"
              opacity={0.92}
            />
            <circle
              cx={104}
              cy={121}
              r={4.2}
              fill="var(--warn)"
              opacity={0.22}
              className="world-glow"
            />
          </g>
        </g>
      );
    case "task":
      // task 子智能体：领航的小纸船从母船分出、四散、归队。
      return (
        <g className="world-prop play-paperboat">
          <path d="M30 190 L44 190 L41 195 L33 195 Z" fill="#FFFFFF" opacity={0.85} />
          <path d="M37 190 L37 183 L43 188 L37 188 Z" fill="var(--accent)" opacity={0.8} />
        </g>
      );
    case "download":
      // download：挑水灌进水库（配合 A 层的云雨）。
      return (
        <g className="world-prop">
          <g className="play-pour" style={{ transformOrigin: "18px 152px" }}>
            <path d="M14 152 L22 152 L21 158 L15 158 Z" fill="var(--dim)" />
            <path d="M14 152 Q18 148 22 152" stroke="var(--dim)" strokeWidth={1} fill="none" />
          </g>
          <path
            d="M13 156 Q10 159 10 164"
            stroke="var(--accent)"
            strokeWidth={1.4}
            fill="none"
            className="play-stream"
            strokeLinecap="round"
          />
        </g>
      );
  }
}

/** 气泡拆行：≤18 字符/行、最多两行（超出截断加省略号——预置话术本来就短）。 */
function splitBubbleLines(text: string, max = 18): string[] {
  const chars = Array.from(text.trim());
  if (chars.length <= max) return [text.trim()];
  const first = chars.slice(0, max).join("");
  const rest = chars.slice(max);
  return [first, rest.length > max ? `${rest.slice(0, max - 1).join("")}…` : rest.join("")];
}

/**
 * 小住民的眼睛组（精卫/鲲鹏侧脸单眼、烛龙双眼共用）：表情跟随状态机，
 * 不发明情绪——calm 圆瞳 / happy 月亮弯 / surprised 圈 / sleep 闭眼弧。
 */
function CritterEye({
  pet,
  cx,
  cy,
  color,
}: {
  pet: IslandWorldPet;
  cx: number;
  cy: number;
  color: string;
}) {
  switch (pet) {
    case "sleep":
      return (
        <path
          d={`M${cx - 1.8} ${cy} Q${cx} ${cy + 1.7} ${cx + 1.8} ${cy}`}
          stroke={color}
          strokeWidth={1.2}
          fill="none"
          strokeLinecap="round"
        />
      );
    case "happy":
      return (
        <path
          d={`M${cx - 1.8} ${cy + 0.7} Q${cx} ${cy - 1.5} ${cx + 1.8} ${cy + 0.7}`}
          stroke={color}
          strokeWidth={1.2}
          fill="none"
          strokeLinecap="round"
        />
      );
    case "surprised":
      return <circle cx={cx} cy={cy} r={1.9} fill="none" stroke={color} strokeWidth={1.1} />;
    default:
      return (
        <g>
          <circle cx={cx} cy={cy} r={1.7} fill={color} />
          <circle cx={cx + 0.5} cy={cy - 0.5} r={0.55} fill="#FFFFFF" />
        </g>
      );
  }
}

/**
 * B28 住民精灵：与桌面跟身宠共用概念图抠图 PNG（厚涂质感）。SVG 场景里嵌
 * <image>，底部贴草坡站线（y≈163），等比缩放不越 52×56 盒；hop/idle 类
 * 仍挂在本 <g> 上（回合完成蹦一下照旧）。旧平涂 SVG 住民退役。
 */
function SpriteResidentBody({ kind, pet }: { kind: PetKind; pet: IslandWorldPet }) {
  return (
    <g className={pet === "happy" ? "world-pet-hop" : "world-pet-idle"}>
      <ellipse cx={64} cy={164.5} rx={13} ry={3} fill="#000000" opacity={0.25} />
      <image
        href={RESIDENT_SPRITE[kind]}
        x={38}
        y={107}
        width={52}
        height={56}
        preserveAspectRatio="xMidYMax meet"
      />
    </g>
  );
}

function BaizeResident({ pet }: { pet: IslandWorldPet; look: string }) {
  return <SpriteResidentBody kind="baize" pet={pet} />;
}

function JingweiResident({ pet }: { pet: IslandWorldPet; look: string }) {
  return <SpriteResidentBody kind="jingwei" pet={pet} />;
}

function KunpengResident({ pet }: { pet: IslandWorldPet; look: string }) {
  return <SpriteResidentBody kind="kunpeng" pet={pet} />;
}

function ZhulongResident({ pet }: { pet: IslandWorldPet; look: string }) {
  return <SpriteResidentBody kind="zhulong" pet={pet} />;
}

/**
 * 展开态世界层（B17 左厢竖条 132×208）。收起/展开期间的窗口尺寸由主进程弹簧
 * 驱动，本层只在 open 时挂载、透明度跟随 reveal —— 不参与尺寸节奏。
 * 竖排三层：上空（0~120 云/月/星/海鸥/流星/雨云）→ 草坡（159~176 白泽/树/
 * 火山/水库）→ 海湾（176~208 帆船/烛龙/精卫礁石/鱼跃）。
 */
export function IslandWorldScenery({
  world,
  actions,
  style,
  speech,
  kind: kindRaw,
}: {
  world: IslandWorldState;
  actions: IslandWorldActions;
  style?: CSSProperties;
  /** B8：白泽开口的气泡（回合完成）。null = 不渲染。 */
  speech?: { text: string; audioB64: string | null } | null;
  /** B19 灵宠：岛上住民种类（ISLAND_PET_KIND，缺省白泽）。 */
  kind?: string;
}) {
  const kind = normalizePetKind(kindRaw);
  // B22 岛上拖出也走长按（与桌面跟身宠同一条交互规则）：按住住民
  // PET_LONG_PRESS_MS 才召出宠物窗进拖拽，提前松手 = 取消（不拎起）。
  // 松手取消挂 window 级监听——住民有常驻动画（hop/摆尾），元素会从静止的
  // 光标底下动来动去，<g> 级 mouseleave 会抖动，不能当「放手」信号；
  // 若松手发生在岛窗外（监听收不到），主进程拖拽循环的物理左键检查会兜底：
  // petGrab 起拖后首帧就发现按键已松 → 就地落地回家，无害。
  const grabTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // B27 长按蓄力反馈：按下到拎起的 250ms 里住民要有「被捏住」的视觉承接，
  // 否则手势全程无反馈、宠物像凭空冒出来。
  const [grabbing, setGrabbing] = useState(false);
  useEffect(() => {
    const cancelGrab = () => {
      setGrabbing(false);
      if (grabTimer.current) {
        clearTimeout(grabTimer.current);
        grabTimer.current = null;
      }
    };
    window.addEventListener("mouseup", cancelGrab);
    return () => {
      window.removeEventListener("mouseup", cancelGrab);
      if (grabTimer.current) clearTimeout(grabTimer.current);
    };
  }, []);

  // B33 草坡溜达：住民在草坡可站立区小范围散步（四种灵宠共用同一父级
  // <g>，一次实现全部生效）。与桌面宠 B9 同一哲学：行为循环完全在渲染层，
  // 不碰窗口几何。溜达位移挂在独立的内层 <g> 上——外层的避雨位移
  // （.world-pet-shelter 的 transform）与内层的呼吸/蹦跳各占一个 transform
  // 通道，互不打架（B27 的教训：一个元素只有一条 transform 通道）。
  // **触碰冻结**：光标一碰住民（mouseenter）立即把进行中的位移吸停在读数
  // 处——宠物不动了，长按拖出（PET_LONG_PRESS_MS）的手感才稳；光标移开
  // 恢复溜达。不用 <g> 级 mouseleave 当「放手」信号（常驻动画会让元素从
  // 静止光标底下动来动去、leave 抖动甚至丢事件），改为冻结期间全局监听
  // mousemove、按命中盒实测光标是否已离开——离开才解冻。
  const [wander, setWander] = useState({ dx: 0, ms: 0 });
  const wanderRef = useRef(wander);
  const wanderGRef = useRef<SVGGElement | null>(null);
  const [hoverPaused, setHoverPaused] = useState(false);
  const hoverPausedRef = useRef(false);

  /** 触碰冻结：读 computed transform 把当前位移落成新目标（transition=0），原地定住。 */
  const freezeWander = useCallback(() => {
    const el = wanderGRef.current;
    if (!el) return;
    try {
      const m = getComputedStyle(el).transform;
      // 世界 svg 定宽 132px = viewBox 132 单位（island.css .world），x 向 1:1，
      // 矩阵 e 即 viewBox 单位的当前位移。
      if (m && m !== "none") {
        const dx = new DOMMatrixReadOnly(m).e;
        if (Number.isFinite(dx)) {
          wanderRef.current = { dx, ms: 0 };
          setWander({ dx, ms: 0 });
        }
      }
    } catch {
      // 读不到就让这一步自然滑完——调度循环冻结期间本来不会接下一腿。
    }
  }, []);

  /** 光标碰到住民：立即冻住（同帧生效，不等过渡走完）。 */
  const pauseWander = useCallback(() => {
    if (hoverPausedRef.current) return;
    hoverPausedRef.current = true;
    setHoverPaused(true);
    freezeWander();
  }, [freezeWander]);

  // 冻结期间：全局 mousemove 实测光标是否已离开住民命中盒（外层 world-hot
  // <g> 的屏幕包围盒），离开了才解冻——解决 SVG 动画元素下 mouseleave
  // 丢事件/抖动的老问题；解冻后调度循环先驻足再迈步，不会立刻从脚下溜走。
  useEffect(() => {
    if (!hoverPaused) return;
    const onMove = (e: MouseEvent) => {
      const g = wanderGRef.current?.parentElement;
      if (!g) return;
      const r = g.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) {
        hoverPausedRef.current = false;
        setHoverPaused(false);
      }
    };
    window.addEventListener("mousemove", onMove);
    return () => window.removeEventListener("mousemove", onMove);
  }, [hoverPaused]);

  const sailColor =
    world.boat?.sail === "green"
      ? "var(--ok)"
      : world.boat?.sail === "red"
        ? "var(--err)"
        : "var(--accent)";
  // 水库水位：数据源有百分比就按它，null = 不确定雨量（CSS 小幅波动，不编数字）。
  const reservoir = world.rain
    ? world.rain.percent != null
      ? Math.max(6, Math.min(100, world.rain.percent))
      : null
    : 0;
  // 树上 6 个花位（覆盖在树冠上），按成长取前 N 个。
  const flowerSpots: Array<[number, number]> = [
    [84, 123],
    [94, 118],
    [102, 127],
    [87, 132],
    [98, 133],
    [91, 113],
  ];
  // B8 气泡几何：文本 ≤18 字符/行、最多两行，气泡以白泽头顶为中心，
  // 尾巴指向白泽；夹在世界竖条边界内不越界。
  // B17 白泽家住左厢草坡（身体中心 x=64，头 60）。
  const speechTailSource = 60;
  // B10 环境联动：白泽的身体跟世界走（全部由既有世界状态推导，不发明状态）。
  // 下雨（下载中）→ 走到树下避雨：从家（头 60）向右平移 36px 到树冠下
  // （树心 104），像慢慢走过去；CSS .world-pet-shelter 的位移量与本值一致。
  // B33 溜达：不下雨时住民会在草坡小范围散步，气泡尾巴跟着它当前的
  // 位移走（wander.dx 即相对家的水平偏移）。
  const petSheltered = world.rain != null;
  const petAnchorX = petSheltered ? 96 : speechTailSource + wander.dx;
  // B33 溜达调度：可溜达时先驻足随机时长再迈步；每步按步速走完、驻足、
  // 再走下一段（目标由 shared 的 pickIslandWanderTarget 挑，保证不原地
  // 小碎步）。睡觉 / 避雨 / 皮影戏 / 长按蓄力 / 触碰冻结时不迈新步——各自
  // 有专属位置与动作（睡觉趴原地、避雨去树下、表演站家里），进行中的一步
  // 自然滑完。
  const canWander =
    world.pet != null &&
    world.pet !== "sleep" &&
    !petSheltered &&
    world.activity == null &&
    !grabbing &&
    !hoverPaused;
  useEffect(() => {
    if (!canWander) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const pauseMs = () =>
      ISLAND_WORLD.wanderPauseMinMs +
      Math.random() * (ISLAND_WORLD.wanderPauseMaxMs - ISLAND_WORLD.wanderPauseMinMs);
    const leg = () => {
      if (!alive) return;
      const cur = wanderRef.current.dx;
      const target = pickIslandWanderTarget(cur);
      const ms = islandWanderLegMs(cur, target);
      wanderRef.current = { dx: target, ms };
      setWander({ dx: target, ms });
      timer = setTimeout(leg, ms + pauseMs());
    };
    timer = setTimeout(leg, pauseMs());
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [canWander]);
  // 头朝出事的方向：火山喷火（服务错误）优先于红帆（任务失败——惊讶脸已由
  // deriveIslandWorld 给出，这里补「看向船」的身体语言）。
  const petLook =
    world.volcano === "fire"
      ? " world-pet-alert"
      : world.boat?.sail === "red"
        ? " world-pet-worry"
        : "";
  // B19b 知识成长庆祝：每新增一档花位（docsPerFlower 篇文档 → 一朵花）→
  // 住民是精卫时由它自己衔石飞一趟（渲染层检测花位增量，见下方 flight）。
  const [jingweiFly, setJingweiFly] = useState(false);
  const prevFlowers = useRef<number | null>(null);
  useEffect(() => {
    const prev = prevFlowers.current;
    prevFlowers.current = world.flowers;
    if (prev == null || world.flowers <= prev) return;
    setJingweiFly(true);
    const timer = setTimeout(() => setJingweiFly(false), 3600);
    return () => clearTimeout(timer);
  }, [world.flowers]);
  const bubbleLines = speech ? splitBubbleLines(speech.text) : [];
  const bubbleW =
    bubbleLines.length > 0
      ? Math.max(
          64,
          Math.min(124, Math.max(...bubbleLines.map((l) => Array.from(l).length)) * 7.2 + 18),
        )
      : 0;
  const bubbleH = bubbleLines.length * 12 + 6;
  const bubbleOrigin = {
    x: Math.max(4, Math.min(128 - bubbleW, petAnchorX - bubbleW / 2)),
    y: 8,
    w: bubbleW,
    h: bubbleH,
  };
  const speechTailX = Math.max(
    bubbleOrigin.x + 8,
    Math.min(bubbleOrigin.x + bubbleW - 8, petAnchorX),
  );
  const sky = world.sky;
  return (
    <svg
      className={`world ${world.night ? "night" : "day"}${sky.condition ? ` wx-${sky.condition}` : ""}`}
      viewBox="0 0 132 208"
      preserveAspectRatio="none"
      style={style}
      aria-hidden="true"
    >
      {/* 天空层（B29 真实天气）：天色底由昼夜决定（solar 权威，与主题变量彻底无关）；
          天象（云/雨/雪/雾/雷）只在天气数据新鲜时渲染 —— 无数据只换天色，不假装天气。
          铺满整幅 viewBox，海湾/草坡/树/火山画在其上，天然成剪影。 */}
      <rect x={0} y={0} width={132} height={208} className="world-sky" />
      {/* 晴（白天专属太阳；夜里已有月亮+星空，不重复）。 */}
      {sky.condition === "clear" && !world.night && (
        <g className="world-sun">
          <circle cx={116} cy={14} r={10} className="world-sun-halo" />
          <circle cx={116} cy={14} r={5.5} className="world-sun-core" />
        </g>
      )}
      {/* 云：多云 1 朵 / 阴 3 朵 / 雨雪雷都带云。位置避开树冠与火山。 */}
      {(sky.condition === "partly" ||
        sky.condition === "overcast" ||
        sky.condition === "rain" ||
        sky.condition === "snow" ||
        sky.condition === "storm") && (
        <g className="world-wx-clouds">
          <ellipse cx={30} cy={16} rx={14} ry={5.5} className="world-wx-cloud c1" />
          {sky.condition !== "partly" && (
            <ellipse cx={72} cy={30} rx={16} ry={6} className="world-wx-cloud c2" />
          )}
          {(sky.condition === "overcast" || sky.condition === "storm") && (
            <ellipse cx={100} cy={12} rx={13} ry={5} className="world-wx-cloud c3" />
          )}
        </g>
      )}
      {/* 雨丝（真实天气的雨 / 雷暴）：环境层斜雨，与下载隐喻的云雨+水库互不占用。 */}
      {(sky.condition === "rain" || sky.condition === "storm") && (
        <g className="world-wx-rain">
          {Array.from({ length: 9 }, (_, i) => (
            <line
              key={i}
              x1={10 + i * 13}
              y1={34}
              x2={6 + i * 13}
              y2={46}
              className="wx-raindrop"
              style={{ animationDelay: `${(i % 3) * 0.32}s` }}
            />
          ))}
        </g>
      )}
      {/* 雷暴：雨 + 低频闪电（opacity 闪烁，不改布局）。 */}
      {sky.condition === "storm" && (
        <g className="world-wx-bolt">
          <path d="M96 20 L92 32 L98 32 L94 44" className="wx-bolt-line" />
        </g>
      )}
      {/* 雪：错相飘落。 */}
      {sky.condition === "snow" && (
        <g className="world-wx-snow">
          {[
            [14, 20],
            [42, 12],
            [66, 26],
            [90, 16],
            [26, 38],
            [78, 44],
          ].map(([cx, cy], i) => (
            <circle
              key={i}
              cx={cx}
              cy={cy}
              r={1.6}
              className="wx-snowflake"
              style={{ animationDelay: `${i * 0.55}s` }}
            />
          ))}
        </g>
      )}
      {/* 雾：两条漂移雾带。 */}
      {sky.condition === "fog" && (
        <g className="world-wx-fog">
          <rect x={0} y={30} width={132} height={9} className="wx-fog-band f1" />
          <rect x={0} y={52} width={132} height={7} className="wx-fog-band f2" />
        </g>
      )}
      {/* B11 烛龙夜间层：月亮 + 星空。night 才渲染（无状态不渲染同一条铁律）。 */}
      {world.night && (
        <g className="world-night-sky">
          <g className="world-moon">
            <circle cx={116} cy={14} r={6} fill="#F6E7B2" opacity={0.9} />
            <circle cx={113.6} cy={12.4} r={4.7} fill="oklch(0.16 0.02 250 / 0.55)" />
          </g>
          <g className="world-stars">
            <circle className="star s1" cx={24} cy={14} r={1.1} fill="#F6E7B2" />
            <circle className="star s2" cx={56} cy={28} r={0.9} fill="#F6E7B2" />
            <circle className="star s3" cx={84} cy={10} r={1.0} fill="#F6E7B2" />
            <circle className="star s4" cx={110} cy={34} r={0.8} fill="#F6E7B2" />
            <circle className="star s5" cx={40} cy={36} r={0.7} fill="#F6E7B2" />
          </g>
        </g>
      )}
      {/* 静态舞台（B17 竖排）：海湾 + 岸坡 + 树 + 火山锥。装饰常在，事件元素才动态出现。 */}
      <rect x={0} y={176} width={56} height={32} className="world-sea" />
      <path d="M0 176 Q14 173 28 176 T56 176" fill="none" className="world-wave" />
      {/* B19b 岛上神兽唯一：环境层的神兽客串（夜间海湾烛龙、礁石常驻精卫）
          已退场——世界层只渲染灵宠页选中的那一只住民，四只不会同时上岛。
          夜间氛围由月亮/星空/流星承担；知识成长由树上花位表达。 */}
      {/* B19b 衔石庆祝：知识每涨一档（docsPerFlower 篇文档 → 一朵花）→
          **住民是精卫时**由它自己从家起飞、衔石飞向树、投石、返航（3.6s）。
          住民是别的神兽时不飞——岛上任何时刻只有选中的那一只神兽。 */}
      {jingweiFly && kind === "jingwei" && (
        <g className="world-jingwei-flight">
          <ellipse
            cx={0}
            cy={0}
            rx={4.2}
            ry={3.2}
            fill="#FFFFFF"
            stroke={OUTLINE}
            strokeWidth={0.8}
          />
          <circle cx={3.5} cy={-3.5} r={2.6} fill="#F4C0D1" stroke={OUTLINE} strokeWidth={0.7} />
          <path d="M6 -3.5 L9 -2.7 L6 -1.8 Z" fill="#FAC775" />
          <path
            d="M-2 -1 Q-7 -6 -10 -3"
            stroke="#FFFFFF"
            strokeWidth={1.8}
            fill="none"
            strokeLinecap="round"
            className="flight-wing"
          />
          <circle cx={-6} cy={-2} r={1.5} fill="oklch(0.4 0.03 250)" className="flight-stone" />
        </g>
      )}
      {/* B13 昼夜生物钟：白天专属装饰（鱼跃/海鸥/蝴蝶）夜里不渲染——它们也
          睡觉；流星反过来只在夜里出现（白天看不到流星）。无状态不渲染同铁律。 */}
      {!world.night && (
        <g>
          {/* B9.6 氛围彩蛋：海湾偶尔有鱼跃出——与波浪同类的常驻装饰，不绑定业务事件。 */}
          <g className="world-fish">
            <path d="M40 194 Q45 182 50 194 Q45 188 40 194 Z" fill="var(--accent)" opacity={0.85} />
          </g>
          <path
            d="M38 193 Q45 197 52 193"
            fill="none"
            stroke="oklch(0.68 0.13 250 / 0.4)"
            strokeWidth={0.9}
            className="world-fish-splash"
          />
          {/* B9.7 氛围彩蛋：海鸥偶尔掠过左厢上空（与波浪/鱼跃同类常驻装饰）。 */}
          <g className="world-gull">
            <path
              d="M16 34 Q22 30 28 34 Q34 30 40 34"
              fill="none"
              stroke="var(--dim)"
              strokeWidth={1.5}
              strokeLinecap="round"
              opacity={0.75}
            />
          </g>
          {/* B9.7 蝴蝶绕树：低频绕树冠一圈（落在花丛上，与树/花同一家族）。 */}
          <g className="world-bfly">
            <ellipse className="bf-wing wl" cx={-2.4} cy={0} rx={2.6} ry={1.8} />
            <ellipse className="bf-wing wr" cx={2.4} cy={0} rx={2.6} ry={1.8} />
            <ellipse cx={0} cy={0.6} rx={0.9} ry={2} fill="var(--warn)" />
          </g>
        </g>
      )}
      {world.night && (
        <g>
          {/* B9.8 流星：低频划过左厢上空（一条渐隐尾迹），纯装饰不可点——夜里专属。 */}
          <g className="world-meteor">
            <path
              d="M92 6 L120 22"
              stroke="var(--warn)"
              strokeWidth={1.4}
              strokeLinecap="round"
              opacity={0.85}
            />
            <circle cx={92} cy={6} r={1.6} fill="var(--warn)" />
          </g>
        </g>
      )}
      <path
        d="M20 208 L32 180 Q56 164 80 160 Q104 157 132 163 L132 208 Z"
        className="world-ground"
      />
      <g
        className="world-hot"
        onClick={actions.openKb}
        style={{ cursor: world.flowers > 0 ? "pointer" : "default" }}
      >
        {/* B9.5 树冠摇曳：树也是活的（transform-origin 锚在树根）。 */}
        <g className="world-tree">
          <path
            d="M104 159 L104 141"
            stroke="var(--dim)"
            strokeWidth={3}
            strokeLinecap="round"
            fill="none"
          />
          <circle cx={104} cy={129} r={13} className="world-canopy" />
          <circle cx={94} cy={134} r={8.5} className="world-canopy" />
          <circle cx={114} cy={134} r={8.5} className="world-canopy" />
          {flowerSpots.slice(0, world.flowers).map(([fx, fy], i) => (
            <circle key={i} cx={fx} cy={fy} r={2.2} fill="var(--warn)" />
          ))}
        </g>
      </g>
      <path d="M114 160 L123 126 L132 160 Z" className="world-volcano" />

      {/* 火山烟（服务运行中）/ 火山红光（故障）：点火山进服务页。 */}
      {world.volcano !== "off" && (
        <g className="world-hot" onClick={actions.openServer}>
          {world.volcano === "smoke" && (
            <g>
              <circle cx={121} cy={118} r={4} className="world-smoke s1" />
              <circle cx={124} cy={112} r={3} className="world-smoke s2" />
            </g>
          )}
          {world.volcano === "fire" && (
            <g>
              <ellipse cx={123} cy={126} rx={8} ry={3.2} className="world-glow" />
              <circle cx={121} cy={118} r={3.4} className="world-smoke s1" fill="var(--err)" />
            </g>
          )}
        </g>
      )}

      {/* 帆船：蓝帆运行 / 绿帆回港 / 红旗失败；点船直达会话。 */}
      {world.boat && (
        <g className="world-boat">
          <g className="world-hot" onClick={() => actions.openAgent()}>
            <path d="M24 176 L54 176 L48 184 L30 184 Z" className="world-hull" />
            <path d="M39 176 L39 156" stroke={OUTLINE} strokeWidth={1.4} strokeLinecap="round" />
            <path
              d={
                world.boat.sail === "red"
                  ? "M39 158 L50 172 L39 172 Z"
                  : "M39 158 L51 172 L39 172 Z"
              }
              fill={sailColor}
            />
            {world.boat.sail === "red" && (
              <path d="M39 154 L46 156.5 L39 159 Z" fill="var(--err)" />
            )}
          </g>
        </g>
      )}

      {/* 云雨 + 水库：下载中才出现；点云进模型下载页。 */}
      {world.rain && (
        <g>
          <g className="world-hot" onClick={actions.openModels}>
            <ellipse cx={34} cy={26} rx={18} ry={7} className="world-cloud" />
            <ellipse cx={23} cy={31} rx={11} ry={6} className="world-cloud" />
            <ellipse cx={45} cy={31} rx={11} ry={6} className="world-cloud" />
          </g>
          {Array.from({ length: 5 }, (_, i) => (
            <line
              key={i}
              x1={20 + i * 7}
              y1={40}
              x2={20 + i * 7}
              y2={46}
              className={`world-drop d${i}`}
            />
          ))}
          <rect x={6} y={166} width={24} height={10} rx={2} className="world-basin" />
          {reservoir != null && (
            <rect
              x={8}
              y={176 - (8 * reservoir) / 100}
              width={20}
              height={(8 * reservoir) / 100}
              rx={1}
              className="world-water"
            />
          )}
          {reservoir == null && (
            <rect
              x={8}
              y={171}
              width={20}
              height={4}
              rx={1}
              className="world-water indeterminate"
            />
          )}
        </g>
      )}

      {/* 纸飞机信使（待授权）：点它跳到岛上的授权页；卡片仍保持严肃样式。 */}
      {world.plane && (
        <g className="world-hot world-plane" onClick={actions.openPermissionPage}>
          <path d="M84 56 L100 61 L87 66 Z" fill="#FFFFFF" opacity={0.92} />
          <path d="M87 66 L100 61 L93 69 Z" fill="var(--dim)" opacity={0.7} />
          <path
            d="M74 62 L82 60"
            stroke="var(--dim)"
            strokeWidth={1}
            strokeDasharray="2 3"
            fill="none"
            opacity={0.6}
          />
        </g>
      )}

      {/* 萤火虫（空闲卸载后）：只飘在草坡树附近。 */}
      {world.fireflies && (
        <g>
          <circle cx={58} cy={120} r={1.6} fill="var(--warn)" className="world-firefly f1" />
          <circle cx={72} cy={112} r={1.4} fill="var(--warn)" className="world-firefly f2" />
          <circle cx={80} cy={124} r={1.5} fill="var(--warn)" className="world-firefly f3" />
          <circle cx={96} cy={118} r={1.4} fill="var(--warn)" className="world-firefly f4" />
        </g>
      )}

      {/* 皮影戏（B7）：宠物在家的实时表演 —— 道具按真实工具事件出现/消失。 */}
      <ShadowPlayProps activity={world.activity} />

      {/* 岛上住民：种类由灵宠设置决定（B19）。表情由 deriveIslandWorld 推导，
          不发明情绪；按住它往岛外拖 → 召出桌面跟身宠白泽（B6）；离家画空窝。
          B9 动作：尾巴常驻轻摆；回合完成（happy）原地蹦一下。
          B18 造型对齐概念图（新建文件夹/*-concept.png）。
          B33 草坡溜达：光标一碰住民（mouseenter）立即冻住（触碰就不动，
          长按拖出才稳），移开恢复；位移在内层 <g>，不抢外层避雨 transform。 */}
      {world.pet != null ? (
        <g
          className={`world-hot world-pet world-pet-grab${petSheltered ? " world-pet-shelter" : ""}${grabbing ? " world-pet-grabbing" : ""}`}
          onMouseEnter={pauseWander}
          onMouseDown={(e) => {
            // 拖出不是「点岛回主窗」：截断冒泡，防止 header 的 openMain 被顺带触发。
            e.stopPropagation();
            e.preventDefault();
            // B22 长按起拖：按住 PET_LONG_PRESS_MS 才召出（松手取消见上方
            // window 级监听）。与桌面跟身宠「左键长按拖拽，松手放下」同规则。
            if (grabTimer.current) return;
            setGrabbing(true);
            grabTimer.current = setTimeout(() => {
              grabTimer.current = null;
              setGrabbing(false);
              actions.dragOutPet();
            }, PET_LONG_PRESS_MS);
          }}
        >
          {/* B33 溜达层：translateX 挂这一层（transition 按步长线性走），
              冻结时 ms=0 原地吸停；住民与金星都随之平移。 */}
          <g
            ref={wanderGRef}
            style={{
              transform: `translateX(${wander.dx}px)`,
              transition: wander.ms > 0 ? `transform ${wander.ms}ms linear` : "none",
            }}
          >
            {/* B19 住民按灵宠种类渲染（B28 概念图抠图精灵，与桌面宠同形象）。
                父级 <g> 的避雨位移/hop/长按抓取变换对所有住民生效。 */}
            {kind === "jingwei" ? (
              <JingweiResident pet={world.pet} look={petLook} />
            ) : kind === "kunpeng" ? (
              <KunpengResident pet={world.pet} look={petLook} />
            ) : kind === "zhulong" ? (
              <ZhulongResident pet={world.pet} look={petLook} />
            ) : (
              <BaizeResident pet={world.pet} look={petLook} />
            )}
            {/* B9.5 回合完成的金星：只在 happy 蹦跳时闪两下，与 hop 同节奏。 */}
            {world.pet === "happy" && (
              <g className="world-pet-spark">
                <path
                  d="M44 117 L46.4 123 L52 125 L46.4 127 L44 133 L41.6 127 L36 125 L41.6 123 Z"
                  fill="var(--warn)"
                />
                <path
                  d="M79 109 L80.9 113.5 L85 115 L80.9 116.5 L79 121 L77.1 116.5 L73 115 L77.1 113.5 Z"
                  fill="var(--warn)"
                  opacity={0.8}
                />
              </g>
            )}
          </g>
        </g>
      ) : (
        /* 空窝：家门口的草窝 + 留白（B17 跟随白泽住进左厢草坡）。
           纯状态展示（宠物在哪、何时回家由宠物窗与自动奔回负责），
           不加点击——避免「点了没反应」的静默失望。 */
        <g className="world-nest">
          <ellipse cx={64} cy={165} rx={18} ry={7} fill="var(--accent)" opacity={0.22} />
          <ellipse cx={64} cy={163} rx={13} ry={5} fill="var(--accent)" opacity={0.3} />
          <ellipse cx={64} cy={165} rx={8} ry={3} fill="#000000" opacity={0.4} />
          <text x={64} y={147} textAnchor="middle" fontSize={9} fill="currentColor" opacity={0.45}>
            ?
          </text>
        </g>
      )}

      {/* B8：白泽开口的气泡（宠物在家时）。压在白泽头顶，最多两行，
          音频是否播响不影响气泡；纯 SVG 显隐，不碰窗口节奏。 */}
      {speech && (
        <g className="world-bubble">
          <rect
            x={bubbleOrigin.x}
            y={bubbleOrigin.y}
            width={bubbleOrigin.w}
            height={bubbleOrigin.h}
            rx={7}
            fill="#FFFFFF"
            stroke={OUTLINE}
            strokeWidth={0.9}
            opacity={0.96}
          />
          <path
            d={`M${speechTailX - 5} ${bubbleOrigin.y + bubbleOrigin.h} L${speechTailX} ${bubbleOrigin.y + bubbleOrigin.h + 6} L${speechTailX + 5} ${bubbleOrigin.y + bubbleOrigin.h} Z`}
            fill="#FFFFFF"
            stroke={OUTLINE}
            strokeWidth={0.9}
          />
          {bubbleLines.map((line, i) => (
            <text
              key={i}
              x={bubbleOrigin.x + bubbleOrigin.w / 2}
              y={bubbleOrigin.y + 12 + i * 10}
              textAnchor="middle"
              fontSize={8.5}
              fill="#12233B"
            >
              {line}
            </text>
          ))}
        </g>
      )}
    </svg>
  );
}

/**
 * 收起态缩微剪影（168×32 的底部 10px 条）：
 * 海线常在（岛的地基），小船/火山/云只在对应事件存在时出现（无事件不渲染）。
 * pointer-events: none —— 收起态整条是「点岛回主窗」的热区，不拆分。
 */
export function IslandHeaderScene({ world, open }: { world: IslandWorldState; open: boolean }) {
  if (open) return null;
  const sailColor =
    world.boat?.sail === "green"
      ? "var(--ok)"
      : world.boat?.sail === "red"
        ? "var(--err)"
        : "var(--accent)";
  return (
    <svg
      className={`header-scene${world.night ? " night" : ""}`}
      viewBox="0 0 168 12"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {/* B12 收起态夜间层：天黑时收起条也换景——小月牙 + 波浪调暗（与展开态
          同一 night 推导、同一份真实日出/日落；与桌宠 TTS 22–08 已解耦）。
          PetHeadMini 的睡脸已由表情兜底生效。 */}
      {world.night && (
        <path
          d="M160 3 A2.2 2.2 0 1 1 158.5 0.4 A1.8 1.8 0 1 0 160 3 Z"
          fill="#F6E7B2"
          opacity={0.85}
          className="header-moon"
        />
      )}
      {/* B29 真实天气：晴的白天给个小太阳（与展开态同一 sky 推导；夜里不画，月牙在）。 */}
      {!world.night && world.sky.condition === "clear" && (
        <g className="header-sun">
          <circle cx={160} cy={3} r={4.4} className="header-sun-halo" />
          <circle cx={160} cy={3} r={2.4} className="header-sun-core" />
        </g>
      )}
      <path
        d="M0 9 Q21 7 42 9 T84 9 T126 9 T168 9"
        fill="none"
        className="world-wave"
        opacity={0.5}
      />
      {world.boat && (
        <g className="world-boat">
          <path d="M26 8 L38 8 L35.5 11 L28.5 11 Z" className="world-hull" />
          <path d="M32 8 L32 1.5" stroke={OUTLINE} strokeWidth={0.9} strokeLinecap="round" />
          <path d="M32 2 L37 7 L32 7 Z" fill={sailColor} />
        </g>
      )}
      {world.volcano !== "off" && (
        <g>
          <path d="M144 11 L150 2 L156 11 Z" className="world-volcano" />
          {world.volcano === "smoke" && (
            <circle cx={150} cy={1} r={1.8} className="world-smoke s1" />
          )}
          {world.volcano === "fire" && (
            <circle cx={150} cy={2} r={1.8} fill="var(--err)" className="world-glow" />
          )}
        </g>
      )}
      {world.rain && (
        <g>
          <ellipse cx={116} cy={4} rx={7} ry={2.6} className="world-cloud" />
          <line x1={113} y1={6.5} x2={113} y2={9} className="world-drop d0" />
          <line x1={119} y1={6.5} x2={119} y2={9} className="world-drop d1" />
        </g>
      )}
    </svg>
  );
}
