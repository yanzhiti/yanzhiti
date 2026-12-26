import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ChatFilePreviewModal } from "./ChatFilePreviewModal";

const { mockOpenExternal } = vi.hoisted(() => ({
  mockOpenExternal: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { language: "zh" } }),
}));

vi.mock("../../../utils/openExternalLink", () => ({
  openExternalLink: (url: string) => mockOpenExternal(url),
}));

// FilePreview 依赖 pdfjs / 18 个插件，单测里替身为轻量标记，只验证接线参数。
vi.mock("@/components/FilePreview", () => ({
  FilePreview: ({ file, fileName }: { file: string; fileName?: string }) => (
    <div data-testid="file-preview" data-file={file} data-name={fileName ?? ""} />
  ),
}));

describe("ChatFilePreviewModal", () => {
  beforeEach(() => {
    mockOpenExternal.mockClear();
  });

  it("closed state renders no preview area", () => {
    render(<ChatFilePreviewModal open={false} url="/f/a.pdf" onClose={vi.fn()} />);
    expect(screen.queryByTestId("file-preview")).toBeNull();
  });

  it("renders FilePreview with url and file name when open", async () => {
    render(
      <ChatFilePreviewModal open name="报告.pdf" url="/files/report.pdf" onClose={vi.fn()} />,
    );
    const preview = await screen.findByTestId("file-preview");
    expect(preview.getAttribute("data-file")).toBe("/files/report.pdf");
    expect(preview.getAttribute("data-name")).toBe("报告.pdf");
  });

  it("opens the file in a new window from the footer button", async () => {
    render(
      <ChatFilePreviewModal open name="a.docx" url="/files/a.docx" onClose={vi.fn()} />,
    );
    await userEvent.click(await screen.findByText("filePreview.openExternal"));
    expect(mockOpenExternal).toHaveBeenCalledWith("/files/a.docx");
  });

  it("without url shows fallback text and hides the external button", () => {
    render(<ChatFilePreviewModal open name="a.bin" onClose={vi.fn()} />);
    expect(screen.getByText("filePreview.noUrl")).toBeTruthy();
    expect(screen.queryByText("filePreview.openExternal")).toBeNull();
  });

  it("calls onClose when the close button is clicked", async () => {
    const onClose = vi.fn();
    render(<ChatFilePreviewModal open url="/f/a.pdf" onClose={onClose} />);
    await userEvent.click(await screen.findByText("common.close"));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});
