import { Form, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";

/**
 * Shared access-control fields rendered at the bottom of channel forms for
 * channels that support DM/group access control (telegram, dingtalk, discord,
 * feishu, wecom, mattermost, matrix, wechat, imessage, onebot, qq, mqtt,
 * xiaoyi, yuanbao).
 *
 * Renders three switches:
 * - `access_control_dm` — restrict DM access
 * - `access_control_group` — restrict group access
 * - `require_mention` — only respond when mentioned
 *
 * Must be rendered inside a parent `<Form form={form}>`. Extracted from
 * `ChannelDrawer.tsx` `renderAccessControlFields` (round 2 of P0#1).
 */
export function AccessControlFields() {
  const { t } = useTranslation();

  return (
    <>
      <Form.Item
        name="access_control_dm"
        label={t("channels.accessControlDm")}
        valuePropName="checked"
        tooltip={t("channels.accessControlDmTooltip")}
      >
        <Switch />
      </Form.Item>
      <Form.Item
        name="access_control_group"
        label={t("channels.accessControlGroup")}
        valuePropName="checked"
        tooltip={t("channels.accessControlGroupTooltip")}
      >
        <Switch />
      </Form.Item>
      <Form.Item
        name="require_mention"
        label={t("channels.requireMention")}
        valuePropName="checked"
        tooltip={t("channels.requireMentionTooltip")}
      >
        <Switch />
      </Form.Item>
    </>
  );
}
