import { describe, it, expect, vi, beforeEach } from "vitest";
import { screen, waitFor, fireEvent } from "@testing-library/react";
import React from "react";
import { renderWithProviders } from "@/test/common_setup";

// --- Mock @agentscope-ai/design: the global stub lacks Modal/Steps/message ---
vi.mock("@yanzhiti/design", () => {
  const Modal = ({
    open,
    children,
    onCancel,
    footer,
    title,
  }: Record<string, unknown>) =>
    open
      ? React.createElement("div", { "data-testid": "modal" }, [
          React.createElement("div", { key: "title" }, String(title)),
          footer as any,
          children as any,
          onCancel
            ? React.createElement(
                "button",
                { key: "cancel", "data-testid": "modal-cancel", onClick: onCancel },
                "close",
              )
            : null,
        ])
      : null;
  const Steps = ({ items }: Record<string, unknown>) =>
    React.createElement(
      "div",
      { "data-testid": "steps" },
      (items as Array<{ title: string }>).map((i) => i.title).join("/"),
    );
  const Button = ({
    children,
    onClick,
    disabled,
    loading,
    danger,
    type,
  }: Record<string, unknown>) =>
    React.createElement(
      "button",
      {
        onClick,
        disabled: Boolean(disabled) || Boolean(loading),
        "data-danger": danger,
        "data-type": type,
      },
      children as any,
    );
  const Input = (props: Record<string, unknown>) =>
    React.createElement("input", props as any);
  const Spinner = () => React.createElement("span", { "data-testid": "spinner" });
  const Alert = ({ message, type }: Record<string, unknown>) =>
    React.createElement(
      "div",
      { "data-testid": "alert", "data-type": String(type) },
      message as any,
    );
  const Tooltip = ({ children }: Record<string, unknown>) => children as any;
  const message = {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
  };
  return { Modal, Steps, Button, Input, Spinner, Alert, Tooltip, message };
});

// --- Mock @ant-design/icons (jsdom cannot load the real SVG set) ---
vi.mock("@ant-design/icons", () => {
  const names = [
    "ApiOutlined",
    "ArrowDownOutlined",
    "ArrowUpOutlined",
    "DeleteOutlined",
    "EditOutlined",
    "ExclamationCircleFilled",
    "EyeInvisibleOutlined",
    "EyeOutlined",
    "GlobalOutlined",
    "HomeOutlined",
    "MessageOutlined",
    "PlusOutlined",
    "ReloadOutlined",
    "SelectOutlined",
    "StopOutlined",
    "UserOutlined",
  ];
  return Object.fromEntries(names.map((name) => [name, () => null]));
});

const mocks = vi.hoisted(() => ({
  createSession: vi.fn(),
  pushEvents: vi.fn(),
  openBrowser: vi.fn(),
  syncBrowser: vi.fn(),
  stopSession: vi.fn(),
  getSession: vi.fn(),
  buildSkill: vi.fn(),
  streamAnalyze: vi.fn(),
  startConsoleRecorder: vi.fn(),
  consoleRecorderStop: vi.fn(),
  onGenerated: vi.fn(),
  onClose: vi.fn(),
}));

vi.mock("@/api/modules/skillRecorder", () => ({
  default: {
    createSession: mocks.createSession,
    pushEvents: mocks.pushEvents,
    openBrowser: mocks.openBrowser,
    syncBrowser: mocks.syncBrowser,
    stopSession: mocks.stopSession,
    getSession: mocks.getSession,
    buildSkill: mocks.buildSkill,
    streamAnalyze: mocks.streamAnalyze,
  },
}));

vi.mock("@/utils/recorder", () => ({
  startConsoleRecorder: (opts: { onFlush: (e: unknown[]) => Promise<void> }) => {
    mocks.startConsoleRecorder(opts);
    return {
      stop: async () => {
        mocks.consoleRecorderStop();
      },
    };
  },
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

import RecorderModal from "./index";

function renderModal(props: Partial<React.ComponentProps<typeof RecorderModal>> = {}) {
  return renderWithProviders(
    <RecorderModal open onClose={mocks.onClose} onGenerated={mocks.onGenerated} {...props} />,
  );
}

async function startInPlace(name = "demo task") {
  const input = screen.getByPlaceholderText(
    "skillRecorder.taskNamePlaceholder",
  ) as HTMLInputElement;
  fireEvent.change(input, { target: { value: name } });
  // The "record here" choice card triggers in-place recording directly.
  fireEvent.click(screen.getByText("skillRecorder.recordHere"));
  await waitFor(() => expect(mocks.createSession).toHaveBeenCalled());
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.createSession.mockResolvedValue({ session: { id: "s1" } });
  mocks.pushEvents.mockResolvedValue({
    event_count: 3,
    masked_field_count: 0,
    last_action: "",
  });
  mocks.openBrowser.mockResolvedValue({});
  mocks.syncBrowser.mockResolvedValue({
    event_count: 3,
    masked_field_count: 0,
    running: true,
    last_action: "",
  });
  mocks.stopSession.mockResolvedValue({
    session: { event_count: 3, masked_field_count: 0 },
  });
  mocks.getSession.mockResolvedValue({
    session: { draft_steps: [], intent: "", status: "analyzed" },
  });
  mocks.buildSkill.mockResolvedValue({ skill_name: "my-skill", markdown: "# my-skill" });
  mocks.streamAnalyze.mockImplementation(
    async (_id: string, onFrame: (f: Record<string, unknown>) => void) => {
      onFrame({
        stage: "done",
        message: "完成",
        intent: "做一件事",
        fallback: false,
        steps: [
          {
            id: "st1",
            order: 0,
            title: "在搜索框输入 {{query}}",
            detail: "",
            kind: "browser",
            tool: "browser_use",
            tool_args: {},
            params: [{ name: "query", value: "playwright" }],
            source_event_ids: [],
            screenshot_path: "",
            enabled: true,
          },
        ],
      });
    },
  );
});

describe("RecorderModal", () => {
  it("starts in-place recording when the start button is pressed", async () => {
    renderModal();
    await startInPlace("搜索 GitHub");
    expect(mocks.createSession).toHaveBeenCalledWith("搜索 GitHub");
    expect(mocks.startConsoleRecorder).toHaveBeenCalled();
  });

  it("normalises the browser start URL with a protocol before opening", async () => {
    renderModal();
    const nameInput = screen.getByPlaceholderText(
      "skillRecorder.taskNamePlaceholder",
    ) as HTMLInputElement;
    fireEvent.change(nameInput, { target: { value: "浏览器任务" } });

    // The start-URL field is embedded inside the browser choice card and is
    // revealed on hover/focus; clicking the card starts recording right away.
    const browserCard = screen
      .getByText("skillRecorder.recordBrowser")
      .closest("button") as HTMLButtonElement;
    fireEvent.mouseEnter(browserCard);
    const urlInput = await screen.findByPlaceholderText(
      "skillRecorder.startUrlPlaceholderInside",
    );
    fireEvent.change(urlInput, { target: { value: "example.com" } });
    fireEvent.click(browserCard);

    await waitFor(() =>
      expect(mocks.openBrowser).toHaveBeenCalledWith("s1", "https://example.com"),
    );
  });

  it("stops recording, runs analysis, then shows the review step", async () => {
    renderModal();
    await startInPlace();

    fireEvent.click(screen.getByText("skillRecorder.stopButton"));

    await waitFor(() =>
      expect(screen.getByText("在搜索框输入 {{query}}")).toBeInTheDocument(),
    );
    expect(mocks.streamAnalyze).toHaveBeenCalled();
  });

  it("shows the add-step button when no steps were captured", async () => {
    mocks.streamAnalyze.mockImplementationOnce(
      async (_id: string, onFrame: (f: Record<string, unknown>) => void) => {
        onFrame({ stage: "done", message: "完成", intent: "", fallback: true, steps: [] });
      },
    );
    renderModal();
    await startInPlace();
    fireEvent.click(screen.getByText("skillRecorder.stopButton"));

    await waitFor(() =>
      expect(screen.getByText("skillRecorder.addStep")).toBeInTheDocument(),
    );
  });

  it("collects highlighted params and forwards them to buildSkill", async () => {
    renderModal();
    await startInPlace("搜索 GitHub");
    fireEvent.click(screen.getByText("skillRecorder.stopButton"));

    const saveButton = await screen.findByText("skillRecorder.saveAsSkill");
    await waitFor(() => expect(saveButton).not.toBeDisabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(mocks.buildSkill).toHaveBeenCalledWith(
        "s1",
        expect.objectContaining({
          name: "搜索 GitHub",
          params: expect.arrayContaining([
            expect.objectContaining({ name: "query", example: "playwright" }),
          ]),
        }),
      ),
    );
    expect(mocks.onGenerated).toHaveBeenCalledWith("my-skill", "# my-skill");
  });

  it("asks for confirmation before discarding a recording mid-capture", async () => {
    renderModal();
    await startInPlace();

    // Trigger the outer Modal onCancel (X / ESC) while recording.
    // The local Modal (@/components/ui) renders its close affordance as a
    // <span role="button" aria-label="close">, so we click that rather than
    // the previous @yanzhiti/design mock testid.
    fireEvent.click(screen.getByLabelText("close"));

    const discard = await screen.findByText("skillRecorder.discardRecording");
    expect(discard).toBeInTheDocument();
    expect(mocks.onClose).not.toHaveBeenCalled();

    fireEvent.click(discard);
    await waitFor(() => expect(mocks.stopSession).toHaveBeenCalledWith("s1"));
    expect(mocks.onClose).toHaveBeenCalled();
  });
});
