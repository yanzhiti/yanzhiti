import { describe, it, expect, vi } from "vitest";
import { render } from "@testing-library/react";
import React from "react";

// Smoke-level mock: render every Form.Item as a div carrying its name so tests
// can assert presence without needing the full antd Form machinery.
// 自研 ui 为原生组件，这里提供最小 stub 以隔离测试。
vi.mock("@/components/ui", () => {
  const Item = ({
    name,
    label,
    tooltip,
    children,
    ...rest
  }: {
    name?: string;
    label?: React.ReactNode;
    tooltip?: React.ReactNode;
    children?: React.ReactNode;
    [k: string]: unknown;
  }) =>
    React.createElement(
      "div",
      { "data-name": name, ...rest },
      label != null ? React.createElement("span", null, label) : null,
      tooltip != null ? React.createElement("span", null, tooltip) : null,
      children,
    );
  const Switch = (props: Record<string, unknown>) =>
    React.createElement("span", { "data-testid": "switch", ...props });
  const Input = (props: Record<string, unknown>) =>
    React.createElement("input", props);
  (Input as any).Password = (props: Record<string, unknown>) =>
    React.createElement("input", { type: "password", ...props });
  (Input as any).TextArea = (props: Record<string, unknown>) =>
    React.createElement("textarea", props);
  const InputNumber = (props: Record<string, unknown>) =>
    React.createElement("input", { type: "number", ...props });
  const Select = ((props: Record<string, unknown>) =>
    React.createElement("select", props)) as any;
  Select.Option = (props: Record<string, unknown>) =>
    React.createElement("option", props);
  const Button = (props: Record<string, unknown>) =>
    React.createElement("button", props);
  const Drawer = ({ children }: { children?: React.ReactNode }) =>
    React.createElement("div", null, children);
  const ConfigProvider = ({ children }: { children?: React.ReactNode }) =>
    React.createElement("div", null, children);
  const Alert = (props: Record<string, unknown>) =>
    React.createElement("div", props);
  // Collapse renders its panel children so tests can find nested Form.Items
  const Collapse = ({
    items,
  }: {
    items?: Array<{ children?: React.ReactNode }>;
  }) =>
    React.createElement(
      "div",
      null,
      (items || []).map((it: any, i: any) =>
        React.createElement("div", { key: i }, it.children),
      ),
    );
  // Form must expose Item + useWatch (returns undefined for unknown fields)
  const Form = {
    Item,
    useWatch: () => undefined,
  };
  return {
    Form,
    Input,
    InputNumber,
    Switch,
    Select,
    Button,
    Drawer,
    ConfigProvider,
    Alert,
    Collapse,
  };
});

vi.mock("./QrcodeAuthBlock", () => ({
  QrcodeAuthBlock: () => null,
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { language: "en" } }),
}));

vi.mock("../../../../hooks/useAppMessage", () => ({
  useAppMessage: () => ({
    message: { success: vi.fn(), warning: vi.fn(), error: vi.fn() },
  }),
}));

import { ChannelBuiltinFields } from "./ChannelBuiltinFields";

const ALL_CHANNELS = [
  "matrix",
  "imessage",
  "discord",
  "dingtalk",
  "feishu",
  "qq",
  "telegram",
  "mqtt",
  "mattermost",
  "voice",
  "sip",
  "wecom",
  "xiaoyi",
  "wechat",
  "yuanbao",
  "onebot",
];

function makeForm() {
  return { setFieldsValue: vi.fn() } as unknown as React.ComponentProps<
    typeof ChannelBuiltinFields
  >["form"];
}

describe("ChannelBuiltinFields (smoke)", () => {
  it.each(ALL_CHANNELS)(
    "renders channel %s without throwing and emits at least one field",
    (channel) => {
      const form = makeForm();
      const { container } = render(
        <ChannelBuiltinFields
          activeKey={channel}
          form={form}
          defaultMediaDir="~/.yanzhiti/media"
        />,
      );
      expect(container.querySelector("[data-name]")).not.toBeNull();
    },
  );

  it("renders null for unknown channels (default case)", () => {
    const form = makeForm();
    const { container } = render(
      <ChannelBuiltinFields
        activeKey="totally-unknown-channel"
        form={form}
        defaultMediaDir="~/.yanzhiti/media"
      />,
    );
    // default case returns null — no Form.Item rendered
    expect(container.querySelector("[data-name]")).toBeNull();
  });
});
