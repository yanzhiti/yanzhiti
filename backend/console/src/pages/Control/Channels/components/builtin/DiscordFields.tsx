import { Form, Input, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";
import type { ProviderFieldsProps } from "./types";

export function DiscordFields(_: ProviderFieldsProps) {
  const { t } = useTranslation();
  return (
    <>
      <Form.Item
        name="bot_token"
        label="Bot Token"
        rules={[{ required: true }]}
      >
        <Input.Password placeholder="Discord bot token" />
      </Form.Item>
      <Form.Item name="http_proxy" label="HTTP Proxy">
        <Input placeholder="http://127.0.0.1:18118" />
      </Form.Item>
      <Form.Item name="http_proxy_auth" label="HTTP Proxy Auth">
        <Input placeholder="user:password" />
      </Form.Item>
      <Form.Item
        name="accept_bot_messages"
        label={t("channels.acceptBotMessages")}
        valuePropName="checked"
        tooltip={t("channels.acceptBotMessagesTooltip")}
      >
        <Switch />
      </Form.Item>
    </>
  );
}
