import { describe, it, expect, vi } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ThemeToggleButton from "./index";
import { ThemeProvider } from "@/contexts/ThemeContext";
import { render } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

// Wrap with real ThemeProvider, control initial theme via localStorage
function renderWithTheme(mode: "light" | "dark" | "system" = "light") {
  localStorage.setItem("yanzhiti-theme", mode);
  return render(
    <ThemeProvider>
      <ThemeToggleButton />
    </ThemeProvider>,
  );
}

describe("ThemeToggleButton", () => {
  it("renders the theme toggle button", () => {
    const { container } = renderWithTheme("light");
    expect(screen.getByRole("button")).toBeInTheDocument();
    // lucide icon renders an <svg> inside the trigger button
    expect(container.querySelector("svg")).toBeInTheDocument();
  });

  it("renders an icon when light mode is active", () => {
    const { container } = renderWithTheme("light");
    expect(container.querySelectorAll("svg").length).toBeGreaterThan(0);
  });

  it("renders an icon when dark mode is active", () => {
    const { container } = renderWithTheme("dark");
    expect(container.querySelectorAll("svg").length).toBeGreaterThan(0);
  });

  it("renders an icon when system mode is active", () => {
    const { container } = renderWithTheme("system");
    expect(container.querySelectorAll("svg").length).toBeGreaterThan(0);
  });

  it("opens a dropdown with the three theme options", async () => {
    const user = userEvent.setup();
    renderWithTheme("light");
    await user.click(screen.getByRole("button"));
    // 只在菜单项里断言：按钮的 tooltip 文案也是当前主题名（如 theme.light），
    // 它渲染在 body 的浮层里，用全文档 findByText 会匹配到两个元素而偶发失败。
    // 用 *AllByText*：按钮的 tooltip 文案与菜单项文案相同（都是当前主题名），
    // 全文档唯一匹配查询会因为浮层里那个副本而偶发失败。
    expect((await screen.findAllByText("theme.light")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("theme.dark").length).toBeGreaterThan(0);
    expect(screen.getAllByText("theme.system").length).toBeGreaterThan(0);
  });

  it("renders without crashing", () => {
    expect(() => renderWithTheme("light")).not.toThrow();
  });
});
