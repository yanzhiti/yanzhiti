import { Alert, Button, Space } from "@/components/ui";
import { useBackendHealthStore } from "@/api/backendHealth";
import { useTranslation } from "react-i18next";

/**
 * 后端失联全局告警条。
 *
 * 当后端健康状态为 offline 时，在所有页面顶部固定显示一条告警，
 * 提供"重试"按钮手动触发健康检查。后端恢复（健康检查转 online）后
 * 告警自动消失，无需刷新页面。
 *
 * 解决"后端 8665 不在线时前端白屏/各页面各自报错、用户不知如何解决"的体验问题。
 */
export default function BackendOfflineBanner() {
  const { t } = useTranslation();
  const { status, lastError, retryNow } = useBackendHealthStore();

  if (status !== "offline") return null;

  return (
    <div
      style={{
        position: "fixed",
        top: 0,
        left: 0,
        right: 0,
        zIndex: 9999,
        padding: "0 16px",
      }}
    >
      <Alert
        type="warning"
        showIcon
        message={t("backend.offline.message", {
          defaultValue: "后端服务连接失败，部分功能暂不可用",
        })}
        description={
          <Space direction="vertical" size={2} style={{ width: "100%" }}>
            <span style={{ fontSize: 12, color: "inherit", opacity: 0.85 }}>
              {lastError || t("backend.offline.hint", {
                defaultValue: "请确认后端服务已启动，或检查访问端口是否正确",
              })}
            </span>
            <Button size="small" onClick={() => retryNow()}>
              {t("backend.offline.retry", { defaultValue: "重试连接" })}
            </Button>
          </Space>
        }
        style={{ marginTop: 8 }}
      />
    </div>
  );
}
