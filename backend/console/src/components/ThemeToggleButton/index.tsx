import { Dropdown, Button, type MenuProps } from "@/components/ui";
import { Moon, Sun, Monitor } from "lucide-react";
import { useTheme, type ThemeMode } from "../../contexts/ThemeContext";
import { useTranslation } from "react-i18next";
import type { ReactNode } from "react";
import styles from "./index.module.less";

const ICONS: Record<ThemeMode, ReactNode> = {
  light: <Sun />,
  dark: <Moon />,
  system: <Monitor />,
};

export default function ThemeToggleButton() {
  const { themeMode, isDark, setThemeMode } = useTheme();
  const { t } = useTranslation();

  const items: MenuProps["items"] = [
    {
      key: "light",
      label: t("theme.light"),
      onClick: () => setThemeMode("light"),
    },
    {
      key: "dark",
      label: t("theme.dark"),
      onClick: () => setThemeMode("dark"),
    },
    {
      key: "system",
      label: t("theme.system"),
      onClick: () => setThemeMode("system"),
    },
  ];

  const icon =
    themeMode === "system" ? ICONS.system : ICONS[isDark ? "dark" : "light"];

  const themeTooltip =
    themeMode === "system"
      ? t("theme.system")
      : isDark
        ? t("theme.dark")
        : t("theme.light");

  return (
    <Dropdown
      menu={{ items, selectedKeys: [themeMode] }}
      placement="bottomRight"
      trigger={["click"]}
      className={styles.themeDropdown}
    >
      <Button
        className={styles.toggleBtn}
        type="text"
        icon={icon}
        tooltip={themeTooltip}
        aria-label={t("theme.title", "主题")}
      />
    </Dropdown>
  );
}
