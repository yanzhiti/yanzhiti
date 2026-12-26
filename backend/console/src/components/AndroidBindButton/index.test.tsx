import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import React from "react";

// --- Hoisted mocks ---------------------------------------------------------

const {
  messageMock,
  apiMock,
  useChannelQrcodeMock,
  qrcodeStateRef,
} = vi.hoisted(() => {
  return {
    messageMock: {
      success: vi.fn(),
      error: vi.fn(),
      warning: vi.fn(),
      info: vi.fn(),
    },
    apiMock: {
      getChannelConfig: vi.fn(),
      updateChannelConfig: vi.fn(),
    },
    useChannelQrcodeMock: vi.fn(),
    qrcodeStateRef: { current: null as null | Record<string, unknown> },
  };
});

// --- Mocks ----------------------------------------------------------------

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

vi.mock("../../hooks/useAppMessage", () => ({
  useAppMessage: () => ({ message: messageMock }),
}));

vi.mock("../../api/modules/channel", () => ({
  channelApi: apiMock,
}));

vi.mock("../../hooks/useChannelQrcode", () => ({
  useChannelQrcode: (config: unknown) => {
    useChannelQrcodeMock(config);
    return qrcodeStateRef.current;
  },
}));

vi.mock("@/components/ui", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/components/ui")>();
  return {
    ...actual,
    Modal: ({
      open,
      title,
      children,
      onCancel,
    }: {
      open?: boolean;
      title?: React.ReactNode;
      children?: React.ReactNode;
      onCancel?: () => void;
    }) =>
      open
        ? React.createElement(
            "div",
            { "data-testid": "android-modal", role: "dialog" },
            React.createElement("div", null, title),
            React.createElement("button", {
              type: "button",
              "data-testid": "android-modal-close",
              onClick: onCancel,
            }),
            children,
          )
        : null,
    Tooltip: ({
      title,
      children,
    }: {
      title: React.ReactNode;
      children: React.ReactNode;
    }) =>
      React.createElement(
        "div",
        { "data-testid": "android-tooltip", "data-title": title as string },
        children,
      ),
    Spin: () => React.createElement("div", { "data-testid": "android-spin" }),
  };
});

// --- Component under test --------------------------------------------------

import AndroidBindButton from "./index";

type QrcodeState = {
  qrcodeImg: string;
  loading: boolean;
  fetchQrcode: ReturnType<typeof vi.fn>;
  stopPoll: ReturnType<typeof vi.fn>;
  reset: ReturnType<typeof vi.fn>;
};

function makeQrcodeState(
  overrides: Partial<QrcodeState> = {},
): QrcodeState {
  return {
    qrcodeImg: "",
    loading: false,
    fetchQrcode: vi.fn(),
    stopPoll: vi.fn(),
    reset: vi.fn(),
    ...overrides,
  };
}

function renderButton() {
  return render(
    <MemoryRouter>
      <AndroidBindButton />
    </MemoryRouter>,
  );
}

describe("AndroidBindButton", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    qrcodeStateRef.current = makeQrcodeState();
    apiMock.getChannelConfig.mockResolvedValue({
      enabled: false,
      device_id: "",
      bound_token: "",
    });
    apiMock.updateChannelConfig.mockResolvedValue({});
  });

  it("renders a small bind button with the tooltip text", () => {
    renderButton();
    const tooltip = screen.getByTestId("android-tooltip");
    expect(tooltip.getAttribute("data-title")).toBe(
      "channels.androidBindBtnTooltip",
    );
    expect(tooltip.querySelector("button")).not.toBeNull();
  });

  it("opens the modal and fetches the QR code on click", () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    expect(screen.getByTestId("android-modal")).toBeInTheDocument();
    expect(
      (qrcodeStateRef.current as QrcodeState).fetchQrcode,
    ).toHaveBeenCalled();
  });

  it("configures useChannelQrcode with android channel and device_id key", () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const config = useChannelQrcodeMock.mock.calls[0][0] as Record<
      string,
      unknown
    >;
    expect(config.channel).toBe("android");
    expect(config.successStatus).toBe("confirmed");
    expect(config.successCredentialKey).toBe("device_id");
  });

  it("shows the QR image when the hook has one", () => {
    qrcodeStateRef.current = makeQrcodeState({ qrcodeImg: "BASE64PNG" });
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const img = screen.getByAltText("Android QR Code") as HTMLImageElement;
    expect(img.src).toBe("data:image/png;base64,BASE64PNG");
  });

  it("onSuccess saves the config with device_id and enabled=true", async () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const config = useChannelQrcodeMock.mock.calls[0][0] as {
      onSuccess: (creds: Record<string, string>) => void | Promise<void>;
    };
    await config.onSuccess({ device_id: "DEVICE_123" });

    expect(apiMock.getChannelConfig).toHaveBeenCalledWith("android");
    await waitFor(() => {
      expect(apiMock.updateChannelConfig).toHaveBeenCalledWith("android", {
        enabled: true,
        device_id: "DEVICE_123",
        bound_token: "",
      });
    });
    expect(messageMock.success).toHaveBeenCalledWith(
      "channels.androidBindAutoSaved",
    );
  });

  it("onSuccess shows error message when save fails", async () => {
    apiMock.updateChannelConfig.mockRejectedValue(new Error("network"));
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const config = useChannelQrcodeMock.mock.calls[0][0] as {
      onSuccess: (creds: Record<string, string>) => void | Promise<void>;
    };
    await config.onSuccess({ device_id: "DEVICE_123" });

    await waitFor(() => {
      expect(messageMock.error).toHaveBeenCalledWith(
        "channels.androidBindAutoSaveFailed",
      );
    });
  });

  it("onError expired shows warning", () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const config = useChannelQrcodeMock.mock.calls[0][0] as {
      onError: (type: "fetch" | "expired") => void;
    };
    config.onError("expired");
    expect(messageMock.warning).toHaveBeenCalledWith(
      "channels.androidQrcodeExpired",
    );
  });

  it("onError fetch shows error", () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const config = useChannelQrcodeMock.mock.calls[0][0] as {
      onError: (type: "fetch" | "expired") => void;
    };
    config.onError("fetch");
    expect(messageMock.error).toHaveBeenCalledWith(
      "channels.androidQrcodeFailed",
    );
  });

  it("stops polling and resets when the modal is closed", () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    fireEvent.click(screen.getByTestId("android-modal-close"));
    expect(
      (qrcodeStateRef.current as QrcodeState).stopPoll,
    ).toHaveBeenCalled();
    expect(
      (qrcodeStateRef.current as QrcodeState).reset,
    ).toHaveBeenCalled();
    expect(screen.queryByTestId("android-modal")).not.toBeInTheDocument();
  });
});
