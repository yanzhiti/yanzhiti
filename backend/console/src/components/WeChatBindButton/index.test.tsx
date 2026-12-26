import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import React from "react";

// --- Hoisted mocks ---------------------------------------------------------
// vi.mock factories are hoisted above imports, so shared mock state must be
// created with vi.hoisted() to be referenceable inside factories.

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

// Stub ui Modal/Tooltip/Spin so they render children without portals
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
            { "data-testid": "wechat-modal", role: "dialog" },
            React.createElement("div", null, title),
            React.createElement("button", {
              type: "button",
              "data-testid": "wechat-modal-close",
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
        { "data-testid": "wechat-tooltip", "data-title": title as string },
        children,
      ),
    Spin: () => React.createElement("div", { "data-testid": "wechat-spin" }),
  };
});

// --- Component under test --------------------------------------------------

import WeChatBindButton from "./index";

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
  return render(<WeChatBindButton />);
}

describe("WeChatBindButton", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    qrcodeStateRef.current = makeQrcodeState();
    apiMock.getChannelConfig.mockResolvedValue({
      enabled: false,
      bot_prefix: "",
      bot_token: "",
      bot_token_file: "~/.yanzhiti/wechat_bot_token",
      base_url: "https://ilinkai.weixin.qq.com",
    });
    apiMock.updateChannelConfig.mockResolvedValue({});
  });

  it("renders a small bind button with the tooltip text", () => {
    renderButton();
    const tooltip = screen.getByTestId("wechat-tooltip");
    expect(tooltip.getAttribute("data-title")).toBe(
      "channels.wechatBindBtnTooltip",
    );
    expect(tooltip.querySelector("button")).not.toBeNull();
  });

  it("opens the modal and fetches the QR code on click", () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    expect(screen.getByTestId("wechat-modal")).toBeInTheDocument();
    expect(
      (qrcodeStateRef.current as QrcodeState).fetchQrcode,
    ).toHaveBeenCalled();
  });

  it("configures useChannelQrcode with wechat channel and bot_token credential key", () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const config = useChannelQrcodeMock.mock.calls[0][0] as Record<
      string,
      unknown
    >;
    expect(config.channel).toBe("wechat");
    expect(config.successStatus).toBe("confirmed");
    expect(config.successCredentialKey).toBe("bot_token");
  });

  it("shows the QR image when the hook has one", () => {
    qrcodeStateRef.current = makeQrcodeState({ qrcodeImg: "BASE64PNG" });
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const img = screen.getByAltText("WeChat QR Code") as HTMLImageElement;
    expect(img.src).toBe("data:image/png;base64,BASE64PNG");
  });

  it("onSuccess saves the config with bot_token and enabled=true", async () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const config = useChannelQrcodeMock.mock.calls[0][0] as {
      onSuccess: (creds: Record<string, string>) => void | Promise<void>;
    };
    await config.onSuccess({ bot_token: "TOKEN_123" });

    expect(apiMock.getChannelConfig).toHaveBeenCalledWith("wechat");
    await waitFor(() => {
      expect(apiMock.updateChannelConfig).toHaveBeenCalledWith("wechat", {
        enabled: true,
        bot_prefix: "",
        bot_token: "TOKEN_123",
        bot_token_file: "~/.yanzhiti/wechat_bot_token",
        base_url: "https://ilinkai.weixin.qq.com",
      });
    });
    expect(messageMock.success).toHaveBeenCalledWith(
      "channels.wechatBindAutoSaved",
    );
  });

  it("onSuccess shows error message when save fails", async () => {
    apiMock.updateChannelConfig.mockRejectedValue(new Error("network"));
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    const config = useChannelQrcodeMock.mock.calls[0][0] as {
      onSuccess: (creds: Record<string, string>) => void | Promise<void>;
    };
    await config.onSuccess({ bot_token: "TOKEN_123" });

    await waitFor(() => {
      expect(messageMock.error).toHaveBeenCalledWith(
        "channels.wechatBindAutoSaveFailed",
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
      "channels.wechatQrcodeExpired",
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
      "channels.wechatQrcodeFailed",
    );
  });

  it("stops polling and resets when the modal is closed", () => {
    renderButton();
    fireEvent.click(screen.getByRole("button"));
    fireEvent.click(screen.getByTestId("wechat-modal-close"));
    expect(
      (qrcodeStateRef.current as QrcodeState).stopPoll,
    ).toHaveBeenCalled();
    expect(
      (qrcodeStateRef.current as QrcodeState).reset,
    ).toHaveBeenCalled();
    expect(screen.queryByTestId("wechat-modal")).not.toBeInTheDocument();
  });
});
