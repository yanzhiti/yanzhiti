import { describe, it, expect, vi } from "vitest";
import { render } from "@testing-library/react";
import React from "react";

vi.mock("@/components/ui", () => {
  const Form = {
    Item: ({
      name,
      label,
      children,
      ...rest
    }: {
      name?: string;
      label?: React.ReactNode;
      children?: React.ReactNode;
      [k: string]: unknown;
    }) =>
      React.createElement(
        "div",
        { "data-name": name, "data-label": String(label ?? ""), ...rest },
        children,
      ),
  };
  const Switch = () =>
    React.createElement("span", { "data-testid": "switch" });
  const Input = (props: Record<string, unknown>) =>
    React.createElement("input", { "data-testid": "input", ...props });
  const InputNumber = (props: Record<string, unknown>) =>
    React.createElement("input", { "data-testid": "input-number", ...props });
  return { Form, Switch, Input, InputNumber };
});

import { ChannelCustomFields } from "./ChannelCustomFields";

describe("ChannelCustomFields", () => {
  it("renders nothing when values is undefined", () => {
    const { container } = render(<ChannelCustomFields values={undefined} />);
    expect(container.querySelector("[data-name]")).toBeNull();
  });

  it("renders nothing when values has only base fields", () => {
    const { container } = render(
      <ChannelCustomFields
        values={{ enabled: true, bot_prefix: "@", isBuiltin: false }}
      />,
    );
    expect(container.querySelector("[data-name]")).toBeNull();
  });

  it("renders the Custom Fields header when extra keys exist", () => {
    const { container } = render(
      <ChannelCustomFields values={{ custom_endpoint: "https://x" }} />,
    );
    expect(container.textContent).toContain("Custom Fields");
  });

  it("renders a Switch for boolean extra fields", () => {
    const { container } = render(
      <ChannelCustomFields values={{ verbose: true }} />,
    );
    expect(container.querySelector('[data-name="verbose"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="switch"]')).not.toBeNull();
  });

  it("renders an InputNumber for numeric extra fields", () => {
    const { container } = render(
      <ChannelCustomFields values={{ retry: 3 }} />,
    );
    expect(
      container.querySelector('[data-testid="input-number"]'),
    ).not.toBeNull();
  });

  it("renders an Input for string extra fields", () => {
    const { container } = render(
      <ChannelCustomFields values={{ endpoint: "https://x" }} />,
    );
    expect(container.querySelector('[data-testid="input"]')).not.toBeNull();
  });

  it("filters base fields and only renders extra ones", () => {
    const { container } = render(
      <ChannelCustomFields
        values={{
          enabled: true,
          bot_prefix: "@",
          filter_tool_messages: true,
          filter_thinking: false,
          isBuiltin: false,
          custom_endpoint: "https://x",
          verbose: true,
        }}
      />,
    );
    const items = container.querySelectorAll("[data-name]");
    const names = Array.from(items).map((el) => el.getAttribute("data-name"));
    expect(names).toEqual(["custom_endpoint", "verbose"]);
  });
});
