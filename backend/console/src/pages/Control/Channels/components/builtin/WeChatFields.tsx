import { Form, Input, InputNumber, Switch } from "@/components/ui";
import { Collapse } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { QrcodeAuthBlock } from "../QrcodeAuthBlock";
import { useAppMessage } from "../../../../../hooks/useAppMessage";
import { SetupGuideAlert } from "./shared/SetupGuideAlert";
import type { ProviderFieldsProps } from "./types";

export function WeChatFields({ form, defaultMediaDir }: ProviderFieldsProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();

  return (
    <>
      <SetupGuideAlert
        type="info"
        message={t("channels.wechatSetupGuide")}
      />
      <SetupGuideAlert
        type="warning"
        message={t("channels.wechatContextTokenLimit")}
      />
      <QrcodeAuthBlock
        label={t("channels.wechatScanLogin")}
        buttonText={t("channels.wechatGetQrcode")}
        imageAlt="WeChat QR Code"
        hintText={t("channels.wechatScanHint")}
        channel="wechat"
        successStatus="confirmed"
        successCredentialKey="bot_token"
        pollInterval={2000}
        onSuccess={(credentials) => {
          form.setFieldsValue({ bot_token: credentials.bot_token });
          message.success(t("channels.wechatLoginSuccess"));
        }}
        onError={(type) => {
          if (type === "expired") {
            message.warning(t("channels.wechatQrcodeExpired"));
          } else {
            message.error(t("channels.wechatQrcodeFailed"));
          }
        }}
      />
      <Form.Item
        name="bot_token"
        label={t("channels.wechatBotToken")}
        tooltip={t("channels.wechatBotTokenTooltip")}
      >
        <Input.Password
          placeholder={t("channels.wechatBotTokenPlaceholder")}
        />
      </Form.Item>
      <Collapse
        ghost
        items={[
          {
            key: "advanced",
            label: t("channels.wechatBindAdvancedSettings"),
            children: (
              <>
                <Form.Item
                  name="bot_token_file"
                  label={t("channels.wechatBotTokenFile")}
                  tooltip={t("channels.wechatBotTokenFileTooltip")}
                >
                  <Input placeholder="~/.yanzhiti/wechat_bot_token" />
                </Form.Item>
                <Form.Item
                  name="media_dir"
                  label={t("channels.wechatMediaDir")}
                >
                  <Input placeholder={defaultMediaDir} />
                </Form.Item>
                <Form.Item
                  name="message_merge_enabled"
                  label={t("channels.wechatMessageMerge")}
                  valuePropName="checked"
                  tooltip={t("channels.wechatMessageMergeTooltip")}
                >
                  <Switch />
                </Form.Item>
                <Form.Item
                  noStyle
                  shouldUpdate={(prev: any, cur: any) =>
                    prev.message_merge_enabled !==
                    cur.message_merge_enabled
                  }
                >
                  {({ getFieldValue }: any) =>
                    getFieldValue("message_merge_enabled") ? (
                      <Form.Item
                        name="message_merge_delay_ms"
                        label={t("channels.wechatMessageMergeDelayMs")}
                        tooltip={t(
                          "channels.wechatMessageMergeDelayMsTooltip",
                        )}
                        initialValue={0}
                        rules={[
                          {
                            validator: (_: unknown, value: unknown) => {
                              if (
                                value === null ||
                                value === undefined ||
                                value === ""
                              ) {
                                return Promise.resolve();
                              }
                              const num = Number(value);
                              if (!Number.isInteger(num) || num < 0) {
                                return Promise.reject(
                                  new Error(
                                    t(
                                      "channels.wechatMessageMergeDelayMsValidation",
                                    ),
                                  ),
                                );
                              }
                              return Promise.resolve();
                            },
                          },
                        ]}
                      >
                        <InputNumber
                          min={0}
                          step={100}
                          style={{ width: "100%" }}
                          placeholder="0"
                        />
                      </Form.Item>
                    ) : null
                  }
                </Form.Item>
              </>
            ),
          },
        ]}
      />
    </>
  );
}
