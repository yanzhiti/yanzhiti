import type { ReactNode } from "react";
import {
  BlocksIcon,
  BuildingIcon,
  FolderTreeIcon,
  GitBranchIcon,
  LayersIcon,
  ShoppingBagIcon,
  WrenchIcon,
} from "lucide-react";

import type { SkillsSection } from "@stores/skills";

/**
 * 技能管理的分区定义。知识应用的侧栏与智能体里的技能子视图共用这一份，
 * 避免新增分区时只改了一处，两个入口的内容对不上。
 */
export const SKILL_SECTIONS: {
  key: SkillsSection;
  labelKey: string;
  icon: ReactNode;
}[] = [
  { key: "market", labelKey: "skills.nav.market", icon: <ShoppingBagIcon className="size-4" /> },
  { key: "my", labelKey: "skills.nav.my", icon: <BlocksIcon className="size-4" /> },
  { key: "presets", labelKey: "skills.nav.presets", icon: <LayersIcon className="size-4" /> },
  {
    key: "projects",
    labelKey: "skills.nav.projects",
    icon: <FolderTreeIcon className="size-4" />,
  },
  { key: "tools", labelKey: "skills.nav.tools", icon: <WrenchIcon className="size-4" /> },
  { key: "backup", labelKey: "skills.nav.backup", icon: <GitBranchIcon className="size-4" /> },
  {
    key: "org",
    labelKey: "skills.orgLibrary",
    icon: <BuildingIcon className="size-4" />,
  },
];
