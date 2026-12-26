import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppSwitcher } from "./AppSwitcher";

function setNarrow(matches: boolean) {
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    value: matches ? 390 : 1440,
  });
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query.includes("640") ? matches : false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("AppSwitcher", () => {
  it("supports G B/P/R/A/S chords and ignores them while typing in inputs", () => {
    setNarrow(false);
    const onNavigate = vi.fn();
    render(
      <div>
        <input aria-label="Search box" />
        <textarea aria-label="Notes box" />
        <AppSwitcher
          identity={{ login: "owner@example.com", name: "Owner" }}
          onNavigate={onNavigate}
        />
      </div>,
    );

    // G S opens the popover with identity block and chord hints
    fireEvent.keyDown(window, { key: "g" });
    fireEvent.keyDown(window, { key: "s" });
    expect(screen.getByRole("dialog", { name: "Switch app" })).toBeVisible();
    expect(screen.getByTestId("switcher-identity")).toHaveTextContent("Owner");
    expect(screen.getByTestId("switcher-identity")).toHaveTextContent(
      "owner@example.com",
    );

    // Close with Escape
    fireEvent.keyDown(window, { key: "Escape" });
    expect(
      screen.queryByRole("dialog", { name: "Switch app" }),
    ).not.toBeInTheDocument();

    // G B / G P / G R / G A jump to their destinations
    fireEvent.keyDown(window, { key: "g" });
    fireEvent.keyDown(window, { key: "b" });
    fireEvent.keyDown(window, { key: "g" });
    fireEvent.keyDown(window, { key: "p" });
    fireEvent.keyDown(window, { key: "g" });
    fireEvent.keyDown(window, { key: "r" });
    fireEvent.keyDown(window, { key: "g" });
    fireEvent.keyDown(window, { key: "a" });
    expect(onNavigate).toHaveBeenNthCalledWith(1, "/");
    expect(onNavigate).toHaveBeenNthCalledWith(2, "https://pack.wuchuan.xyz/");
    expect(onNavigate).toHaveBeenNthCalledWith(
      3,
      "https://restock.wuchuan.xyz/",
    );
    expect(onNavigate).toHaveBeenNthCalledWith(
      4,
      "https://apps.wuchuan.xyz/account",
    );

    // Chords do not fire when focus is in an input or textarea
    onNavigate.mockClear();
    const input = screen.getByLabelText("Search box");
    input.focus();
    fireEvent.keyDown(input, { key: "g" });
    fireEvent.keyDown(input, { key: "p" });
    const textarea = screen.getByLabelText("Notes box");
    textarea.focus();
    fireEvent.keyDown(textarea, { key: "g" });
    fireEvent.keyDown(textarea, { key: "a" });
    expect(onNavigate).not.toHaveBeenCalled();
  });

  it("renders mobile sheet in a portal, traps focus, and marks background inert", () => {
    setNarrow(true);
    render(
      <div>
        <aside className="rail" />
        <header className="topbar" />
        <main className="stage" />
        <nav className="nav-drawer">
          <AppSwitcher
            identity={{ login: "owner@example.com", name: "Owner" }}
          />
        </nav>
      </div>,
    );

    const trigger = screen.getByRole("button", { name: /Switch app/i });
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Switch app" });
    expect(dialog).toBeVisible();
    expect(dialog.closest("[inert]")).toBeNull();
    expect(document.querySelector(".rail")).toHaveAttribute("inert");
    expect(document.querySelector(".topbar")).toHaveAttribute("inert");
    expect(document.querySelector(".stage")).toHaveAttribute("inert");
    expect(document.querySelector(".nav-drawer")).toHaveAttribute("inert");

    // Focus moved inside the sheet (Close button is first focusable)
    const closeBtn = screen.getByRole("button", { name: "Close" });
    expect(document.activeElement).toBe(closeBtn);

    // Close restores inert state
    fireEvent.click(closeBtn);
    expect(
      screen.queryByRole("dialog", { name: "Switch app" }),
    ).not.toBeInTheDocument();
    expect(document.querySelector(".rail")).not.toHaveAttribute("inert");
    expect(document.querySelector(".topbar")).not.toHaveAttribute("inert");
    expect(document.querySelector(".stage")).not.toHaveAttribute("inert");
    expect(document.querySelector(".nav-drawer")).not.toHaveAttribute("inert");
  });

  it("handles G chords once when the rail and the phone drawer both mount a switcher", () => {
    setNarrow(true);
    const onNavigate = vi.fn();
    render(
      <div>
        <AppSwitcher onNavigate={onNavigate} />
        <AppSwitcher onNavigate={onNavigate} />
      </div>,
    );

    fireEvent.keyDown(window, { key: "g" });
    fireEvent.keyDown(window, { key: "s" });
    expect(screen.getAllByRole("dialog", { name: "Switch app" })).toHaveLength(
      1,
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(
      screen.queryByRole("dialog", { name: "Switch app" }),
    ).not.toBeInTheDocument();

    fireEvent.keyDown(window, { key: "g" });
    fireEvent.keyDown(window, { key: "p" });
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(onNavigate).toHaveBeenCalledWith("https://pack.wuchuan.xyz/");
  });
});
