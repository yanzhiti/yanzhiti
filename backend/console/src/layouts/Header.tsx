import { Layout, Space, Button, Tooltip } from "@/components/ui";
import { useNavigate } from "react-router-dom";
import { SparkMcpMcpLine } from "@/components/ui/spark-icons";
import LanguageSwitcher from "../components/LanguageSwitcher/index";
import ThemeToggleButton from "../components/ThemeToggleButton";
import AgentSelector from "../components/AgentSelector";
import WorkspaceFileButton from "../components/WorkspaceFileButton";
import WeChatBindButton from "../components/WeChatBindButton";
import AndroidBindButton from "../components/AndroidBindButton";
import { DesktopSettingsButton } from "../components/DesktopSettingsDrawer";
import RsiControlButton from "../components/RsiControlButton";
import { useTheme } from "../contexts/ThemeContext";
import { useTranslation } from "react-i18next";
import styles from "./index.module.less";

const { Header: AntHeader } = Layout;

export default function Header() {
  const { isDark } = useTheme();
  const { t } = useTranslation();
  const navigate = useNavigate();

  const handleLogoClick = () => {
    navigate("/");
  };

  const handleLogoKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      navigate("/");
    }
  };

  return (
    <AntHeader className={styles.header}>
      <div className={styles.logoWrapper}>
        <img
          src={isDark ? "/logo-dark.svg" : "/logo-light.svg"}
          alt="衍智体"
          className={styles.logoImg}
          role="link"
          tabIndex={0}
          onClick={handleLogoClick}
          onKeyDown={handleLogoKeyDown}
        />
      </div>
      <div className={styles.headerAgentSelector}>
        <AgentSelector />
      </div>
      <Space size="middle">
        <RsiControlButton />
        <WorkspaceFileButton />
        <WeChatBindButton />
        <AndroidBindButton />
        <Tooltip title={t("nav.mcp")}>
          <Button
            className={styles.headerBtn}
            type="text"
            icon={<SparkMcpMcpLine />}
            onClick={() => navigate("/mcp")}
            aria-label={t("nav.mcp")}
          />
        </Tooltip>
        <DesktopSettingsButton />
        <LanguageSwitcher />
        <ThemeToggleButton />
      </Space>
    </AntHeader>
  );
}
