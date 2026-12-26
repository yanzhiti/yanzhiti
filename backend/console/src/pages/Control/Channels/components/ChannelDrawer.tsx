import { Drawer, Form, Button } from "@/components/ui";
import { LinkOutlined } from "@/components/ui/icons";
import { useTranslation } from "react-i18next";
import { useEffect } from "react";
import type { FormInstance } from "@/components/ui";
import { getChannelLabel, type ChannelKey } from "./constants";
import {
  CHANNELS_WITH_ACCESS_CONTROL,
  CHANNEL_DOC_EN_URLS,
  CHANNEL_DOC_ZH_URLS,
  TWILIO_CONSOLE_URL,
} from "./constants";
import { ChannelBasicForm } from "./ChannelBasicForm";
import { AccessControlFields } from "./AccessControlFields";
import { ChannelCustomFields } from "./ChannelCustomFields";
import { ChannelBuiltinFields } from "./ChannelBuiltinFields";
import styles from "../index.module.less";
import { useAgentStore } from "../../../../stores/agentStore";
import { openExternalLink } from "../../../../utils/openExternalLink";

interface ChannelDrawerProps {
  open: boolean;
  activeKey: ChannelKey | null;
  activeLabel: string;
  form: FormInstance<Record<string, unknown>>;
  saving: boolean;
  initialValues: Record<string, unknown> | undefined;
  isBuiltin: boolean;
  onClose: () => void;
  onSubmit: (values: Record<string, unknown>) => void;
}

export function ChannelDrawer({
  open,
  activeKey,
  activeLabel,
  form,
  saving,
  initialValues,
  isBuiltin,
  onClose,
  onSubmit,
}: ChannelDrawerProps) {
  const { t, i18n } = useTranslation();
  const { selectedAgent, agents } = useAgentStore();
  const currentAgent = agents.find((a) => a.id === selectedAgent);
  const defaultMediaDir = currentAgent?.workspace_dir
    ? `${currentAgent.workspace_dir}/media`
    : "~/.yanzhiti/media";
  const currentLang = i18n.language?.startsWith("zh") ? "zh" : "en";
  const label = activeKey ? getChannelLabel(activeKey, t) : activeLabel;

  // Parent calls form.setFieldsValue() before the Form mounts, which wins over
  // initialValues. Re-apply auth_method after open so the dropdown is correct.
  useEffect(() => {
    if (!open || activeKey !== "matrix") return;
    const pw = initialValues?.password;
    if (typeof pw === "string" && pw.trim().length > 0) {
      form.setFieldsValue({ auth_method: "password" });
    }
  }, [open, activeKey, initialValues, form]);

  // ── Custom channel fields (key-value editor) ─────────────────────────────

  // ── Drawer title ─────────────────────────────────────────────────────────

  const drawerTitle = (
    <div className={styles.drawerTitle}>
      <span>
        {label
          ? `${label} ${t("channels.settings")}`
          : t("channels.channelSettings")}
      </span>
      {activeKey &&
        CHANNEL_DOC_EN_URLS[activeKey] &&
        CHANNEL_DOC_ZH_URLS[activeKey] && (
          <Button
            type="text"
            size="small"
            icon={<LinkOutlined />}
            onClick={() => {
              const url =
                CHANNEL_DOC_EN_URLS[activeKey]! ||
                CHANNEL_DOC_ZH_URLS[activeKey]!;
              const is衍智体Doc = url.includes(
                "yanzhiti.io/docs/channels/",
              );
              const finalUrl =
                is衍智体Doc && currentLang === "zh"
                  ? CHANNEL_DOC_ZH_URLS[activeKey]!
                  : CHANNEL_DOC_EN_URLS[activeKey]!;
              openExternalLink(finalUrl);
            }}
            className={styles.dingtalkDocBtn}
            style={{ color: "#0064FD" }}
          >
            {label} Doc
          </Button>
        )}
      {activeKey === "voice" && (
        <Button
          type="text"
          size="small"
          icon={<LinkOutlined />}
          onClick={() => openExternalLink(TWILIO_CONSOLE_URL)}
          className={styles.dingtalkDocBtn}
          style={{ color: "#0064FD" }}
        >
          {t("channels.voiceSetupLink")}
        </Button>
      )}
    </div>
  );

  // ── Render ───────────────────────────────────────────────────────────────

  const drawerFooter = (
    <div className={styles.formActions}>
      <Button onClick={onClose}>{t("common.cancel")}</Button>
      <Button type="primary" loading={saving} onClick={() => form.submit()}>
        {t("common.save")}
      </Button>
    </div>
  );

  return (
    <Drawer
      width={420}
      placement="right"
      title={drawerTitle}
      open={open}
      onClose={onClose}
      destroyOnHidden
      footer={drawerFooter}
      key={activeKey} // Force remount when switching channels
    >
      {activeKey && (
        <Form
          form={form}
          layout="vertical"
          initialValues={initialValues}
          onFinish={(values: Record<string, unknown>) => {
            if (activeKey !== "matrix") {
              onSubmit(values);
              return;
            }
            const { auth_method, ...rest } = values;
            if (auth_method === "password") {
              onSubmit({ ...rest, access_token: "" });
            } else {
              onSubmit({ ...rest, password: "", encryption: false });
            }
          }}
        >
          <ChannelBasicForm activeKey={activeKey} />

          {isBuiltin ? (
            <ChannelBuiltinFields
              activeKey={activeKey}
              form={form}
              defaultMediaDir={defaultMediaDir}
            />
          ) : (
            <ChannelCustomFields values={initialValues} />
          )}

          {CHANNELS_WITH_ACCESS_CONTROL.includes(activeKey) && (
            <AccessControlFields />
          )}
        </Form>
      )}
    </Drawer>
  );
}
