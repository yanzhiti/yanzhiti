import { Form, Input, Select, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { QrcodeAuthBlock } from "../QrcodeAuthBlock";
import { useAppMessage } from "../../../../../hooks/useAppMessage";
import { SetupGuideAlert } from "./shared/SetupGuideAlert";
import type { ProviderFieldsProps } from "./types";

export function DingtalkFields({ form }: ProviderFieldsProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();

  return (
    <>
      <SetupGuideAlert
        type="info"
        message={t("channels.dingtalkSetupGuide")}
      />
      <QrcodeAuthBlock
        label={t("channels.dingtalkScanAuth")}
        buttonText={t("channels.dingtalkGetQrcode")}
        imageAlt="DingTalk QR Code"
        hintText={t("channels.dingtalkScanHint")}
        channel="dingtalk"
        successStatus="success"
        successCredentialKey="client_id"
        pollInterval={5000}
        onSuccess={(credentials) => {
          form.setFieldsValue({
            client_id: credentials.client_id,
            client_secret: credentials.client_secret,
          });
          message.success(t("channels.dingtalkAuthSuccess"));
        }}
        onError={(type) => {
          if (type === "expired") {
            message.warning(t("channels.dingtalkQrcodeExpired"));
          } else {
            message.error(t("channels.dingtalkQrcodeFailed"));
          }
        }}
      />
      <Form.Item
        name="client_id"
        label="Client ID"
        rules={[{ required: true }]}
      >
        <Input placeholder="dingxxxxx" />
      </Form.Item>
      <Form.Item
        name="client_secret"
        label="Client Secret"
        rules={[{ required: true }]}
      >
        <Input.Password />
      </Form.Item>
      <Form.Item
        name="message_type"
        label="Message Type"
        tooltip="markdown: regular messages; card: AI interactive card"
      >
        <Select
          options={[
            { label: "markdown", value: "markdown" },
            { label: "card", value: "card" },
          ]}
        />
      </Form.Item>
      <Form.Item
        name="cron_message_type"
        label="Cron Message Type"
        tooltip="Message type for cron/scheduled task sends. Independent from the chat message type above."
      >
        <Select
          options={[
            { label: "markdown", value: "markdown" },
            { label: "card", value: "card" },
          ]}
        />
      </Form.Item>
      <Form.Item
        noStyle
        shouldUpdate={(prev: any, cur: any) =>
          prev.message_type !== cur.message_type ||
          prev.cron_message_type !== cur.cron_message_type
        }
      >
        {({ getFieldValue }: any) => {
          const needsCard =
            getFieldValue("message_type") === "card" ||
            getFieldValue("cron_message_type") === "card";
          if (!needsCard) return null;
          return (
            <>
              <Form.Item
                name="card_template_id"
                label="Card Template ID"
                rules={[
                  {
                    required: true,
                    message:
                      "Please input card template id when message_type=card",
                  },
                ]}
              >
                <Input placeholder="dt_card_template_xxx" />
              </Form.Item>
              <Form.Item
                name="card_template_key"
                label="Card Template Key"
                tooltip="Must exactly match the template variable name"
              >
                <Input placeholder="content" />
              </Form.Item>
              <Form.Item
                name="robot_code"
                label="Robot Code"
                tooltip="Recommended to configure explicitly for group chats"
              >
                <Input placeholder="robot code (default client_id)" />
              </Form.Item>
            </>
          );
        }}
      </Form.Item>
      <Form.Item
        name="at_sender_on_reply"
        label={t("channels.atSenderOnReply")}
        tooltip={t("channels.atSenderOnReplyTooltip")}
        valuePropName="checked"
      >
        <Switch />
      </Form.Item>
    </>
  );
}
