import { Form, Input } from "@/components/ui";
import { useTranslation } from "react-i18next";
import type { ProviderFieldsProps } from "./types";

export function QQFields(_: ProviderFieldsProps) {
  const { t } = useTranslation();
  return (
    <>
      <Form.Item
        name="app_id"
        label="App ID"
        rules={[{ required: true }]}
      >
        <Input />
      </Form.Item>
      <Form.Item
        name="client_secret"
        label="Client Secret"
        rules={[{ required: true }]}
      >
        <Input.Password />
      </Form.Item>
      <Form.Item
        name="ack_message"
        label={t("channels.ackMessage")}
        tooltip={t("channels.ackMessageTooltip")}
      >
        <Input placeholder={t("channels.ackMessagePlaceholder")} />
      </Form.Item>
    </>
  );
}
