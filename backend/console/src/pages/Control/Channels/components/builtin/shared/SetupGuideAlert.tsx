import { Alert, ConfigProvider } from "@/components/ui";

interface SetupGuideAlertProps {
  type?: "info" | "warning";
  message: string;
  description?: string;
}

export function SetupGuideAlert({
  type = "info",
  message,
  description,
}: SetupGuideAlertProps) {
  return (
    <ConfigProvider prefixCls="ant">
      <Alert
        type={type}
        showIcon
        message={message}
        description={description}
        style={{ marginBottom: 16 }}
      />
    </ConfigProvider>
  );
}
