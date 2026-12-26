import { Form, Input } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { SetupGuideAlert } from "./shared/SetupGuideAlert";
import type { ProviderFieldsProps } from "./types";

export function VoiceFields(_: ProviderFieldsProps) {
  const { t } = useTranslation();
  return (
    <>
      <SetupGuideAlert
        type="info"
        message={t("channels.voiceSetupGuide")}
      />
      <Form.Item
        name="twilio_account_sid"
        label={t("channels.twilioAccountSid")}
        rules={[{ required: true }]}
      >
        <Input placeholder="ACxxxxxxxx" />
      </Form.Item>
      <Form.Item
        name="twilio_auth_token"
        label={t("channels.twilioAuthToken")}
        rules={[{ required: true }]}
      >
        <Input.Password />
      </Form.Item>
      <Form.Item name="phone_number" label={t("channels.phoneNumber")}>
        <Input placeholder="+15551234567" />
      </Form.Item>
      <Form.Item
        name="phone_number_sid"
        label={t("channels.phoneNumberSid")}
        tooltip={t("channels.phoneNumberSidHelp")}
      >
        <Input placeholder="PNxxxxxxxx" />
      </Form.Item>
      <Form.Item name="tts_provider" label={t("channels.ttsProvider")}>
        <Input placeholder="google" />
      </Form.Item>
      <Form.Item name="tts_voice" label={t("channels.ttsVoice")}>
        <Input placeholder="en-US-Journey-D" />
      </Form.Item>
      <Form.Item name="stt_provider" label={t("channels.sttProvider")}>
        <Input placeholder="deepgram" />
      </Form.Item>
      <Form.Item name="language" label={t("channels.language")}>
        <Input placeholder="en-US" />
      </Form.Item>
      <Form.Item
        name="welcome_greeting"
        label={t("channels.welcomeGreeting")}
      >
        <Input.TextArea rows={2} />
      </Form.Item>
    </>
  );
}
