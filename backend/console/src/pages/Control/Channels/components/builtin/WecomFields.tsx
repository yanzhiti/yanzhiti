import { Form, Input, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { QrcodeAuthBlock } from "../QrcodeAuthBlock";
import { useAppMessage } from "../../../../../hooks/useAppMessage";
import { SetupGuideAlert } from "./shared/SetupGuideAlert";
import type { ProviderFieldsProps } from "./types";

export function WecomFields({ form, defaultMediaDir }: ProviderFieldsProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();

  return (
    <>
      <SetupGuideAlert
        type="warning"
        message={t("channels.wecomSetupGuide")}
      />
      <QrcodeAuthBlock
        label={t("channels.wecomScanAuth")}
        buttonText={t("channels.loginWeCom")}
        imageAlt="WeCom QR Code"
        hintText={t("channels.wecomAuthHint")}
        channel="wecom"
        successStatus="success"
        successCredentialKey="bot_id"
        pollInterval={3000}
        onSuccess={(credentials) => {
          form.setFieldsValue({
            bot_id: credentials.bot_id,
            secret: credentials.secret,
          });
          message.success(t("channels.wecomAuthSuccess"));
        }}
        onError={() => {
          message.error(t("channels.wecomQrcodeFailed"));
        }}
      />
      <Form.Item
        name="bot_id"
        label="Bot ID"
        rules={[{ required: true, message: "Please input Bot ID" }]}
      >
        <Input placeholder="Bot ID from WeCom backend" />
      </Form.Item>
      <Form.Item
        name="secret"
        label="Secret"
        rules={[{ required: true, message: "Please input Secret" }]}
      >
        <Input.Password placeholder="Secret from WeCom backend" />
      </Form.Item>
      <Form.Item name="media_dir" label={t("channels.wechatMediaDir")}>
        <Input placeholder={defaultMediaDir} />
      </Form.Item>
      <Form.Item
        name="welcome_text"
        label={t("channels.welcomeText")}
        tooltip={t("channels.welcomeTextTooltip")}
      >
        <Input placeholder={t("channels.welcomeTextPlaceholder")} />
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
