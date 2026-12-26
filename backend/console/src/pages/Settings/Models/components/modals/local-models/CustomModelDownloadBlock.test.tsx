import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import React from "react";

vi.mock("@/components/ui", () => ({
  Button: ({
    children,
    onClick,
    disabled,
  }: {
    children?: React.ReactNode;
    onClick?: () => void;
    disabled?: boolean;
  }) =>
    React.createElement(
      "button",
      { onClick, disabled: disabled || undefined, "data-testid": "btn" },
      children,
    ),
  Input: (props: Record<string, unknown>) =>
    React.createElement("input", { "data-testid": "input", ...props }),
  Select: ({
    options,
    onChange,
    ...props
  }: {
    options?: Array<{ value: string; label: React.ReactNode }>;
    onChange?: (value: string) => void;
  } & Record<string, unknown>) =>
    React.createElement(
      "select",
      {
        "data-testid": "select",
        ...props,
        onChange: (e: { target: { value: string } }) => onChange?.(e.target.value),
      },
      options
        ? options.map((o) =>
            React.createElement("option", { key: o.value, value: o.value }, o.label),
          )
        : null,
    ),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

import { CustomModelDownloadBlock } from "./CustomModelDownloadBlock";

const baseProps = {
  repoId: "",
  onRepoIdChange: vi.fn(),
  source: "huggingface" as const,
  onSourceChange: vi.fn(),
  onDownload: vi.fn(),
  disabled: false,
};

describe("CustomModelDownloadBlock", () => {
  it("renders the custom model title and hint", () => {
    render(<CustomModelDownloadBlock {...baseProps} />);
    expect(screen.getByText("models.localCustomModelTitle")).toBeInTheDocument();
    expect(screen.getByText("models.localCustomModelHint")).toBeInTheDocument();
  });

  it("renders a download button with the download label", () => {
    render(<CustomModelDownloadBlock {...baseProps} />);
    expect(screen.getByText("common.download")).toBeInTheDocument();
  });

  it("calls onDownload when the download button is clicked", () => {
    const onDownload = vi.fn();
    render(<CustomModelDownloadBlock {...baseProps} onDownload={onDownload} />);
    fireEvent.click(screen.getByTestId("btn"));
    expect(onDownload).toHaveBeenCalledOnce();
  });

  it("disables the download button when disabled is true", () => {
    render(<CustomModelDownloadBlock {...baseProps} disabled={true} />);
    expect(screen.getByTestId("btn")).toHaveAttribute("disabled");
  });

  it("renders the repo id input bound to repoId", () => {
    render(<CustomModelDownloadBlock {...baseProps} repoId="Qwen/Qwen2" />);
    expect(screen.getByTestId("input")).toHaveAttribute("value", "Qwen/Qwen2");
  });

  it("calls onRepoIdChange when the input value changes", () => {
    const onRepoIdChange = vi.fn();
    render(
      <CustomModelDownloadBlock {...baseProps} onRepoIdChange={onRepoIdChange} />,
    );
    fireEvent.change(screen.getByTestId("input"), { target: { value: "new" } });
    expect(onRepoIdChange).toHaveBeenCalledWith("new");
  });

  it("renders the source select with huggingface and modelscope options", () => {
    render(<CustomModelDownloadBlock {...baseProps} />);
    const select = screen.getByTestId("select");
    expect(select).toBeInTheDocument();
    expect(screen.getByText("models.localSourceHuggingFace")).toBeInTheDocument();
    expect(screen.getByText("models.localSourceModelScope")).toBeInTheDocument();
  });

  it("calls onSourceChange when the select value changes", () => {
    const onSourceChange = vi.fn();
    render(
      <CustomModelDownloadBlock {...baseProps} onSourceChange={onSourceChange} />,
    );
    fireEvent.change(screen.getByTestId("select"), {
      target: { value: "modelscope" },
    });
    expect(onSourceChange).toHaveBeenCalledWith("modelscope");
  });
});
