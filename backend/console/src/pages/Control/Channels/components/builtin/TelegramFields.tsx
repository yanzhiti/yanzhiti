import { Form, Input, Switch } from "@/components/ui";
import type { ProviderFieldsProps } from "./types";

export function TelegramFields(_: ProviderFieldsProps) {
  return (
    <>
      <Form.Item
        name="bot_token"
        label="Bot Token"
        rules={[{ required: true }]}
      >
        <Input.Password placeholder="Telegram bot token from BotFather" />
      </Form.Item>
      <Form.Item name="http_proxy" label="HTTP Proxy">
        <Input placeholder="http://127.0.0.1:18118" />
      </Form.Item>
      <Form.Item name="http_proxy_auth" label="HTTP Proxy Auth">
        <Input placeholder="user:password" />
      </Form.Item>
      <Form.Item
        name="show_typing"
        label="Show Typing"
        valuePropName="checked"
      >
        <Switch />
      </Form.Item>
    </>
  );
}
