import { Form, Input, InputNumber, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";
import type { ProviderFieldsProps } from "./types";

export function OnebotFields(_: ProviderFieldsProps) {
  const { t } = useTranslation();
  return (
    <>
      <Form.Item
        name="ws_host"
        label="WebSocket Host"
        rules={[{ required: true }]}
      >
        <Input placeholder="0.0.0.0" />
      </Form.Item>
      <Form.Item
        name="ws_port"
        label="WebSocket Port"
        rules={[
          { required: true },
          {
            type: "number",
            min: 1,
            max: 65535,
            message: "Port must be between 1 and 65535",
          },
        ]}
      >
        <InputNumber
          min={1}
          max={65535}
          style={{ width: "100%" }}
          placeholder="6199"
        />
      </Form.Item>
      <Form.Item name="access_token" label="Access Token">
        <Input.Password placeholder="Access token for authentication" />
      </Form.Item>
      <Form.Item
        name="share_session_in_group"
        label={t("channels.shareSessionInGroup")}
        valuePropName="checked"
        tooltip={t("channels.shareSessionInGroupTooltip")}
      >
        <Switch />
      </Form.Item>
    </>
  );
}
