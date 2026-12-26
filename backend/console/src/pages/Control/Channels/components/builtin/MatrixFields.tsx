import { Form, Input, Select, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";
import type { ProviderFieldsProps } from "./types";

export function MatrixFields({ form }: ProviderFieldsProps) {
  const { t } = useTranslation();
  const matrixAuthMethod = Form.useWatch("auth_method", form);
  const isMatrixPasswordAuth = matrixAuthMethod === "password";

  return (
    <>
      <Form.Item
        name="homeserver"
        label="Homeserver URL"
        rules={[{ required: true }]}
      >
        <Input placeholder="https://matrix.org" />
      </Form.Item>
      <Form.Item
        name="user_id"
        label="User ID"
        tooltip="Accepts a full MXID (e.g. @bot:matrix.org) or just the localpart (e.g. bot)."
        rules={[{ required: true, message: "Please enter User ID" }]}
      >
        <Input placeholder="@bot:matrix.org" />
      </Form.Item>
      <Form.Item
        name="auth_method"
        label="Auth Method"
        initialValue="token"
      >
        <Select
          options={[
            { value: "token", label: "Token" },
            { value: "password", label: "Password" },
          ]}
        />
      </Form.Item>
      <Form.Item
        name="access_token"
        label="Access Token"
        rules={[
          {
            required: !isMatrixPasswordAuth,
            message: "Please enter access token",
          },
        ]}
        hidden={isMatrixPasswordAuth}
      >
        <Input.Password placeholder="syt_..." />
      </Form.Item>
      <Form.Item
        name="password"
        label="Password"
        rules={[
          {
            required: isMatrixPasswordAuth,
            message: "Please enter password",
          },
        ]}
        hidden={!isMatrixPasswordAuth}
      >
        <Input.Password placeholder="Account password for login" />
      </Form.Item>
      <Form.Item
        name="encryption"
        label="Enable End-to-End Encryption"
        tooltip="After enabling, you must verify the device in a Matrix client (e.g. Element). E2EE requires manually installing matrix-nio[e2e] (pip install matrix-nio[e2e])."
        valuePropName="checked"
        hidden={!isMatrixPasswordAuth}
      >
        <Switch />
      </Form.Item>
      <Form.Item
        name="device_name"
        label="Device Name"
        tooltip="A stable device identity for the Matrix client. Defaults to 'yanzhiti-worker' if left empty."
      >
        <Input placeholder="yanzhiti-worker" />
      </Form.Item>
      <Form.Item
        name="dm_disabled"
        label={t("channels.dmDisabled")}
        valuePropName="checked"
        tooltip={t("channels.dmDisabledTooltip")}
      >
        <Switch />
      </Form.Item>
      <Form.Item
        name="group_disabled"
        label={t("channels.groupDisabled")}
        valuePropName="checked"
        tooltip={t("channels.groupDisabledTooltip")}
      >
        <Switch />
      </Form.Item>
    </>
  );
}
