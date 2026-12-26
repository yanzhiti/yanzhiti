import type { FormInstance } from "@/components/ui";
import { type ChannelKey } from "./constants";
import { MatrixFields } from "./builtin/MatrixFields";
import { IMessageFields } from "./builtin/IMessageFields";
import { DiscordFields } from "./builtin/DiscordFields";
import { DingtalkFields } from "./builtin/DingtalkFields";
import { FeishuFields } from "./builtin/FeishuFields";
import { QQFields } from "./builtin/QQFields";
import { TelegramFields } from "./builtin/TelegramFields";
import { MqttFields } from "./builtin/MqttFields";
import { MattermostFields } from "./builtin/MattermostFields";
import { VoiceFields } from "./builtin/VoiceFields";
import { SipFields } from "./builtin/SipFields";
import { WecomFields } from "./builtin/WecomFields";
import { XiaoyiFields } from "./builtin/XiaoyiFields";
import { WeChatFields } from "./builtin/WeChatFields";
import { YuanbaoFields } from "./builtin/YuanbaoFields";
import { OnebotFields } from "./builtin/OnebotFields";

export interface ChannelBuiltinFieldsProps {
  activeKey: ChannelKey;
  form: FormInstance<Record<string, unknown>>;
  defaultMediaDir: string;
}

export function ChannelBuiltinFields({
  activeKey,
  form,
  defaultMediaDir,
}: ChannelBuiltinFieldsProps) {
  switch (activeKey) {
    case "matrix":
      return <MatrixFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "imessage":
      return <IMessageFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "discord":
      return <DiscordFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "dingtalk":
      return <DingtalkFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "feishu":
      return <FeishuFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "qq":
      return <QQFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "telegram":
      return <TelegramFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "mqtt":
      return <MqttFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "mattermost":
      return <MattermostFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "voice":
      return <VoiceFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "sip":
      return <SipFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "wecom":
      return <WecomFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "xiaoyi":
      return <XiaoyiFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "wechat":
      return <WeChatFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "yuanbao":
      return <YuanbaoFields form={form} defaultMediaDir={defaultMediaDir} />;
    case "onebot":
      return <OnebotFields form={form} defaultMediaDir={defaultMediaDir} />;
    default:
      return null;
  }
}
