/**
 * AccountModal — 账号更新弹窗（currentPassword + newUsername + newPassword + confirmPassword）。
 * 包含 handleUpdateProfile 逻辑：成功后 clearAuthToken + 跳转 /login。
 */
import { Modal, Input, Form, Button, type FormInstance } from "@/components/ui";
import { useState } from "react";
import { useAppMessage } from "../../hooks/useAppMessage";
import { authApi } from "../../api/modules/auth";
import { clearAuthToken } from "../../api/config";

import type { TFunction } from "i18next";

interface AccountModalProps {
  open: boolean;
  onCancel: () => void;
  form: FormInstance;
  t: TFunction;
}

export default function AccountModal({
  open,
  onCancel,
  form,
  t,
}: AccountModalProps) {
  const { message } = useAppMessage();
  const [loading, setLoading] = useState(false);

  const handleUpdateProfile = async (values: {
    currentPassword: string;
    newUsername?: string;
    newPassword?: string;
  }) => {
    const trimmedUsername = values.newUsername?.trim() || undefined;
    const trimmedPassword = values.newPassword?.trim() || undefined;

    if (values.newPassword && !trimmedPassword) {
      message.error(t("account.passwordEmpty"));
      return;
    }

    if (values.newUsername && !trimmedUsername) {
      message.error(t("account.usernameEmpty"));
      return;
    }

    if (!trimmedUsername && !trimmedPassword) {
      message.warning(t("account.nothingToUpdate"));
      return;
    }

    setLoading(true);
    try {
      await authApi.updateProfile(
        values.currentPassword,
        trimmedUsername,
        trimmedPassword,
      );
      message.success(t("account.updateSuccess"));
      onCancel();
      form.resetFields();
      clearAuthToken();
      window.location.href = "/login";
    } catch (err: unknown) {
      const raw = err instanceof Error ? err.message : "";
      let msg = t("account.updateFailed");
      if (raw.includes("password is incorrect")) {
        msg = t("account.wrongPassword");
      } else if (raw.includes("Nothing to update")) {
        msg = t("account.nothingToUpdate");
      } else if (raw.includes("cannot be empty")) {
        msg = t("account.nothingToUpdate");
      } else if (raw) {
        msg = raw;
      }
      message.error(msg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onCancel}
      title={t("account.title")}
      footer={null}
      destroyOnHidden
      centered
    >
      <Form form={form} layout="vertical" onFinish={handleUpdateProfile}>
        <Form.Item
          name="currentPassword"
          label={t("account.currentPassword")}
          rules={[
            { required: true, message: t("account.currentPasswordRequired") },
          ]}
        >
          <Input.Password />
        </Form.Item>
        <Form.Item name="newUsername" label={t("account.newUsername")}>
          <Input placeholder={t("account.newUsernamePlaceholder")} />
        </Form.Item>
        <Form.Item name="newPassword" label={t("account.newPassword")}>
          <Input.Password placeholder={t("account.newPasswordPlaceholder")} />
        </Form.Item>
        <Form.Item
          name="confirmPassword"
          label={t("account.confirmPassword")}
          dependencies={["newPassword"]}
          rules={[
            ({ getFieldValue }: any) => ({
              validator(_: any, value: any) {
                if (!value && !getFieldValue("newPassword")) {
                  return Promise.resolve();
                }
                if (value === getFieldValue("newPassword")) {
                  return Promise.resolve();
                }
                return Promise.reject(
                  new Error(t("account.passwordMismatch")),
                );
              },
            }),
          ]}
        >
          <Input.Password
            placeholder={t("account.confirmPasswordPlaceholder")}
          />
        </Form.Item>
        <Form.Item>
          <Button type="primary" htmlType="submit" loading={loading} block>
            {t("account.save")}
          </Button>
        </Form.Item>
      </Form>
    </Modal>
  );
}
