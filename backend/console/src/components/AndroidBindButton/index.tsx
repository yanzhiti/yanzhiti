import { useCallback, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert, Button, Modal, Spin, Tooltip } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { channelApi } from "../../api/modules/channel";
import { ApiError } from "../../api/request";
import type { AndroidConfig } from "../../api/types/channel";
import { useAppMessage } from "../../hooks/useAppMessage";
import { useChannelQrcode } from "../../hooks/useChannelQrcode";
import styles from "./index.module.less";

function isMqttNotConfigured(error: unknown): boolean {
  if (error instanceof ApiError) {
    return (
      error.status === 400 && /mqtt/i.test(error.message)
    );
  }
  if (error instanceof Error) {
    return /mqtt/i.test(error.message);
  }
  return false;
}

function MobileIcon() {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={14}
      height={14}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect width="14" height="20" x="5" y="2" rx="2" ry="2" />
      <path d="M12 18h.01" />
    </svg>
  );
}

export default function AndroidBindButton() {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [mqttMissing, setMqttMissing] = useState(false);

  const handleSuccess = useCallback(
    async (credentials: Record<string, string>) => {
      setSaving(true);
      try {
        const current = await channelApi.getChannelConfig("android");
        await channelApi.updateChannelConfig("android", {
          ...current,
          device_id: credentials.device_id,
          enabled: true,
        } as AndroidConfig);
        message.success(t("channels.androidBindAutoSaved"));
        setOpen(false);
      } catch {
        message.error(t("channels.androidBindAutoSaveFailed"));
      } finally {
        setSaving(false);
      }
    },
    [message, t],
  );

  const handleError = useCallback(
    (type: "fetch" | "expired", error?: unknown) => {
      if (type === "expired") {
        message.warning(t("channels.androidQrcodeExpired"));
        return;
      }
      if (isMqttNotConfigured(error)) {
        setMqttMissing(true);
        message.error(t("channels.androidBindMqttMissing"));
        return;
      }
      message.error(t("channels.androidQrcodeFailed"));
    },
    [message, t],
  );

  const qrcode = useChannelQrcode({
    channel: "android",
    successStatus: "confirmed",
    successCredentialKey: "device_id",
    pollInterval: 2000,
    onSuccess: handleSuccess,
    onError: handleError,
  });

  const handleOpen = useCallback(() => {
    setMqttMissing(false);
    setOpen(true);
    void qrcode.fetchQrcode();
  }, [qrcode]);

  const handleClose = useCallback(() => {
    qrcode.stopPoll();
    qrcode.reset();
    setMqttMissing(false);
    setOpen(false);
  }, [qrcode]);

  const handleGoConfig = useCallback(() => {
    qrcode.stopPoll();
    qrcode.reset();
    setMqttMissing(false);
    setOpen(false);
    navigate("/admin/channels");
  }, [qrcode, navigate]);

  return (
    <>
      <Tooltip
        title={t("channels.androidBindBtnTooltip")}
        placement="bottom"
      >
        <button
          type="button"
          className={styles.toggle}
          onClick={handleOpen}
          aria-label={t("channels.androidBindBtnTooltip")}
        >
          <span className={styles.icon}>
            <MobileIcon />
          </span>
        </button>
      </Tooltip>

      <Modal
        open={open}
        title={t("channels.androidBindModalTitle")}
        onCancel={handleClose}
        footer={null}
        width={360}
        destroyOnHidden
      >
        {(qrcode.loading || saving) && (
          <div style={{ textAlign: "center", padding: 24 }}>
            <Spin />
          </div>
        )}
        {mqttMissing && !qrcode.loading && !saving && (
          <Alert
            type="error"
            showIcon
            style={{ marginBottom: 12 }}
            message={t("channels.androidBindMqttMissingTitle")}
            description={
              <div>
                <div>{t("channels.androidBindMqttMissingDesc")}</div>
                <Button
                  type="primary"
                  size="small"
                  style={{ marginTop: 8 }}
                  onClick={handleGoConfig}
                >
                  {t("channels.androidBindMqttMissingGo")}
                </Button>
              </div>
            }
          />
        )}
        {qrcode.qrcodeImg && !qrcode.loading && !saving && !mqttMissing && (
          <div style={{ textAlign: "center" }}>
            <img
              src={`data:image/png;base64,${qrcode.qrcodeImg}`}
              alt="Android QR Code"
              style={{ width: 200, height: 200 }}
            />
            <div
              style={{
                marginTop: 8,
                fontSize: 12,
                color: "rgba(0,0,0,0.45)",
              }}
            >
              {t("channels.androidBindModalHint")}
            </div>
          </div>
        )}
      </Modal>
    </>
  );
}
