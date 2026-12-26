import { useState } from "react";
import { Popover, Radio, Typography } from "@/components/ui";
import { CornerDownLeft } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useEnterBehaviorStore } from "../../../../stores/enterBehaviorStore";
import type { EnterBehavior } from "../../../../stores/enterBehaviorStore";

const { Text } = Typography;

export default function EnterBehaviorToggle() {
  const { t } = useTranslation();
  const { enterBehavior, setEnterBehavior } = useEnterBehaviorStore();
  const [open, setOpen] = useState(false);

  const handleChange = (value: EnterBehavior) => {
    setEnterBehavior(value);
    setOpen(false);
  };

  const content = (
    <div style={{ padding: "8px 0" }}>
      <Text strong style={{ display: "block", marginBottom: 8 }}>
        {t("chat.enterBehaviorTitle")}
      </Text>
      <Radio.Group
        value={enterBehavior}
        onChange={(e: any) => handleChange(e.target.value)}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <Radio value="enterToSend">
            <div>
              <Text>{t("chat.enterToSend")}</Text>
              <br />
              <Text type="secondary" style={{ fontSize: 11 }}>
                {t("chat.enterToSendHint")}
              </Text>
            </div>
          </Radio>
          <Radio value="enterForNewline">
            <div>
              <Text>{t("chat.enterForNewline")}</Text>
              <br />
              <Text type="secondary" style={{ fontSize: 11 }}>
                {t("chat.enterForNewlineHint")}
              </Text>
            </div>
          </Radio>
        </div>
      </Radio.Group>
    </div>
  );

  return (
    <Popover
      content={content}
      title={null}
      trigger="click"
      open={open}
      onOpenChange={setOpen}
      placement="topRight"
    >
      <CornerDownLeft
        size={14}
        color="var(--ant-color-text-tertiary)"
        style={{ cursor: "pointer" }}
      />
    </Popover>
  );
}
