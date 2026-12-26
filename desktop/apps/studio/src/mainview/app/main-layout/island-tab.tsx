import { useMutation, useQuery } from "@tanstack/react-query";
import { PanelTopIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Input } from "@ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import { Switch } from "@ui/switch";
import { useT } from "@stores/ui-lang";
import { ISLAND_DOCKS, type IslandWidgetKey } from "@/shared/island";
import { PET_KINDS, normalizePetKind } from "@/shared/pet";

import { PageHeader, SettingsSection, SettingRow } from "./setting-ui";

const WIDGET_ROWS: {
  key: IslandWidgetKey;
  setting: string;
  labelKey: string;
  descKey: string;
}[] = [
  {
    key: "agent",
    setting: "ISLAND_WIDGET_AGENT",
    labelKey: "settings.island.widget.agent",
    descKey: "settings.island.widget.agentDesc",
  },
  {
    key: "permission",
    setting: "ISLAND_WIDGET_PERMISSION",
    labelKey: "settings.island.widget.permission",
    descKey: "settings.island.widget.permissionDesc",
  },
  {
    key: "mail",
    setting: "ISLAND_WIDGET_MAIL",
    labelKey: "settings.island.widget.mail",
    descKey: "settings.island.widget.mailDesc",
  },
  {
    key: "hitl",
    setting: "ISLAND_WIDGET_HITL",
    labelKey: "settings.island.widget.hitl",
    descKey: "settings.island.widget.hitlDesc",
  },
  {
    key: "server",
    setting: "ISLAND_WIDGET_SERVER",
    labelKey: "settings.island.widget.server",
    descKey: "settings.island.widget.serverDesc",
  },
  {
    key: "downloads",
    setting: "ISLAND_WIDGET_DOWNLOADS",
    labelKey: "settings.island.widget.downloads",
    descKey: "settings.island.widget.downloadsDesc",
  },
  {
    key: "tasks",
    setting: "ISLAND_WIDGET_TASKS",
    labelKey: "settings.island.widget.tasks",
    descKey: "settings.island.widget.tasksDesc",
  },
  {
    key: "notifications",
    setting: "ISLAND_WIDGET_NOTIFICATIONS",
    labelKey: "settings.island.widget.notifications",
    descKey: "settings.island.widget.notificationsDesc",
  },
];

/**
 * 设置 → 偏好 → 灵动岛。
 *
 * 每次改动立即写回设置（主进程收到 `ISLAND_*` 会重算窗口：总开关关 = 销毁、
 * 开 = 创建）。这样用户拨开关就能立刻看到岛出现 / 消失，不必再点保存。
 */
export function IslandTab({
  form,
  updateField,
}: {
  form: Record<string, string>;
  updateField: (key: string, value: string) => void;
}) {
  const t = useT();

  const saveMutation = useMutation({
    mutationFn: (settings: Record<string, string>) => rpcClient.updateSettings({ settings }),
  });

  const apply = (key: string, value: string) => {
    updateField(key, value);
    saveMutation.mutate({ [key]: value });
  };

  const displaysQuery = useQuery({
    queryKey: ["island-displays"],
    queryFn: () => rpcClient.getIslandDisplays(),
    staleTime: 30_000,
  });

  const enabled = form.ISLAND_ENABLED === "1";
  // B19b 岛上住民：选择入口在设置页（不在岛上），走专用 RPC 避开
  // updateSettings 的 applyIslandSettings 重评（B15 drag_end 误销毁同根因）。
  const petKind = normalizePetKind(form.ISLAND_PET_KIND);
  const displayId = form.ISLAND_DISPLAY_ID ?? "";
  const dock = form.ISLAND_DOCK ?? "top";
  const offset = form.ISLAND_OFFSET_PCT ?? "0";
  // 缺行（老库）按默认开启：全屏自动收起是既定行为，不是新增的可选项。
  const hideFullscreen = (form.ISLAND_HIDE_FULLSCREEN ?? "1") === "1";
  const displays = displaysQuery.data?.displays ?? [];

  return (
    <div className="flex flex-col gap-4">
      <PageHeader title={t("settings.island.title")} description={t("settings.island.desc")} />

      <SettingsSection>
        <SettingRow
          title={
            <span className="flex items-center gap-2">
              <PanelTopIcon className="size-4" />
              {t("settings.island.enable")}
            </span>
          }
          description={t("settings.island.enableDesc")}
        >
          <Switch
            checked={enabled}
            onCheckedChange={(next) => apply("ISLAND_ENABLED", next ? "1" : "0")}
          />
        </SettingRow>
      </SettingsSection>

      {/* B19b 岛上住民：四选一（白泽/精卫/鲲鹏/烛龙）。切换走专用 RPC，
          主进程写 ISLAND_PET_KIND + 立即重推岛快照，左厢住民与迷你头跟随。 */}
      <SettingsSection>
        <SettingRow title={t("settings.island.pet")} description={t("settings.island.petDesc")}>
          <Select
            value={petKind}
            onValueChange={(value) => {
              updateField("ISLAND_PET_KIND", value);
              void rpcClient.setIslandPetKind({ kind: value }).catch(() => {});
            }}
          >
            <SelectTrigger className="h-8 w-56 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {PET_KINDS.map((kind) => (
                <SelectItem key={kind} value={kind}>
                  {t(`island.pets.${kind}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </SettingRow>
      </SettingsSection>

      {/* B29 真实天气：岛上天空跟随现实天气与昼夜。关闭 = 主进程不发任何天气请求。 */}
      <SettingsSection>
        <SettingRow
          title={t("settings.island.weather")}
          description={t("settings.island.weatherDesc")}
        >
          <Switch
            checked={form.ISLAND_WEATHER !== "0"}
            onCheckedChange={(next) => apply("ISLAND_WEATHER", next ? "1" : "0")}
          />
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.island.widgets")}
        description={t("settings.island.widgetsDesc")}
      >
        {WIDGET_ROWS.map((row) => (
          <SettingRow key={row.key} title={t(row.labelKey)} description={t(row.descKey)}>
            <Switch
              checked={form[row.setting] !== "0"}
              onCheckedChange={(next) => apply(row.setting, next ? "1" : "0")}
            />
          </SettingRow>
        ))}
      </SettingsSection>

      <SettingsSection>
        <SettingRow
          title={t("settings.island.hideFullscreen")}
          description={t("settings.island.hideFullscreenDesc")}
        >
          <Switch
            checked={hideFullscreen}
            onCheckedChange={(next) => apply("ISLAND_HIDE_FULLSCREEN", next ? "1" : "0")}
          />
        </SettingRow>
      </SettingsSection>

      <SettingsSection
        title={t("settings.island.position")}
        description={t("settings.island.positionDesc")}
      >
        <SettingRow
          title={t("settings.island.display")}
          description={t("settings.island.displayDesc")}
        >
          <Select
            // Radix 不允许空字符串作为 item 值，用 "primary" 哨兵，落库仍为空串。
            value={displayId === "" ? "primary" : displayId}
            onValueChange={(value) => apply("ISLAND_DISPLAY_ID", value === "primary" ? "" : value)}
          >
            <SelectTrigger className="h-8 w-56 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="primary">{t("settings.island.display.primary")}</SelectItem>
              {displays.map((display, index) => (
                <SelectItem key={display.id} value={String(display.id)}>
                  {`${
                    display.isPrimary
                      ? t("settings.island.display.primaryTag")
                      : t("settings.island.display.other", { index: String(index + 1) })
                  } · ${display.label}`}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </SettingRow>

        <SettingRow title={t("settings.island.dock")} description={t("settings.island.dockDesc")}>
          <Select value={dock} onValueChange={(value) => apply("ISLAND_DOCK", value)}>
            <SelectTrigger className="h-8 w-40 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {ISLAND_DOCKS.map((option) => (
                <SelectItem key={option} value={option}>
                  {t(`settings.island.dock.${option}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </SettingRow>

        <SettingRow
          title={t("settings.island.offset")}
          description={t("settings.island.offsetDesc")}
        >
          <div className="flex items-center gap-1">
            <Input
              type="number"
              step={1}
              min={-50}
              max={50}
              className="h-8 w-20 text-xs"
              value={offset}
              onChange={(event) => updateField("ISLAND_OFFSET_PCT", event.target.value)}
              onBlur={(event) => {
                const value = Number(event.target.value);
                // 百分比相对工作区：超出 ±50% 会把岛顶出屏幕，落库前先钳住。
                const clamped = Number.isFinite(value)
                  ? Math.min(Math.max(Math.round(value), -50), 50)
                  : 0;
                apply("ISLAND_OFFSET_PCT", String(clamped));
              }}
            />
            <span className="text-xs text-muted-foreground">%</span>
          </div>
        </SettingRow>
      </SettingsSection>
    </div>
  );
}
