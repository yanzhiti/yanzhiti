import { Form, Input } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { SetupGuideAlert } from "./shared/SetupGuideAlert";
import type { ProviderFieldsProps } from "./types";

export function XiaoyiFields(_: ProviderFieldsProps) {
  const { t } = useTranslation();
  return (
    <>
      <SetupGuideAlert
        type="info"
        message={t("channels.xiaoyiSetupGuide")}
      />
      <Form.Item
        name="ak"
        label="Access Key (AK)"
        rules={[{ required: true, message: "Please input Access Key" }]}
      >
        <Input placeholder="Access Key from Huawei Developer Platform" />
      </Form.Item>
      <Form.Item
        name="sk"
        label="Secret Key (SK)"
        rules={[{ required: true, message: "Please input Secret Key" }]}
      >
        <Input.Password placeholder="Secret Key from Huawei Developer Platform" />
      </Form.Item>
      <Form.Item
        name="agent_id"
        label="Agent ID"
        rules={[{ required: true, message: "Please input Agent ID" }]}
      >
        <Input placeholder="Agent ID from XiaoYi platform" />
      </Form.Item>
      <Form.Item name="ws_url" label="WebSocket URL">
        <Input placeholder="wss://hag.cloud.huawei.com/openclaw/v1/ws/link" />
      </Form.Item>
    </>
  );
}
