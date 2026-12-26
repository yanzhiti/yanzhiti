import { useState, useEffect, useCallback } from "react";
import { Drawer, Switch, Button, Space, Typography, Divider, message } from "@/components/ui";
import {
  ReloadOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  SyncOutlined,
} from "@/components/ui/icons";
import { SparkSettingsLine } from "@/components/ui/spark-icons";
import { isTauriRuntime, restartBackend } from "../../tauri/backendRuntime";
import { useTranslation } from "react-i18next";
import LocalModelSettings from "./LocalModelSettings";

const { Text, Paragraph } = Typography;

interface DesktopSettingsDrawerProps {
  open: boolean;
  onClose: () => void;
}

export default function DesktopSettingsDrawer({
  open,
  onClose,
}: DesktopSettingsDrawerProps) {
  const [autostartEnabled, setAutostartEnabled] = useState(false);
  const [autostartLoading, setAutostartLoading] = useState(false);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [backendPort, setBackendPort] = useState<number | null>(null);

  const isTauri = isTauriRuntime();

  // Load autostart state
  useEffect(() => {
    if (!open || !isTauri) return;
    (async () => {
      try {
        const isEnabled = await import(
          "@tauri-apps/plugin-autostart"
        ).then((m) => m.isEnabled());
        setAutostartEnabled(isEnabled);
      } catch {
        // Plugin not available, ignore
      }
    })();
  }, [open, isTauri]);

  // Load backend port
  useEffect(() => {
    if (!open || !isTauri) return;
    (async () => {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        const port = await invoke<number | null>("backend_port");
        setBackendPort(port);
      } catch {
        // ignore
      }
    })();
  }, [open, isTauri]);

  const toggleAutostart = useCallback(
    async (enabled: boolean) => {
      if (!isTauri) return;
      setAutostartLoading(true);
      try {
        const autostart = await import("@tauri-apps/plugin-autostart");
        if (enabled) {
          await autostart.enable();
        } else {
          await autostart.disable();
        }
        setAutostartEnabled(enabled);
        message.success(enabled ? "已开启开机自启" : "已关闭开机自启");
      } catch (err) {
        message.error(`设置失败: ${err}`);
      } finally {
        setAutostartLoading(false);
      }
    },
    [isTauri],
  );

  const checkForUpdates = useCallback(async () => {
    if (!isTauri) return;
    setCheckingUpdate(true);
    try {
      const { check } = await import("@tauri-apps/plugin-updater");
      const update = await check();
      if (update) {
        message.info(`发现新版本: ${update.version}`);
      } else {
        message.success("当前已是最新版本");
      }
    } catch (err) {
      message.error(`检查更新失败: ${err}`);
    } finally {
      setCheckingUpdate(false);
    }
  }, [isTauri]);

  const handleRestart = useCallback(async () => {
    if (!isTauri) return;
    setRestarting(true);
    try {
      await restartBackend();
      message.success("后端已重启");
      // Refresh port after restart
      setTimeout(async () => {
        try {
          const { invoke } = await import("@tauri-apps/api/core");
          const port = await invoke<number | null>("backend_port");
          setBackendPort(port);
        } catch {
          // ignore
        }
        setRestarting(false);
      }, 3000);
    } catch (err) {
      message.error(`重启失败: ${err}`);
      setRestarting(false);
    }
  }, [isTauri]);

  if (!isTauri) return null;

  return (
    <Drawer
      title="桌面设置"
      placement="right"
      onClose={onClose}
      open={open}
      width={360}
    >
      {/* Backend Status */}
      <div style={{ marginBottom: 24 }}>
        <Text strong>后端状态</Text>
        <div style={{ marginTop: 8 }}>
          <Space>
            {backendPort ? (
              <>
                <CheckCircleOutlined style={{ color: "#52c41a" }} />
                <Text>运行中</Text>
                <Text type="secondary">端口: {backendPort}</Text>
              </>
            ) : (
              <>
                <CloseCircleOutlined style={{ color: "#ff4d4f" }} />
                <Text>未启动</Text>
              </>
            )}
          </Space>
        </div>
        <Button
          icon={<ReloadOutlined />}
          onClick={handleRestart}
          loading={restarting}
          style={{ marginTop: 8 }}
          size="small"
        >
          重启后端
        </Button>
      </div>

      <Divider />

      {/* Auto-start */}
      <div style={{ marginBottom: 24 }}>
        <Text strong>开机自启动</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 8px" }}>
          系统启动时自动运行衍智体
        </Paragraph>
        <Switch
          checked={autostartEnabled}
          onChange={toggleAutostart}
          loading={autostartLoading}
        />
      </div>

      <Divider />

      {/* Update Check */}
      <div style={{ marginBottom: 24 }}>
        <Text strong>软件更新</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 8px" }}>
          检查是否有新版本可用
        </Paragraph>
        <Button
          icon={<SyncOutlined spin={checkingUpdate} />}
          onClick={checkForUpdates}
          loading={checkingUpdate}
          size="small"
        >
          检查更新
        </Button>
      </div>

      <Divider />

      {/* Local Model Settings */}
      <div style={{ marginBottom: 24 }}>
        <Text strong>本地模型设置</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, margin: "4px 0 12px" }}>
          配置 llama.cpp 推理参数
        </Paragraph>
        <LocalModelSettings />
      </div>
    </Drawer>
  );
}

/**
 * Button to open the DesktopSettingsDrawer.
 * Only renders in Tauri runtime.
 */
export function DesktopSettingsButton() {
  const [open, setOpen] = useState(false);
  const isTauri = isTauriRuntime();
  const { t } = useTranslation();

  if (!isTauri) return null;

  return (
    <>
      <button
        aria-label={t("desktop.settings.title", "设置")}
        onClick={() => setOpen(true)}
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          background: "transparent",
          border: "none",
          padding: 4,
          margin: 0,
          cursor: "pointer",
          color: "var(--colorText, rgba(0,0,0,0.88))",
          fontSize: 18,
        }}
        type="button"
      >
        <SparkSettingsLine size={18} />
      </button>
      <DesktopSettingsDrawer open={open} onClose={() => setOpen(false)} />
    </>
  );
}
