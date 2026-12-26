// Skills 侧边栏：七区导航（市场 / 我的技能 / 场景 / 项目 / 工具 / Git 备份 / 组织技能库）。
// 与 PromptSidebar 同构：在 AppSidebar 框架内只渲染 SidebarGroup（不嵌套 SidebarRoot）。
import { useQuery } from "@tanstack/react-query";

import { rpcClient } from "@lib/rpc";
import {
  SidebarGroup,
  SidebarGroupContent,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@ui/sidebar";
import { useSkillsStore } from "@stores/skills";
import { useT } from "@stores/ui-lang";
import { SKILL_SECTIONS } from "./sections";

export function SkillsSidebar() {
  const t = useT();
  const section = useSkillsStore((s) => s.section);
  const setSection = useSkillsStore((s) => s.setSection);

  const { data: skillsData } = useQuery({
    queryKey: ["skills"],
    queryFn: () => rpcClient.skillsList(undefined),
  });
  const { data: toolsData } = useQuery({
    queryKey: ["skills-tools"],
    queryFn: () => rpcClient.skillsGetTools(undefined),
  });

  const skillCount = skillsData?.skills.length ?? 0;
  const enabledTools = (toolsData?.tools ?? []).filter((x) => x.enabled && x.installed).length;

  return (
    <SidebarGroup className="min-h-0 flex-1">
      {/* 中央库概览（极简一行，路径在 tooltip） */}
      <SidebarMenu className="mb-1 px-2">
        <span
          className="block truncate text-[11px] text-muted-foreground"
          title={t("skills.centralPath")}
        >
          {skillCount} {t("skills.unit.skills")} · {enabledTools} {t("skills.unit.tools")}
        </span>
      </SidebarMenu>

      <SidebarGroupContent>
        <SidebarMenu>
          {SKILL_SECTIONS.map((item) => (
            <SidebarMenuItem key={item.key}>
              <SidebarMenuButton
                isActive={section === item.key}
                tooltip={t(item.labelKey)}
                onClick={() => setSection(item.key)}
              >
                {item.icon}
                <span>{t(item.labelKey)}</span>
              </SidebarMenuButton>
            </SidebarMenuItem>
          ))}
        </SidebarMenu>
      </SidebarGroupContent>
    </SidebarGroup>
  );
}
