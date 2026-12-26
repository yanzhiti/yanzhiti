import { Dropdown } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { Button, type MenuProps } from "@/components/ui";
import { languageApi } from "../../api/modules/language";
import { ensureLocale } from "../../i18n";
import styles from "./index.module.less";
import { Languages } from "lucide-react";

interface LanguageConfig {
  key: string;
  label: string;
  icon: React.ReactElement;
}

const LANGUAGE_LIST: LanguageConfig[] = [
  { key: "en", label: "English", icon: <Languages /> },
  { key: "zh", label: "简体中文", icon: <Languages /> },
  { key: "ru", label: "Русский", icon: <Languages /> },
];

const KNOWN_LANG_KEYS = new Set(LANGUAGE_LIST.map((lang) => lang.key));

export default function LanguageSwitcher() {
  const { i18n } = useTranslation();

  const currentLanguage = i18n.resolvedLanguage || i18n.language;
  const currentLangKey = KNOWN_LANG_KEYS.has(currentLanguage)
    ? currentLanguage
    : currentLanguage.split("-")[0];

  const changeLanguage = (lang: string) => {
    // 文案按需装载：先补载目标语言再切换，避免短暂显示原始 key
    void ensureLocale(lang).then(() => i18n.changeLanguage(lang));
    localStorage.setItem("language", lang);
    languageApi
      .updateLanguage(lang)
      .catch((err: any) =>
        console.error("Failed to save language preference:", err),
      );
  };

  const items: MenuProps["items"] = LANGUAGE_LIST.map(({ key, label }) => ({
    key,
    label,
    onClick: () => changeLanguage(key),
  }));

  const iconMap: Record<string, React.ReactElement> = Object.fromEntries(
    LANGUAGE_LIST.map(({ key, icon }) => [key, icon]),
  );

  return (
    <Dropdown
      menu={{ items, selectedKeys: [currentLangKey] }}
      placement="bottomRight"
      classNames={{ root: styles.languageDropdown }}
    >
      <Button icon={iconMap[currentLangKey]} type="text" />
    </Dropdown>
  );
}