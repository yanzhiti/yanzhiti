import { Form, Input, InputNumber, Select, Switch } from "@/components/ui";
import type { ProviderFieldsProps } from "./types";

export function MqttFields(_: ProviderFieldsProps) {
  return (
    <>
      <Form.Item
        name="host"
        label="MQTT Host"
        rules={[{ required: true }]}
      >
        <Input placeholder="127.0.0.1" />
      </Form.Item>
      <Form.Item
        name="port"
        label="MQTT Port"
        rules={[
          { required: true },
          {
            type: "number",
            min: 1,
            max: 65535,
            message: "Port must be between 1 and 65535",
          },
        ]}
      >
        <InputNumber
          min={1}
          max={65535}
          style={{ width: "100%" }}
          placeholder="1883"
        />
      </Form.Item>
      <Form.Item
        name="transport"
        label="Transport"
        initialValue="tcp"
        rules={[{ required: true }]}
      >
        <Select>
          <Select.Option value="tcp">MQTT (tcp)</Select.Option>
          <Select.Option value="websockets">
            WS (websockets)
          </Select.Option>
        </Select>
      </Form.Item>
      <Form.Item
        name="clean_session"
        label="Clean Session"
        valuePropName="checked"
      >
        <Switch defaultChecked />
      </Form.Item>
      <Form.Item
        name="qos"
        label="QoS"
        initialValue="2"
        rules={[{ required: true }]}
      >
        <Select>
          <Select.Option value="0">At Most Once (0)</Select.Option>
          <Select.Option value="1">At Least Once (1)</Select.Option>
          <Select.Option value="2">Exactly Once (2)</Select.Option>
        </Select>
      </Form.Item>
      <Form.Item name="username" label="MQTT Username">
        <Input placeholder="Leave blank to disable / not use" />
      </Form.Item>
      <Form.Item name="password" label="MQTT Password">
        <Input.Password placeholder="Leave blank to disable / not use" />
      </Form.Item>
      <Form.Item
        name="subscribe_topic"
        label="Subscribe Topic"
        rules={[{ required: true }]}
      >
        <Input placeholder="server/+/up" />
      </Form.Item>
      <Form.Item
        name="publish_topic"
        label="Publish Topic"
        rules={[{ required: true }]}
      >
        <Input placeholder="client/{client_id}/down" />
      </Form.Item>
      <Form.Item
        name="tls_enabled"
        label="TLS Enabled"
        valuePropName="checked"
      >
        <Switch />
      </Form.Item>
      <Form.Item name="tls_ca_certs" label="TLS CA Certs">
        <Input placeholder="Path to CA certificates file" />
      </Form.Item>
      <Form.Item name="tls_certfile" label="TLS Certfile">
        <Input placeholder="Path to client certificate file" />
      </Form.Item>
      <Form.Item name="tls_keyfile" label="TLS Keyfile">
        <Input placeholder="Path to client private key file" />
      </Form.Item>
    </>
  );
}
