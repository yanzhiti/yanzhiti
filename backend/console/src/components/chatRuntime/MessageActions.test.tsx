import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act } from "@testing-library/react";

// react-i18next: t() 回显 key，便于用 key 作为 aria-label 断言。
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { language: "zh" } }),
}));

// @/components/ui 仅需 App.useApp（useAppMessage 取 message 实例）。
const mockMessageSuccess = vi.fn();
const mockMessageError = vi.fn();
vi.mock("@/components/ui", () => ({
  App: {
    useApp: () => ({
      message: { success: mockMessageSuccess, error: mockMessageError },
      modal: {},
      notification: {},
    }),
  },
}));

// 注入一个可控的 navigator.clipboard。
function installClipboard(impl: Partial<Clipboard> | null) {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: impl,
  });
}
function setSecureContext(v: boolean) {
  Object.defineProperty(window, "isSecureContext", {
    configurable: true,
    value: v,
  });
}

import { MessageActions, MessageFeedback } from "./MessageActions";

describe("MessageActions", () => {
  beforeEach(() => {
    mockMessageSuccess.mockClear();
    mockMessageError.mockClear();
  });
  afterEach(() => {
    installClipboard(null);
    setSecureContext(false);
    vi.restoreAllMocks();
  });

  it("默认只渲染复制按钮（无重新生成）", () => {
    render(<MessageActions copyText="hello" />);
    expect(
      screen.getByRole("button", { name: "common.copy" }),
    ).toBeInTheDocument();
    expect(screen.queryByTitle("chat.regenerate")).not.toBeInTheDocument();
    expect(screen.queryByTitle("chat.retry")).not.toBeInTheDocument();
  });

  it("showRegenerate + onRegenerate 时渲染重新生成按钮", () => {
    const onRegen = vi.fn();
    render(
      <MessageActions
        copyText="x"
        showRegenerate
        regenerateLabel="chat.regenerate"
        onRegenerate={onRegen}
      />,
    );
    const regen = screen.getByRole("button", { name: "chat.regenerate" });
    expect(regen).toBeInTheDocument();
    fireEvent.click(regen);
    expect(onRegen).toHaveBeenCalledTimes(1);
  });

  it("点击复制按钮调用 clipboard 并弹「已复制」toast", async () => {
    setSecureContext(true);
    const writeText = vi.fn().mockResolvedValue(undefined);
    installClipboard({ writeText } as unknown as Clipboard);

    render(<MessageActions copyText="payload" />);
    const copyBtn = screen.getByRole("button", { name: "common.copy" });
    await act(async () => {
      fireEvent.click(copyBtn);
    });

    // 等待 handleCopy 的 async 完成
    await vi.waitFor(() => {
      expect(writeText).toHaveBeenCalledWith("payload");
    });
    expect(mockMessageSuccess).toHaveBeenCalledWith("common.copied");
  });

  it("复制成功后按钮 title 变为「已复制」（对勾态）", async () => {
    setSecureContext(true);
    const writeText = vi.fn().mockResolvedValue(undefined);
    installClipboard({ writeText } as unknown as Clipboard);

    render(<MessageActions copyText="payload" />);
    const copyBtn = screen.getByRole("button", { name: "common.copy" });
    await act(async () => {
      fireEvent.click(copyBtn);
    });

    await vi.waitFor(() => {
      expect(copyBtn).toHaveAttribute("title", "common.copied");
    });
  });

  it("复制成功后按钮 aria-label 也变为「已复制」（无障碍反馈一致）", async () => {
    setSecureContext(true);
    const writeText = vi.fn().mockResolvedValue(undefined);
    installClipboard({ writeText } as unknown as Clipboard);

    render(<MessageActions copyText="payload" />);
    const copyBtn = screen.getByRole("button", { name: "common.copy" });
    expect(copyBtn).toHaveAttribute("aria-label", "common.copy");
    await act(async () => {
      fireEvent.click(copyBtn);
    });

    await vi.waitFor(() => {
      expect(copyBtn).toHaveAttribute("aria-label", "common.copied");
    });
  });

  it("缺少 onRegenerate 时即便 showRegenerate 也不渲染重新生成按钮", () => {
    render(<MessageActions copyText="x" showRegenerate regenerateLabel="chat.retenerate" />);
    expect(screen.queryByTitle("chat.retenerate")).not.toBeInTheDocument();
  });

  it("对齐方式映射到对应 class", () => {
    const { container } = render(<MessageActions copyText="x" align="start" />);
    expect(container.querySelector(".yz-msg-actions-start")).not.toBeNull();
  });

  it("showDelete + onDelete 时渲染删除按钮并触发回调", () => {
    const onDelete = vi.fn();
    render(
      <MessageActions
        copyText="x"
        showDelete
        deleteLabel="chat.delete"
        onDelete={onDelete}
      />,
    );
    const delBtn = screen.getByRole("button", { name: "chat.delete" });
    expect(delBtn).toBeInTheDocument();
    fireEvent.click(delBtn);
    expect(onDelete).toHaveBeenCalledTimes(1);
  });

  it("showEdit + onEdit 时渲染编辑按钮并触发回调", () => {
    const onEdit = vi.fn();
    render(
      <MessageActions
        copyText="x"
        showEdit
        editLabel="chat.edit"
        onEdit={onEdit}
      />,
    );
    const editBtn = screen.getByRole("button", { name: "chat.edit" });
    expect(editBtn).toBeInTheDocument();
    fireEvent.click(editBtn);
    expect(onEdit).toHaveBeenCalledTimes(1);
  });

  it("缺少 onDelete 时即便 showDelete 也不渲染删除按钮", () => {
    render(<MessageActions copyText="x" showDelete deleteLabel="chat.delete" />);
    expect(screen.queryByTitle("chat.delete")).not.toBeInTheDocument();
  });

  it("缺少 onEdit 时即便 showEdit 也不渲染编辑按钮", () => {
    render(<MessageActions copyText="x" showEdit editLabel="chat.edit" />);
    expect(screen.queryByTitle("chat.edit")).not.toBeInTheDocument();
  });
});

describe("MessageFeedback", () => {
  it("无 value 时不展示「感谢」文案，点击 good 触发 onRate", () => {
    const onRate = vi.fn();
    render(<MessageFeedback value={undefined} onRate={onRate} />);
    expect(screen.queryByText("chat.feedback.thanks")).not.toBeInTheDocument();
    const good = screen.getByRole("button", { name: "chat.feedback.good" });
    fireEvent.click(good);
    expect(onRate).toHaveBeenCalledWith("good");
  });

  it("点击 bad 触发 onRate('bad')，且感谢文案出现", () => {
    const onRate = vi.fn();
    render(<MessageFeedback value="bad" onRate={onRate} />);
    const bad = screen.getByRole("button", { name: "chat.feedback.bad" });
    fireEvent.click(bad);
    expect(onRate).toHaveBeenCalledWith("bad");
    expect(screen.getByText("chat.feedback.thanks")).toBeInTheDocument();
    // 已选中项 aria-pressed=true
    expect(bad).toHaveAttribute("aria-pressed", "true");
  });

  it("bad 按钮未选中时 aria-pressed=false", () => {
    render(<MessageFeedback value="good" onRate={vi.fn()} />);
    const bad = screen.getByRole("button", { name: "chat.feedback.bad" });
    expect(bad).toHaveAttribute("aria-pressed", "false");
  });
});
