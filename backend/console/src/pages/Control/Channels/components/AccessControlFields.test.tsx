import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import React from "react";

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
  const Switch = () => React.createElement("span", { "data-testid": "switch" });
  return { Form, Switch };
});

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

import { AccessControlFields } from "./AccessControlFields";

describe("AccessControlFields", () => {
  it("renders the access_control_dm field with label and tooltip", () => {
    const { container } = render(<AccessControlFields />);
    expect(
      container.querySelector('[data-name="access_control_dm"]'),
    ).not.toBeNull();
    expect(
      screen.getByText("channels.accessControlDm"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("channels.accessControlDmTooltip"),
    ).toBeInTheDocument();
  });

  it("renders the access_control_group field with label and tooltip", () => {
    const { container } = render(<AccessControlFields />);
    expect(
      container.querySelector('[data-name="access_control_group"]'),
    ).not.toBeNull();
    expect(
      screen.getByText("channels.accessControlGroup"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("channels.accessControlGroupTooltip"),
    ).toBeInTheDocument();
  });

  it("renders the require_mention field with label and tooltip", () => {
    const { container } = render(<AccessControlFields />);
    expect(
      container.querySelector('[data-name="require_mention"]'),
    ).not.toBeNull();
    expect(
      screen.getByText("channels.requireMention"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("channels.requireMentionTooltip"),
    ).toBeInTheDocument();
  });

  it("renders exactly three form items", () => {
    const { container } = render(<AccessControlFields />);
    const items = container.querySelectorAll("[data-name]");
    expect(items.length).toBe(3);
  });
});
