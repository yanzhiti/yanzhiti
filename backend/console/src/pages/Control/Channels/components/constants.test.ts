import { describe, it, expect } from "vitest";
import {
  CHANNELS_WITH_ACCESS_CONTROL,
  CHANNEL_DOC_EN_URLS,
  CHANNEL_DOC_ZH_URLS,
  TWILIO_CONSOLE_URL,
  BASE_FIELDS,
} from "./constants";

describe("channel constants extracted from ChannelDrawer", () => {
  it("CHANNELS_WITH_ACCESS_CONTROL lists all access-control-capable channels", () => {
    expect(CHANNELS_WITH_ACCESS_CONTROL).toEqual([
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
    ]);
  });

  it("CHANNEL_DOC_EN_URLS maps known channels to docs", () => {
    expect(CHANNEL_DOC_EN_URLS.dingtalk).toContain("#DingTalk");
    expect(CHANNEL_DOC_EN_URLS.feishu).toContain("#Feishu-Lark");
    expect(CHANNEL_DOC_EN_URLS.telegram).toContain("#Telegram");
  });

  it("CHANNEL_DOC_ZH_URLS maps known channels to zh docs", () => {
    expect(CHANNEL_DOC_ZH_URLS.feishu).toContain("#飞书");
    expect(CHANNEL_DOC_ZH_URLS.dingtalk).toContain("#钉钉");
  });

  it("TWILIO_CONSOLE_URL points to twilio console", () => {
    expect(TWILIO_CONSOLE_URL).toBe("https://console.twilio.com");
  });

  it("BASE_FIELDS lists the shared base field names", () => {
    expect(BASE_FIELDS).toEqual([
      "enabled",
      "bot_prefix",
      "filter_tool_messages",
      "filter_thinking",
      "isBuiltin",
    ]);
  });
});
