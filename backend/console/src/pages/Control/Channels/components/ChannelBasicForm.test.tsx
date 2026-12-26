import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import React from "react";

// Mock @/components/ui to expose Form + Switch needed by ChannelBasicForm.
// The global design-mock only ships Button/Input/Button/Dropdown, so tests
// that render form fields must provide Form.Item + Switch here.
vi.mock("@/components/ui", () => {
  const Form = {
    Item: ({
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
        label != null
          ? React.createElement("span", { "data-label": String(name) }, label)
          : null,
        tooltip != null
          ? React.createElement("span", { "data-tooltip": String(name) }, tooltip)
          : null,
        children,
      ),
  };
  const Switch = (props: Record<string, unknown>) =>
    React.createElement("span", { "data-testid": "switch", ...props });
  const Input = (props: Record<string, unknown>) =>
    React.createElement("input", props);
  return { Form, Switch, Input };
});

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { language: "en" } }),
}));

import { ChannelBasicForm } from "./ChannelBasicForm";

describe("ChannelBasicForm", () => {
  it("renders the enabled field for all channels", () => {
    const { container } = render(<ChannelBasicForm activeKey="telegram" />);
    expect(container.querySelector('[data-name="enabled"]')).not.toBeNull();
  });

  it("renders bot_prefix label for non-voice channels", () => {
    render(<ChannelBasicForm activeKey="telegram" />);
    expect(screen.getByText("Bot Prefix")).toBeInTheDocument();
  });

  it("hides bot_prefix for the voice channel", () => {
    const { container } = render(<ChannelBasicForm activeKey="voice" />);
    expect(container.querySelector('[data-name="bot_prefix"]')).toBeNull();
  });

  it("renders filter_tool_messages and filter_thinking for non-console channels", () => {
    render(<ChannelBasicForm activeKey="telegram" />);
    expect(
      screen.getByText("channels.filterToolMessages"),
    ).toBeInTheDocument();
    expect(screen.getByText("channels.filterThinking")).toBeInTheDocument();
  });

  it("hides filter fields for the console channel", () => {
    const { container } = render(<ChannelBasicForm activeKey="console" />);
    expect(
      container.querySelector('[data-name="filter_tool_messages"]'),
    ).toBeNull();
    expect(
      container.querySelector('[data-name="filter_thinking"]'),
    ).toBeNull();
  });

  it("renders streaming_enabled for wecom/telegram/dingtalk/feishu", () => {
    const { container } = render(<ChannelBasicForm activeKey="telegram" />);
    expect(
      container.querySelector('[data-name="streaming_enabled"]'),
    ).not.toBeNull();
  });

  it("does not render streaming_enabled for channels outside the allow-list", () => {
    const { container } = render(<ChannelBasicForm activeKey="discord" />);
    expect(
      container.querySelector('[data-name="streaming_enabled"]'),
    ).toBeNull();
  });

  it("renders dingtalk-specific streaming tooltip key when channel is dingtalk", () => {
    const { container } = render(<ChannelBasicForm activeKey="dingtalk" />);
    const field = container.querySelector('[data-name="streaming_enabled"]');
    expect(field?.textContent).toContain(
      "channels.streamingEnabledDingtalkHint",
    );
  });

  it("renders feishu-specific streaming tooltip key when channel is feishu", () => {
    const { container } = render(<ChannelBasicForm activeKey="feishu" />);
    const field = container.querySelector('[data-name="streaming_enabled"]');
    expect(field?.textContent).toContain(
      "channels.streamingEnabledFeishuHint",
    );
  });
});
