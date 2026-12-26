import { Form, Input } from "@/components/ui";
import { useTranslation } from "react-i18next";
import type { ProviderFieldsProps } from "./types";

export function YuanbaoFields({ defaultMediaDir }: ProviderFieldsProps) {
  const { t } = useTranslation();
  return (
    <>
      <Form.Item
        name="app_id"
        label="App ID"
        rules={[{ required: true, message: "Please input App ID" }]}
      >
        <Input placeholder="App ID from Yuanbao platform" />
      </Form.Item>
      <Form.Item
        name="app_secret"
        label="App Secret"
        rules={[{ required: true, message: "Please input App Secret" }]}
      >
        <Input.Password placeholder="App Secret from Yuanbao platform" />
      </Form.Item>
      <Form.Item
        name="api_domain"
        label="API Domain"
        tooltip="REST API domain for sign-token auth (default: bot.yuanbao.tencent.com)"
      >
        <Input placeholder="bot.yuanbao.tencent.com" />
      </Form.Item>
      <Form.Item name="media_dir" label={t("channels.wechatMediaDir")}>
        <Input placeholder={defaultMediaDir} />
      </Form.Item>
    </>
  );
}
