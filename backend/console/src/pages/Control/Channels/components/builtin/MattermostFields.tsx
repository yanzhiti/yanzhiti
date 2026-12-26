import { Form, Input, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";
import type { ProviderFieldsProps } from "./types";

export function MattermostFields({ defaultMediaDir }: ProviderFieldsProps) {
  const { t } = useTranslation();
  return (
    <>
      <Form.Item
        name="url"
        label="Mattermost URL"
        rules={[{ required: true }]}
      >
        <Input placeholder="https://mattermost.example.com" />
      </Form.Item>
      <Form.Item
        name="bot_token"
        label="Bot Token"
        rules={[{ required: true }]}
      >
        <Input.Password placeholder="Mattermost bot token" />
      </Form.Item>
      <Form.Item name="media_dir" label={t("channels.wechatMediaDir")}>
        <Input placeholder={defaultMediaDir} />
      </Form.Item>
      <Form.Item
        name="show_typing"
        label="Show Typing"
        valuePropName="checked"
      >
        <Switch />
      </Form.Item>
      <Form.Item
        name="thread_follow_without_mention"
        label="Thread Follow Without Mention"
        valuePropName="checked"
      >
        <Switch />
      </Form.Item>
    </>
  );
}
