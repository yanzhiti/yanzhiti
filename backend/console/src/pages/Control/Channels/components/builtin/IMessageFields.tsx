import { Form, Input, InputNumber } from "@/components/ui";
import type { ProviderFieldsProps } from "./types";

export function IMessageFields(_: ProviderFieldsProps) {
  return (
    <>
      <Form.Item
        name="db_path"
        label="DB Path"
        rules={[{ required: true, message: "Please input DB path" }]}
      >
        <Input placeholder="~/Library/Messages/chat.db" />
      </Form.Item>
      <Form.Item
        name="poll_sec"
        label="Poll Interval (sec)"
        rules={[
          { required: true, message: "Please input poll interval" },
        ]}
      >
        <InputNumber min={0.1} step={0.1} style={{ width: "100%" }} />
      </Form.Item>
    </>
  );
}
