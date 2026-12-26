import { Form, Input, Switch } from "@/components/ui";
import { useTranslation } from "react-i18next";
import type { ChannelKey } from "./constants";

// Channels that support streaming responses.
const STREAMING_CHANNELS: ChannelKey[] = ["wecom", "telegram", "dingtalk", "feishu"];

export interface ChannelBasicFormProps {
  /** The active channel key. Drives which base fields are shown. */
  activeKey: ChannelKey;
}

/**
 * Renders the shared base fields shown at the top of every channel form:
 * `enabled`, `bot_prefix`, `filter_tool_messages`, `filter_thinking`,
 * and `streaming_enabled` (only for streaming-capable channels).
 *
 * This component must be rendered inside a parent `<Form form={form}>` so that
 * `Form.Item` fields are wired to the shared form context. It does not own
 * form state.
 *
 * Extracted from `ChannelDrawer.tsx` (round 1 of the refactor described in
 * `REFACTOR_INSIGHTS.md` P0#1) to start shrinking the 1423-line god component.
 */
export function ChannelBasicForm({ activeKey }: ChannelBasicFormProps) {
  const { t } = useTranslation();

  return (
    <>
      <Form.Item
        name="enabled"
        label={t("common.enabled")}
        valuePropName="checked"
      >
        <Switch />
      </Form.Item>

      {activeKey !== "voice" && (
        <Form.Item name="bot_prefix" label="Bot Prefix">
          <Input placeholder="@bot" />
        </Form.Item>
      )}

      {activeKey !== "console" && (
        <>
          <Form.Item
            name="filter_tool_messages"
            label={t("channels.filterToolMessages")}
            valuePropName="checked"
            tooltip={t("channels.filterToolMessagesTooltip")}
          >
            <Switch />
          </Form.Item>
          <Form.Item
            name="filter_thinking"
            label={t("channels.filterThinking")}
            valuePropName="checked"
            tooltip={t("channels.filterThinkingTooltip")}
          >
            <Switch />
          </Form.Item>
        </>
      )}

      {STREAMING_CHANNELS.includes(activeKey) && (
        <Form.Item
          name="streaming_enabled"
          label={t("channels.streamingEnabled")}
          valuePropName="checked"
          tooltip={
            activeKey === "dingtalk"
              ? t("channels.streamingEnabledDingtalkHint")
              : activeKey === "feishu"
                ? t("channels.streamingEnabledFeishuHint")
                : undefined
          }
        >
          <Switch />
        </Form.Item>
      )}
    </>
  );
}
