import type { TFunction } from "i18next";

// Channel key type - now accepts any string for custom channels
export type ChannelKey = string;

// Built-in channel labels
export const CHANNEL_LABELS: Record<string, string> = {
  imessage: "iMessage",
  discord: "Discord",
  dingtalk: "DingTalk",
  feishu: "Feishu",
  qq: "QQ",
  telegram: "Telegram",
  mqtt: "MQTT",
  mattermost: "Mattermost",
  matrix: "Matrix",
  console: "Console",
  voice: "Twilio",
  sip: "SIP",
  wecom: "WeCom",
  xiaoyi: "XiaoYi",
  wechat: "WeChat",
  onebot: "OneBot",
  yuanbao: "Yuanbao",
};

function formatCustomChannelKey(key: string): string {
  return key
    .split(/[_-]/)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

// Per-locale strings under `channels.channelNames.*`; missing keys use `defaultValue` (English labels).
export function getChannelLabel(key: string, t?: TFunction): string {
  const english = CHANNEL_LABELS[key] ?? formatCustomChannelKey(key);
  if (t) {
    return t(`channels.channelNames.${key}`, { defaultValue: english });
  }
  return english;
}

// Channels that support DM / group access control. Rendered via <AccessControlFields/>.
// Extracted from ChannelDrawer.tsx (round 3 of P0#1) to keep the god component lean.
export const CHANNELS_WITH_ACCESS_CONTROL: ChannelKey[] = [
  "telegram",
  "dingtalk",
  "discord",
  "feishu",
  "wecom",
  "mattermost",
  "matrix",
  "wechat",
  "imessage",
  "onebot",
  "qq",
  "mqtt",
  "xiaoyi",
  "yuanbao",
];

// Doc EN URLs per channel (anchors on https://yanzhiti.agentscope.io/docs/channels)
export const CHANNEL_DOC_EN_URLS: Partial<Record<ChannelKey, string>> = {
  dingtalk:
    "https://yanzhiti.agentscope.io/docs/channels/?lang=en#DingTalk-recommended",
  feishu: "https://yanzhiti.agentscope.io/docs/channels/?lang=en#Feishu-Lark",
  imessage:
    "https://yanzhiti.agentscope.io/docs/channels/?lang=en#iMessage-macOS-only",
  discord: "https://yanzhiti.agentscope.io/docs/channels/?lang=en#Discord",
  qq: "https://yanzhiti.agentscope.io/docs/channels/?lang=en#QQ",
  telegram: "https://yanzhiti.agentscope.io/docs/channels/?lang=en#Telegram",
  mqtt: "https://yanzhiti.agentscope.io/docs/channels/?lang=en#MQTT",
  mattermost: "https://yanzhiti.agentscope.io/docs/channels/?lang=en#Mattermost",
  matrix: "https://yanzhiti.agentscope.io/docs/channels/?lang=en#Matrix",
  sip: "https://yanzhiti.agentscope.io/docs/channels/?lang=en#SIP",
  wecom:
    "https://yanzhiti.agentscope.io/docs/channels/?lang=en#WeCom-WeChat-Work",
  wechat:
    "https://yanzhiti.agentscope.io/docs/channels/?lang=en#WeChat-Personal-iLink",
  xiaoyi:
    "https://developer.huawei.com/consumer/cn/doc/service/openclaw-0000002518410344",
  yuanbao: "https://yanzhiti.agentscope.io/docs/channels/?lang=en#Yuanbao",
  onebot:
    "https://yanzhiti.agentscope.io/docs/channels/?lang=en#OneBot-v11-NapCat--QQ-full-protocol",
};

// Doc ZH URLs per channel
export const CHANNEL_DOC_ZH_URLS: Partial<Record<ChannelKey, string>> = {
  dingtalk: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#钉钉推荐",
  feishu: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#飞书",
  imessage:
    "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#iMessage仅-macOS",
  discord: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#Discord",
  qq: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#QQ",
  telegram: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#Telegram",
  mqtt: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#MQTT",
  mattermost: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#Mattermost",
  matrix: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#Matrix",
  sip: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#SIP",
  wecom: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#企业微信",
  wechat: "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#微信个人iLink",
  xiaoyi:
    "https://developer.huawei.com/consumer/cn/doc/service/openclaw-0000002518410344",
  yuanbao:
    "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#腾讯元宝Yuanbao",
  onebot:
    "https://yanzhiti.agentscope.io/docs/channels/?lang=zh#OneBot-v11NapCat--QQ-完整协议",
};

export const TWILIO_CONSOLE_URL = "https://console.twilio.com";

// Field names rendered by <ChannelBasicForm/>; used by the parent to split
// base values from channel-specific values on submit.
export const BASE_FIELDS = [
  "enabled",
  "bot_prefix",
  "filter_tool_messages",
  "filter_thinking",
  "isBuiltin",
];
