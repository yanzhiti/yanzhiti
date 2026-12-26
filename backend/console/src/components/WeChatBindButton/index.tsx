import { useCallback, useState } from "react";
import { Modal, Spin, Tooltip, Button, Result } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { channelApi } from "../../api/modules/channel";
import type { WeChatConfig } from "../../api/types/channel";
import { useAppMessage } from "../../hooks/useAppMessage";
import { useChannelQrcode } from "../../hooks/useChannelQrcode";
import styles from "./index.module.less";

const WECHAT_ICON_URL =
  "https://gw.alicdn.com/imgextra/i4/O1CN01GsAob11fkfDWVIb3R_!!6000000004045-2-tps-400-400.png";

export default function WeChatBindButton() {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);

  const handleSuccess = useCallback(
    async (credentials: Record<string, string>) => {
      setSaving(true);
      try {
        const current = await channelApi.getChannelConfig("wechat");
        await channelApi.updateChannelConfig("wechat", {
          ...current,
          bot_token: credentials.bot_token,
          enabled: true,
        } as WeChatConfig);
        message.success(t("channels.wechatBindAutoSaved"));
        setOpen(false);
      } catch {
        message.error(t("channels.wechatBindAutoSaveFailed"));
      } finally {
        setSaving(false);
      }
    },
    [message, t],
  );

  const handleError = useCallback(
    (type: "fetch" | "expired") => {
      if (type === "expired") {
        message.warning(t("channels.wechatQrcodeExpired"));
      } else {
        message.error(t("channels.wechatQrcodeFailed"));
      }
    },
    [message, t],
  );

  const qrcode = useChannelQrcode({
    channel: "wechat",
    successStatus: "confirmed",
    successCredentialKey: "bot_token",
    pollInterval: 2000,
    onSuccess: handleSuccess,
    onError: handleError,
  });

  const handleOpen = useCallback(() => {
    setOpen(true);
    void qrcode.fetchQrcode();
  }, [qrcode]);

  const handleClose = useCallback(() => {
    qrcode.stopPoll();
    qrcode.reset();
    setOpen(false);
  }, [qrcode]);

  return (
    <>
      <Tooltip
        title={t("channels.wechatBindBtnTooltip")}
        placement="bottom"
      >
        <button
          type="button"
          className={styles.toggle}
          onClick={handleOpen}
          aria-label={t("channels.wechatBindBtnTooltip")}
        >
          <span className={styles.icon}>
            <img
              src={WECHAT_ICON_URL}
              alt="WeChat"
              width={14}
              height={14}
            />
          </span>
        </button>
      </Tooltip>

      <Modal
        open={open}
        title={t("channels.wechatBindModalTitle")}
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
        {qrcode.qrcodeImg && !qrcode.loading && !qrcode.error && !saving && (
          <div style={{ textAlign: "center" }}>
            <img
              src={`data:image/png;base64,${qrcode.qrcodeImg}`}
              alt="WeChat QR Code"
              style={{ width: 200, height: 200 }}
            />
            <div
              style={{
                marginTop: 8,
                fontSize: 12,
                color: "rgba(0,0,0,0.45)",
              }}
            >
              {t("channels.wechatBindModalHint")}
            </div>
          </div>
        )}
        {qrcode.error && !qrcode.loading && (
          <div style={{ textAlign: "center", padding: 16 }}>
            <Result
              status="error"
              subTitle={
                qrcode.error === "expired"
                  ? t("channels.wechatQrcodeExpired")
                  : t("channels.wechatQrcodeFailed")
              }
            />
            <Button type="primary" onClick={qrcode.fetchQrcode}>
              {t("channels.retry")}
            </Button>
          </div>
        )}
      </Modal>
    </>
  );
}
