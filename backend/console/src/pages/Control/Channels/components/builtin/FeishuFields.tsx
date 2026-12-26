import { Form, Input, Select, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { QrcodeAuthBlock } from "../QrcodeAuthBlock";
import { useAppMessage } from "../../../../../hooks/useAppMessage";
import { SetupGuideAlert } from "./shared/SetupGuideAlert";
import type { ProviderFieldsProps } from "./types";

export function FeishuFields({ form, defaultMediaDir }: ProviderFieldsProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const feishuDomain = (Form.useWatch("domain", form) as string) || "feishu";

  return (
    <>
      <Form.Item
        name="domain"
        label={t("channels.feishuRegion")}
        initialValue="feishu"
        tooltip={t("channels.feishuRegionTooltip")}
      >
        <Select>
          <Select.Option value="feishu">
            {t("channels.feishuChina")}
          </Select.Option>
          <Select.Option value="lark">
            {t("channels.feishuInternational")}
          </Select.Option>
        </Select>
      </Form.Item>
      <SetupGuideAlert
        type="info"
        message={t("channels.feishuScanGuide")}
      />
      <QrcodeAuthBlock
        label={t("channels.feishuScanLogin")}
        buttonText={t("channels.feishuGetQrcode")}
        imageAlt="Feishu QR Code"
        hintText={t("channels.feishuScanHint")}
        channel="feishu"
        successStatus="success"
        successCredentialKey="app_id"
        pollInterval={2000}
        params={{ domain: feishuDomain }}
        onSuccess={(credentials) => {
          form.setFieldsValue({
            app_id: credentials.app_id,
            app_secret: credentials.app_secret,
          });
          message.success(t("channels.feishuAuthSuccess"));
        }}
        onError={(type) => {
          if (type === "expired") {
            message.warning(t("channels.feishuQrcodeExpired"));
          } else {
            message.error(t("channels.feishuQrcodeFailed"));
          }
        }}
      />
      <Form.Item
        name="app_id"
        label="App ID"
        rules={[{ required: true }]}
      >
        <Input placeholder="cli_xxx" />
      </Form.Item>
      <Form.Item
        name="app_secret"
        label="App Secret"
        rules={[{ required: true }]}
      >
        <Input.Password placeholder="App Secret" />
      </Form.Item>
      <Form.Item name="encrypt_key" label="Encrypt Key">
        <Input placeholder="Optional, for event encryption" />
      </Form.Item>
      <Form.Item name="verification_token" label="Verification Token">
        <Input placeholder="Optional" />
      </Form.Item>
      <Form.Item name="media_dir" label={t("channels.wechatMediaDir")}>
        <Input placeholder={defaultMediaDir} />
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
